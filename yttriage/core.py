"""Core data layer: everything that talks to YouTube lives here (and in youtube/).
Mini-apps and the LLM never call YouTube or see credentials; they read what the core stored."""
import csv
import io
import json
import logging
import re
import statistics
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone

import httpx

from . import db
from .config import cookies_path, youtube_api_key
from .youtube import dataapi, rss, transcript, ytdlp

log = logging.getLogger(__name__)
UA = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) yttriage/0.1"}


def http() -> httpx.Client:
    return httpx.Client(headers=UA, follow_redirects=True)


# ── channels ──

def import_subscriptions(conn, data: bytes) -> int:
    """Google Takeout subscriptions.csv (Channel Id, Channel Url, Channel Title) or an OPML file."""
    text = data.decode("utf-8-sig", errors="replace")
    rows: list[tuple[str, str]] = []
    if text.lstrip().startswith("<"):
        for o in ET.fromstring(text).iter("outline"):
            m = re.search(r"channel_id=(UC[\w-]{22})", o.get("xmlUrl", ""))
            if m:
                rows.append((m.group(1), o.get("title") or o.get("text") or ""))
    else:
        for r in csv.reader(io.StringIO(text)):
            if r and re.fullmatch(r"UC[\w-]{22}", r[0].strip()):
                rows.append((r[0].strip(), r[2].strip() if len(r) > 2 else ""))
    n = 0
    for cid, title in rows:
        cur = conn.execute("INSERT OR IGNORE INTO channels(id, title, added_at) VALUES(?,?,?)", (cid, title, db.now()))
        n += cur.rowcount
    conn.commit()
    return n


def sync_subscriptions(conn, cfg: dict) -> dict:
    """Mirror the signed-in account's subscriptions: add new ones, drop channels the sync added that are no longer
    subscribed. Channels added by hand or via CSV are never removed. Read-only towards YouTube."""
    from .youtube import oauth
    token = oauth.access_token(cfg)
    with http() as c:
        me = dataapi.my_channel(c, token)
        subs = dataapi.my_subscriptions(c, token)
    oauth.set_info(cfg, channel_title=me[1] if me else "(no channel)", last_sync=db.now())
    if not subs:
        raise RuntimeError("YouTube returned no subscriptions; nothing changed (is it the right Google account?)")
    ids = {cid for cid, _, _ in subs}
    added = 0
    for cid, title, thumb in subs:
        cur = conn.execute("INSERT OR IGNORE INTO channels(id, title, added_at, origin, thumb) "
                           "VALUES(?,?,?,'youtube',?)", (cid, title, db.now(), thumb))
        added += cur.rowcount
        if not cur.rowcount:  # already followed (e.g. from the CSV): now managed by the sync
            conn.execute("UPDATE channels SET origin='youtube', title=CASE WHEN title='' THEN ? ELSE title END, "
                         "thumb=CASE WHEN ?<>'' THEN ? ELSE thumb END WHERE id=?", (title, thumb, thumb, cid))
    synced = [r["id"] for r in conn.execute("SELECT id FROM channels WHERE origin='youtube'")]
    gone = [cid for cid in synced if cid not in ids]
    out = {"subscriptions": len(subs), "added": added, "removed": 0}
    # guard against a partial/odd response wiping the list: large drops need a manual look
    if len(gone) > max(10, len(synced) * 0.3):
        out["removal_skipped"] = len(gone)
        log.warning("subscription sync: %d channels would be removed; skipped for safety", len(gone))
    elif gone:
        conn.executemany("DELETE FROM channels WHERE id=?", [(g,) for g in gone])
        out["removed"] = len(gone)
    conn.commit()
    return out


AVATAR_TTL_DAYS = 30  # avatar URLs change now and then; look them up again after this


def fill_channel_thumbs(conn) -> int:
    """Cache avatar URLs (never the images): followed channels without one, plus every other channel that has
    videos here (Watch Later, playlists) in channel_avatars. Needs the API key; 1 quota unit per 50 channels."""
    key = youtube_api_key()
    if not key:
        return 0
    ids = [r["id"] for r in conn.execute("SELECT id FROM channels WHERE thumb=''")]
    cutoff = (datetime.now(timezone.utc) - timedelta(days=AVATAR_TTL_DAYS)).isoformat()
    other = [r[0] for r in conn.execute(
        """SELECT DISTINCT v.channel_id FROM videos v
           WHERE v.channel_id <> '' AND v.channel_id NOT IN (SELECT id FROM channels WHERE thumb<>'')
             AND v.channel_id NOT IN (SELECT channel_id FROM channel_avatars WHERE fetched_at > ?)""", (cutoff,))]
    if not ids and not other:
        return 0
    with http() as c:
        thumbs = dataapi.channel_thumbs(c, key, sorted(set(ids) | set(other)))
    conn.executemany("UPDATE channels SET thumb=? WHERE id=?", [(thumbs[cid], cid) for cid in ids if thumbs.get(cid)])
    conn.executemany("INSERT OR REPLACE INTO channel_avatars(channel_id, thumb, fetched_at) VALUES(?,?,?)",
                     [(cid, thumbs.get(cid, ""), db.now()) for cid in other])
    conn.commit()
    return len(thumbs)


# ── subscriptions polling (RSS, no quota) ──

def poll_subscriptions(conn, cfg: dict) -> dict:
    max_age = datetime.now(timezone.utc) - timedelta(days=int(cfg["general"]["max_age_days"]))
    channels = conn.execute("SELECT * FROM channels ORDER BY last_polled IS NOT NULL, last_polled").fetchall()
    new, errors = 0, 0
    with http() as c:
        for ch in channels:
            try:
                title, entries = rss.fetch_channel(c, ch["id"], long_only=bool(cfg["triage"]["skip_shorts"]))
            except (httpx.HTTPError, ET.ParseError) as e:
                errors += 1
                conn.execute("UPDATE channels SET last_polled=?, last_error=? WHERE id=?",
                             (db.now(), str(e)[:300], ch["id"]))
                continue
            for e in entries:
                try:
                    published = datetime.fromisoformat(e["published_at"])
                except ValueError:
                    published = datetime.now(timezone.utc)
                if published < max_age and db.video(conn, e["id"]) is None:
                    continue
                vid = e.pop("id")
                new += db.upsert_video(conn, vid, source="sub", meta_source="rss", **e)
            conn.execute("UPDATE channels SET last_polled=?, last_error=NULL, title=CASE WHEN title='' THEN ? ELSE title END "
                         "WHERE id=?", (db.now(), title, ch["id"]))
            conn.commit()
    return {"channels": len(channels), "new": new, "errors": errors}


# ── playlists (yt-dlp; cookies for Watch Later / private) ──

def import_playlist(conn, cfg: dict, url: str) -> dict:
    is_wl = url.strip().upper() in ("WL", "WATCH_LATER") or "list=WL" in url
    if is_wl:
        url = ytdlp.WATCH_LATER_URL
        if not cookies_path(cfg):
            raise RuntimeError(f"Watch Later needs a cookies file at {cfg['youtube']['cookies_file']} (see README)")
    pl = ytdlp.playlist(url, cookies_path(cfg))
    pid = db.WATCH_LATER if is_wl else (pl["id"] or url)
    title = "Watch Later" if is_wl else pl["title"]
    if is_wl and not pl["entries"]:
        raise RuntimeError("Watch Later came back empty: the cookies are probably expired or not logged in")
    seen, new = set(), 0
    for pos, e in enumerate(pl["entries"]):
        vid = e.pop("id")
        seen.add(vid)
        new += db.upsert_video(conn, vid, source=pid, position=pos, meta_source="playlist", **e)
    # drop videos that were removed from the playlist on YouTube
    stale = [r["video_id"] for r in conn.execute("SELECT video_id FROM video_sources WHERE source=?", (pid,))
             if r["video_id"] not in seen]
    conn.executemany("DELETE FROM video_sources WHERE video_id=? AND source=?", [(v, pid) for v in stale])
    conn.execute("""INSERT INTO playlists(id, title, url, item_count, imported_at) VALUES(?,?,?,?,?)
                    ON CONFLICT(id) DO UPDATE SET title=excluded.title, url=excluded.url,
                    item_count=excluded.item_count, imported_at=excluded.imported_at""",
                 (pid, title, url, len(seen), db.now()))
    marked = _mark_watched(conn)  # videos already in your watch history count as watched right away
    conn.commit()
    return {"playlist": pid, "title": title, "items": len(seen), "new": new, "removed": len(stale), "watched": marked}


# ── watch history (Takeout import + yt-dlp sync; the Data API has no access to history) ──
# History lives in its own table and never adds rows to `videos`, so thousands of old videos don't land in the triage
# queue. Videos already tracked here get videos.watched_at filled in (only when it is still empty).

_VID_RE = re.compile(r"[?&]v=([\w-]{11})")
_CH_RE = re.compile(r"/channel/(UC[\w-]{22})")


# My Activity entries that are not watches (English accounts; other languages are told apart by activityControls)
_NOT_WATCH = ("Searched ", "Dismissed ", "Subscribed ", "Unsubscribed ", "Liked ", "Disliked ", "Commented ",
              "Saved ", "Shared ", "Answered ", "Voted ")


def _is_watch(it: dict) -> bool:
    """A My Activity entry (Data Portability export) that is a watch; Takeout's watch-history.json has only those."""
    title = it.get("title") or ""
    if title.startswith("Watched "):
        return True
    return not title.startswith(_NOT_WATCH) and "YouTube watch history" in (it.get("activityControls") or [])


def history_json_name(names: list[str]) -> str | None:
    """The history file inside a Takeout or Data Portability zip, if any."""
    return next((n for n in names if n.lower().endswith(("watch-history.json", "myactivity.json"))), None)


def _parse_takeout(data: bytes) -> list[dict]:
    """watch-history.json from Google Takeout, the Takeout .zip that contains it, or the Data Portability export's
    zip with My Activity/YouTube/MyActivity.json (same entries plus searches, subscriptions etc., which are skipped)."""
    activity = False
    if data[:2] == b"PK":
        import zipfile
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            name = history_json_name(z.namelist())
            if not name:
                if any(n.lower().endswith("watch-history.html") for n in z.namelist()):
                    raise ValueError("This Takeout has history as HTML. Export again with History format = JSON.")
                raise ValueError("No watch-history.json in this zip")
            activity = name.lower().endswith("myactivity.json")
            data = z.read(name)
    text = data.decode("utf-8-sig", errors="replace").lstrip()
    if text.startswith("<"):
        raise ValueError("This is the HTML history. In Takeout choose 'Multiple formats' → History: JSON.")
    try:
        items = json.loads(text)
    except json.JSONDecodeError as e:
        raise ValueError(f"Not a valid watch-history.json: {e}") from None
    if not isinstance(items, list):
        raise ValueError("Not a watch-history.json (expected a JSON list)")
    out = []
    for it in items:
        if not isinstance(it, dict) or it.get("header") == "YouTube Music" or (activity and not _is_watch(it)):
            continue
        if any("Google Ads" in (d.get("name") or "") for d in it.get("details") or []):  # ads you were shown
            continue
        m = _VID_RE.search(it.get("titleUrl") or "")
        if not m or not it.get("time"):  # removed/private videos have no URL
            continue
        sub = (it.get("subtitles") or [{}])[0]
        ch = _CH_RE.search(sub.get("url") or "")
        title = it.get("title") or ""
        if title.startswith("Watched "):  # English accounts; other UI languages keep their own prefix
            title = title[len("Watched "):]
        try:
            when = datetime.fromisoformat(it["time"].replace("Z", "+00:00")).astimezone(timezone.utc)
        except ValueError:
            continue
        out.append({"video_id": m.group(1), "watched_at": when.isoformat(timespec="seconds"), "title": title,
                    "channel_id": ch.group(1) if ch else "", "channel_title": sub.get("name") or ""})
    return out


def _mark_watched(conn) -> int:
    """Fill videos.watched_at from history for tracked videos not marked yet (latest watch; yt-dlp: first seen)."""
    return conn.execute("""UPDATE videos SET watched_at = (
                               SELECT max(CASE WHEN h.watched_at <> '' THEN h.watched_at ELSE h.imported_at END)
                               FROM watch_history h WHERE h.video_id = videos.id)
                           WHERE watched_at IS NULL AND id IN (SELECT video_id FROM watch_history)""").rowcount


def import_watch_history(conn, data: bytes, allow_empty: bool = False) -> dict:
    rows = _parse_takeout(data)
    if not rows and not allow_empty:
        raise ValueError("No YouTube watches found in this file")
    added = 0
    for r in rows:
        added += conn.execute("""INSERT OR IGNORE INTO watch_history(video_id, watched_at, title, channel_id,
                                 channel_title, origin, imported_at) VALUES(?,?,?,?,?,'takeout',?)""",
                              (r["video_id"], r["watched_at"], r["title"], r["channel_id"], r["channel_title"],
                               db.now())).rowcount
    # a Takeout entry with a real time supersedes a timestamp-less yt-dlp entry for the same video; watched marks
    # that came from that sync stamp (not set by hand) are cleared so _mark_watched refills them with the real time
    conn.execute("""UPDATE videos SET watched_at=NULL WHERE watched_at IN (
                        SELECT y.imported_at FROM watch_history y WHERE y.origin='ytdlp' AND y.watched_at=''
                          AND y.video_id=videos.id
                          AND y.video_id IN (SELECT video_id FROM watch_history WHERE origin='takeout'))""")
    conn.execute("""DELETE FROM watch_history WHERE origin='ytdlp' AND watched_at='' AND video_id IN
                    (SELECT video_id FROM watch_history WHERE origin='takeout')""")
    marked = _mark_watched(conn)
    conn.commit()
    index_history(conn)
    return {"history": len(rows), "new": added, "marked_watched": marked}


def export_history(conn, cfg: dict, progress) -> dict:
    """One step of the daily Google export (Data Portability API): start an export, or check the running one and,
    when it is ready, download and import it. The scheduler calls it every few minutes while an export runs."""
    import zipfile
    from .youtube import portability as pt
    pending = pt.load(cfg).get("pending")
    if not pending:
        progress("starting the Google export")
        pt.update(cfg, attempted=time.time())
        p = pt.initiate(cfg)
        return {"export_started": True, "full": not p["start"]}
    progress("checking the Google export")
    s = pt.check(cfg)
    if s["state"] == "IN_PROGRESS":
        since = datetime.fromisoformat(pending["started"])
        if pt.overdue(cfg):
            pt.update(cfg, pending=None)
            raise RuntimeError(f"The Google export did not finish in {pt.GIVE_UP_HOURS} h; a new one starts later")
        return {"export_waiting": int((datetime.now(timezone.utc) - since).total_seconds() // 60)}
    if s["state"] != "COMPLETE":
        pt.update(cfg, pending=None)
        raise RuntimeError(f"The Google export ended as {s['state'] or 'unknown'}; a new one starts later")
    progress("downloading the Google export")
    out = {"history": 0, "new": 0, "marked_watched": 0, "exported": True}
    for data in pt.download(s["urls"]):  # network first; the DB is written only after every zip is here
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            if not history_json_name(z.namelist()):
                continue  # the archive's index file
        r = import_watch_history(conn, data, allow_empty=True)
        for k in ("history", "new", "marked_watched"):
            out[k] += r[k]
    pt.update(cfg, pending=None, last_end=pending["end"],
              last_import={"at": db.now(), "watches": out["history"], "new": out["new"]})
    return out


def sync_watch_history(conn, cfg: dict, limit: int | None = 1000) -> dict:
    """Recent history via yt-dlp (`:ythistory`, needs cookies). No timestamps: new entries get the sync time."""
    cookies = cookies_path(cfg)
    if not cookies:
        raise RuntimeError(f"History sync needs a cookies file at {cfg['youtube']['cookies_file']} (see README)")
    if "\tLOGIN_INFO\t" not in cookies.read_text(errors="replace"):  # yt-dlp's login check for the history feed
        raise RuntimeError("The cookies file has no LOGIN_INFO cookie, which history needs (Watch Later works without "
                           "it). Re-export cookies from a logged-in private window (README → Cookies), or import Takeout.")
    listing = ytdlp.playlist_with_progress(ytdlp.HISTORY_URL, cookies, limit=limit)
    entries = listing["entries"]
    if not entries:
        raise RuntimeError("History came back empty: cookies expired/not logged in, or history is paused")
    added = 0
    for e in entries:
        if conn.execute("SELECT 1 FROM watch_history WHERE video_id=?", (e["id"],)).fetchone():
            continue  # already known (yt-dlp gives no time, so a re-watch can't be told apart)
        added += conn.execute("""INSERT OR IGNORE INTO watch_history(video_id, watched_at, title, channel_id,
                                 channel_title, origin, imported_at) VALUES(?, '', ?, ?, ?, 'ytdlp', ?)""",
                              (e["id"], e["title"], e["channel_id"], e["channel_title"], db.now())).rowcount
    progress = listing.get("progress") or {}
    stamp = db.now()
    conn.executemany("""INSERT INTO history_progress(video_id, pct, seen_at) VALUES(?, ?, ?)
                        ON CONFLICT(video_id) DO UPDATE SET pct=excluded.pct, seen_at=excluded.seen_at""",
                     [(vid, pct, stamp) for vid, pct in progress.items()])
    marked = _mark_watched(conn)
    conn.commit()
    out = {"history": len(entries), "new": added, "marked_watched": marked, "progress": len(progress)}
    if youtube_api_key():  # details (incl. the channel yt-dlp doesn't give) for this sync's videos only
        out["enrich"] = enrich_history(conn, cfg, ids=[e["id"] for e in entries])
    else:
        index_history(conn)
    return out


HISTORY_DESC_CHARS = 5000  # stored per video; the search index gets a cleaned, shorter part


def enrich_history(conn, cfg: dict, progress=None, ids: list[str] | None = None) -> dict:
    """Data API details (length, description, tags, category; channel/title where history lacks them) for history
    videos not looked up yet. 1 quota unit per 50 videos; saved per batch, so a run stopped by the daily quota
    resumes where it left off. Videos the API doesn't return are stored as unavailable and never asked again."""
    key = youtube_api_key()
    if not key:
        raise RuntimeError("Needs YOUTUBE_API_KEY in .env (see README)")
    known = "SELECT video_id FROM history_meta"
    if ids is None:
        todo = [r[0] for r in conn.execute(
            f"SELECT DISTINCT video_id FROM watch_history WHERE video_id NOT IN ({known}) ORDER BY video_id")]
    else:
        have = {r[0] for r in conn.execute(known)}
        todo = sorted({i for i in ids if i not in have})
    done = unavailable = 0
    quota = False
    with http() as c:
        for i in range(0, len(todo), 50):
            batch = todo[i:i + 50]
            if progress:
                progress(f"looking up history videos {i + 1:,}–{i + len(batch):,} of {len(todo):,}")
            try:
                meta = {m["id"]: m for m in dataapi.videos(c, key, batch)}
            except dataapi.QuotaError:
                quota = True
                break
            now = db.now()
            for vid in batch:
                m = meta.get(vid)
                if not m:
                    unavailable += 1
                    conn.execute("INSERT OR REPLACE INTO history_meta(video_id, available, fetched_at) VALUES(?,0,?)",
                                 (vid, now))
                    continue
                conn.execute("""INSERT OR REPLACE INTO history_meta(video_id, available, duration_s, published_at,
                                category_id, tags, description, view_count, fetched_at) VALUES(?,1,?,?,?,?,?,?,?)""",
                             (vid, m["duration_s"], m["published_at"], m["category_id"], json.dumps(m["tags"]),
                              (m["description"] or "")[:HISTORY_DESC_CHARS], m["view_count"], now))
                conn.execute("""UPDATE watch_history SET channel_id=?, channel_title=? WHERE video_id=? AND channel_id=''""",
                             (m["channel_id"], m["channel_title"], vid))
                conn.execute("""UPDATE watch_history SET title=? WHERE video_id=? AND (title='' OR title LIKE 'https://%')""",
                             (m["title"], vid))
            done += len(batch)
            conn.commit()
    index_history(conn)
    remaining = conn.execute(f"SELECT count(DISTINCT video_id) FROM watch_history WHERE video_id NOT IN ({known})"
                             ).fetchone()[0]
    return {"history_enriched": done, "unavailable": unavailable, "remaining": remaining, "quota_exceeded": quota}


def history_coverage(conn, model: str = "") -> dict:
    r = conn.execute("""SELECT (SELECT count(DISTINCT video_id) FROM watch_history) AS videos,
                               (SELECT count(*) FROM history_meta) AS looked_up,
                               (SELECT count(*) FROM history_meta WHERE available=0) AS unavailable,
                               (SELECT count(*) FROM history_embeddings WHERE model=?) AS embedded""", (model,)).fetchone()
    return dict(r)


def index_history(conn) -> int:
    """Rebuild the history full-text index (one row per video). ~50k videos take well under a second."""
    conn.execute("DELETE FROM history_fts")
    rows = conn.execute("""SELECT h.video_id, max(CASE WHEN h.title LIKE 'https://%' THEN '' ELSE h.title END) AS title,
                                  max(h.channel_title) AS channel_title, m.tags, m.description
                           FROM watch_history h LEFT JOIN history_meta m ON m.video_id=h.video_id
                           GROUP BY h.video_id""")  # URL-only titles: removed/private videos
    conn.executemany("INSERT INTO history_fts(video_id, title, channel_title, description) VALUES(?,?,?,?)",
                     ((r["video_id"], r["title"], r["channel_title"], history_doc_extra(r["tags"], r["description"]))
                      for r in rows))
    n = conn.execute("SELECT count(*) FROM history_fts").fetchone()[0]
    conn.commit()
    return n


def history_doc_extra(tags_json: str | None, description: str | None, chars: int = 1000,
                      tag_chars: int = 500) -> str:
    """Tags + the top of the description without links: the part worth searching (and embedding)."""
    tags = ", ".join(json.loads(tags_json or "[]"))[:tag_chars]
    desc = re.sub(r"https?://\S+", "", description or "")
    desc = re.sub(r"\n\s*\n+", "\n", desc).strip()[:chars]
    return "\n".join(p for p in (tags, desc) if p)


def fts_query(q: str) -> str:
    """User text -> FTS5 query: every word must match, as a word prefix ("mine" finds "minecraft"),
    any order, accents ignored. "quoted phrases" stay phrases."""
    parts = []
    for phrase, word in re.findall(r'"([^"]+)"|(\w+)', q):
        if phrase:
            words = re.findall(r"\w+", phrase)
            if words:
                parts.append('"' + " ".join(words) + '"')
        else:
            parts.append(f'"{word}"*')
    return " ".join(parts)


def history_stats(conn) -> dict:
    r = conn.execute("""SELECT count(*) AS entries, count(DISTINCT video_id) AS videos,
                        min(NULLIF(watched_at, '')) AS first, max(NULLIF(watched_at, '')) AS last,
                        sum(origin='ytdlp') AS synced FROM watch_history""").fetchone()
    return dict(r)


# a history entry of a removed/private video: Takeout has no title (or only the URL), or the API returned nothing.
# Use with watch_history h LEFT JOIN history_meta hm. Such videos stay in the stats but are not listed or tracked.
HISTORY_AVAILABLE_SQL = "(h.title<>'' AND h.title NOT LIKE 'https://%' AND coalesce(hm.available, 1)=1)"


def config_assumed_pct(cfg: dict) -> int:
    """`assume_watched_pct` from config.toml (1-100); 100 when it isn't set or isn't a number."""
    try:
        return min(100, max(1, int(cfg["general"].get("assume_watched_pct", 100))))
    except (TypeError, ValueError):
        return 100


ASSUME_MODES = ("full", "config", "average", "median")  # the app setting; unset = config


def known_pcts(conn) -> list[int]:
    """One known percent per video: your own, else YouTube's progress bar (WATCHED_PCT_SQL)."""
    return [r[0] for r in conn.execute(
        f"""SELECT {WATCHED_PCT_SQL} FROM (SELECT id AS vid FROM videos WHERE watched_pct IS NOT NULL
                                          UNION SELECT video_id FROM history_progress) k
            LEFT JOIN videos v ON v.id=k.vid LEFT JOIN history_progress hp ON hp.video_id=k.vid""")]


def assume_info(conn, cfg: dict) -> dict:
    """The percent watches without a known one count as, and why. The app setting (`assume_mode`) decides:
    full = 100 %; config = config.toml's `assume_watched_pct` (100 if unset); average / median of the known
    percents (100 while there are none). Unset = config. Computed per request, so a switch applies at once."""
    mode = db.get_setting(conn, "assume_mode", "")
    mode = mode if mode in ASSUME_MODES else "config"
    cfg_pct = config_assumed_pct(cfg)
    vals = known_pcts(conn) if mode in ("average", "median") else []
    if mode == "full":
        pct = 100
    elif mode == "config":
        pct = cfg_pct
    elif not vals:
        pct = 100
    else:
        x = statistics.fmean(vals) if mode == "average" else statistics.median(vals)
        pct = min(100, max(1, round(x)))
    return {"mode": mode, "pct": pct, "config_pct": cfg_pct, "n": len(vals)}


def max_watch_s(cfg: dict) -> int:
    """One watch counts at most this long: 24/7 live streams report their whole running time (years) as length."""
    try:
        return max(1, int(float(cfg["general"].get("max_watch_hours", 4)) * 3600))
    except (TypeError, ValueError):
        return 4 * 3600


# how much of a video you watched, if known: your own percent first, else YouTube's progress bar (history sync).
# Needs `videos v` and `history_progress hp` (both LEFT JOINed, either may be NULL).
WATCHED_PCT_SQL = "coalesce(v.watched_pct, hp.pct)"


def watch_secs_sql(cfg: dict, assumed: int) -> str:
    """Estimated seconds watched for one row of `videos v`, `history_meta hm` and `history_progress hp` (all may be
    NULL): length (capped at max_watch_hours) x the known percent (WATCHED_PCT_SQL) or `assumed` (assume_info).
    0 when the length is unknown."""
    return (f"(min(coalesce(v.duration_s, hm.duration_s, 0), {max_watch_s(cfg)}) "
            f"* coalesce({WATCHED_PCT_SQL}, {int(assumed)}) / 100.0)")


def track_history_video(conn, vid: str) -> bool:
    """Add a watch-history video to yt-triage (untriaged, marked watched, source History). No commit.
    Returns True if it was added, False if already tracked. LookupError: not in the history; ValueError: unavailable."""
    h = conn.execute(f"""SELECT max(h.title) AS title, max(h.channel_id) AS channel_id,
                                max(h.channel_title) AS channel_title, max(hm.duration_s) AS duration_s,
                                max(CASE WHEN h.watched_at<>'' THEN h.watched_at ELSE h.imported_at END) AS at,
                                min({HISTORY_AVAILABLE_SQL}) AS ok
                         FROM watch_history h LEFT JOIN history_meta hm ON hm.video_id=h.video_id
                         WHERE h.video_id=?""", (vid,)).fetchone()
    if h["at"] is None:
        raise LookupError("Not in your watch history")
    if db.video(conn, vid) is not None:
        return False
    if not h["ok"]:
        raise ValueError("This video is unavailable (removed or private)")
    db.upsert_video(conn, vid, source=db.HISTORY, title=h["title"], channel_id=h["channel_id"],
                    channel_title=h["channel_title"], duration_s=h["duration_s"], meta_source="history")
    conn.execute("UPDATE videos SET watched_at=coalesce(watched_at, ?) WHERE id=?", (h["at"], vid))
    return True


# ── enrichment: exact metadata + top comments ──

def enrich(conn, cfg: dict, video_ids: list[str], comments: bool = True) -> dict:
    """Fill duration/stats/description (API, or yt-dlp without a key) and top comments (API only)."""
    key = youtube_api_key()
    need_meta = [r["id"] for r in conn.execute(
        f"SELECT id FROM videos WHERE meta_source NOT IN ('api','ytdlp') AND id IN ({','.join('?' * len(video_ids))})",
        video_ids)] if video_ids else []
    n_meta = n_comments = 0
    with http() as c:
        if need_meta and key:
            for v in dataapi.videos(c, key, need_meta):
                vid = v.pop("id")
                db.upsert_video(conn, vid, meta_source="api", meta_at=db.now(), **v)
                n_meta += 1
            # ids the API did not return are private/deleted
            conn.executemany("UPDATE videos SET meta_source='api', meta_at=? WHERE id=? AND meta_source NOT IN ('api')",
                             [(db.now(), v) for v in need_meta])
        elif need_meta:
            for vid in need_meta:
                try:
                    v = ytdlp.video(vid, cookies_path(cfg))
                except Exception as e:  # noqa: BLE001 - yt-dlp raises many types
                    log.warning("yt-dlp metadata failed for %s: %s", vid, e)
                    conn.execute("UPDATE videos SET meta_source='ytdlp', meta_at=? WHERE id=?", (db.now(), vid))
                    conn.commit()
                    continue
                v.pop("id")
                db.upsert_video(conn, vid, meta_source="ytdlp", meta_at=db.now(), **v)
                conn.commit()  # per video: never hold the write lock across a yt-dlp call (UI writes would wait)
                n_meta += 1
        conn.commit()
        n = int(cfg["youtube"]["comments_per_video"])
        if comments and key and n > 0:
            todo = [r["id"] for r in conn.execute(
                f"SELECT id FROM videos WHERE comments_at IS NULL AND id IN ({','.join('?' * len(video_ids))})",
                video_ids)]
            for vid in todo:
                try:
                    cs = dataapi.top_comments(c, key, vid, n)
                except httpx.HTTPStatusError as e:
                    log.info("comments for %s: %s", vid, e.response.status_code)
                    cs = []
                for cm in cs or []:
                    conn.execute("""INSERT OR REPLACE INTO comments(video_id, comment_id, author, text, likes, replies,
                                    published_at, rank) VALUES(?,?,?,?,?,?,?,?)""",
                                 (vid, cm["comment_id"], cm["author"], cm["text"], cm["likes"], cm["replies"],
                                  cm["published_at"], cm["rank"]))
                conn.execute("UPDATE videos SET comments_at=? WHERE id=?", (db.now(), vid))
                conn.commit()  # per video: never hold the write lock across an API call (UI writes would wait)
                n_comments += 1
    return {"metadata": n_meta, "comments": n_comments}


# ── transcripts ──

def get_transcript(conn, cfg: dict, vid: str, refresh: bool = False) -> dict:
    """{'language', 'is_generated', 'snippets'} or {'error'}; cached in the DB."""
    r = conn.execute("SELECT * FROM transcripts WHERE video_id=?", (vid,)).fetchone()
    permanent = r and r["error"] and ("disabled" in r["error"] or "no transcripts" in r["error"])
    if r and not refresh and (r["snippets"] or permanent):  # blocked/network errors are retried next time
        if r["snippets"]:
            return {"language": r["language"], "is_generated": bool(r["is_generated"]),
                    "snippets": json.loads(r["snippets"])}
        return {"error": r["error"]}
    try:
        lang, gen, snippets = transcript.fetch(vid, list(cfg["youtube"]["transcript_languages"]))
        conn.execute("""INSERT OR REPLACE INTO transcripts(video_id, language, is_generated, snippets, error, fetched_at)
                        VALUES(?,?,?,?,NULL,?)""", (vid, lang, int(gen), json.dumps(snippets), db.now()))
        conn.commit()
        return {"language": lang, "is_generated": gen, "snippets": snippets}
    except transcript.TranscriptError as e:
        conn.execute("""INSERT OR REPLACE INTO transcripts(video_id, snippets, error, fetched_at)
                        VALUES(?,NULL,?,?)""", (vid, str(e), db.now()))
        conn.commit()
        return {"error": str(e)}


def fetch_transcripts(conn, cfg: dict, verdict: str = "watch", source: str = "", limit: int = 20,
                      delay_s: float = 5.0, progress=None) -> dict:
    """Fetch transcripts for videos that have none yet, slowly. Explicit only (CLI), never automatic: triage never
    needs transcripts, and YouTube blocks the IP after a few dozen requests (seen: ~25 at 2 s spacing; the block lifts
    after a while). Stops after 3 failures in a row that look like blocking."""
    import time
    # missing, or failed for a reason that may pass (blocked, network); disabled / none available are final
    where, args = ["""NOT EXISTS (SELECT 1 FROM transcripts t WHERE t.video_id=v.id AND (t.snippets IS NOT NULL
                      OR t.error LIKE '%disabled%' OR t.error LIKE '%no transcripts%'))""", "v.is_short=0"], []
    if verdict:
        where.append("v.verdict=?")
        args.append(verdict)
    if source:
        where.append("EXISTS (SELECT 1 FROM video_sources s WHERE s.video_id=v.id AND s.source=?)")
        args.append(source)
    ids = [r[0] for r in conn.execute(f"SELECT v.id FROM videos v WHERE {' AND '.join(where)} "
                                      "ORDER BY v.score DESC LIMIT ?", [*args, limit])]
    ok = failed = streak = 0
    for n, vid in enumerate(ids, 1):
        if progress:
            progress(f"transcript {n} of {len(ids)}")
        t = get_transcript(conn, cfg, vid)
        if "error" not in t:
            ok, streak = ok + 1, 0
        else:
            failed += 1
            permanent = "disabled" in t["error"] or "no transcripts" in t["error"]
            streak = 0 if permanent else streak + 1
            if streak >= 3:
                log.warning("transcripts: stopping, looks blocked: %s", t["error"])
                return {"fetched": ok, "failed": failed, "stopped": t["error"]}
        if n < len(ids):
            time.sleep(delay_s)
    return {"fetched": ok, "failed": failed}


# ── applying approved playlist changes (the only code that writes to YouTube) ──

APPLY_LIMIT = 1000  # changes per run; the rest stay approved for the next run


def _purge_video(conn, vid: str):
    """Forget a deleted/private video that is in no other source (it can never be watched again)."""
    for table in ("comments", "transcripts", "summaries", "embeddings", "chunks"):
        conn.execute(f"DELETE FROM {table} WHERE video_id=?", (vid,))
    conn.execute("DELETE FROM videos WHERE id=?", (vid,))


def forget_orphans(conn, ids) -> int:
    """Purge videos in `ids` that are left in no source, unless you acted on them (rating, comment, watched,
    hidden or a summary): those stay. Returns how many were purged."""
    ids = list(ids)
    if not ids:
        return 0
    gone = [r["id"] for r in conn.execute(
        f"""SELECT v.id FROM videos v WHERE v.id IN ({','.join('?' * len(ids))})
            AND NOT EXISTS (SELECT 1 FROM video_sources s WHERE s.video_id=v.id)
            AND v.user_rating IS NULL AND coalesce(v.notes, '')='' AND v.watched_at IS NULL AND v.status<>'hidden'
            AND NOT EXISTS (SELECT 1 FROM summaries m WHERE m.video_id=v.id)""", ids)]
    for vid in gone:
        _purge_video(conn, vid)
    return len(gone)


def _resolve_targets(conn, client, rows) -> list[str]:
    """Fill target_id for move/copy rows: local playlists table, then the account's playlists, else create one.
    Returns the titles of playlists created."""
    created, remote = [], None
    for title in dict.fromkeys(r["target_title"] for r in rows if r["action"] in ("move", "copy") and not r["target_id"]):
        local = conn.execute("SELECT id FROM playlists WHERE title=? COLLATE NOCASE AND id<>?",
                             (title, db.WATCH_LATER)).fetchone()
        pid = local["id"] if local else None
        if not pid:
            remote = client.my_playlists() if remote is None else remote
            pid = next((p for t, p in remote.items() if t.lower() == title.lower()), None)
        if not pid:
            pid = client.create_playlist(title)
            created.append(title)
        conn.execute("""INSERT INTO playlists(id, title, url, item_count, imported_at) VALUES(?,?,?,0,?)
                        ON CONFLICT(id) DO NOTHING""", (pid, title, f"https://www.youtube.com/playlist?list={pid}", db.now()))
        conn.execute("""UPDATE pending_changes SET target_id=? WHERE target_title=? AND target_id=''
                        AND status IN ('proposed','approved','failed')""", (pid, title))
        conn.commit()
    return created


def _run_chunks(fn, playlist_id: str, rows: list, on_ok, on_fail):
    """Call fn(playlist_id, ids) in chunks; when a chunk fails, retry its videos one by one."""
    from .youtube import innertube
    for i in range(0, len(rows), innertube.CHUNK):
        chunk = rows[i:i + innertube.CHUNK]
        try:
            ok = fn(playlist_id, [r["video_id"] for r in chunk])
        except innertube.SignedOut:
            raise
        except innertube.InnertubeError as e:
            log.warning("chunk failed on %s: %s", playlist_id, e)
            ok = False
        if ok:
            for r in chunk:
                on_ok(r)
            continue
        for r in chunk:
            try:
                if fn(playlist_id, [r["video_id"]]):
                    on_ok(r)
                else:
                    on_fail(r, "YouTube did not confirm the change")
            except innertube.SignedOut:
                raise
            except innertube.InnertubeError as e:
                on_fail(r, str(e))


def apply_changes(conn, cfg: dict, progress=None, client=None) -> dict:
    """Apply approved pending_changes on YouTube, then mirror each confirmed change in the local DB.
    move = add to target, then remove from Watch Later; copy = add to target; remove = remove from Watch Later;
    restore (undo) = add back to Watch Later, then remove from the playlist a move put it in.
    A two-part change records step='added' after its first part, so a retry never adds twice."""
    from .youtube import innertube
    rows = [dict(r) for r in conn.execute(
        "SELECT * FROM pending_changes WHERE status='approved' ORDER BY id LIMIT ?", (APPLY_LIMIT,))]
    if not rows:
        return {"applied": 0, "failed": 0, "remaining": 0, "created": []}
    own = client is None
    client = client or innertube.Client(cookies_path(cfg))
    stats = {"applied": 0, "failed": 0, "created": []}
    wl = db.WATCH_LATER

    def done(r):
        conn.execute("UPDATE pending_changes SET status='done', step='', error=NULL, decided_at=? WHERE id=?",
                     (db.now(), r["id"]))
        stats["applied"] += 1

    def fail(r, msg):
        conn.execute("UPDATE pending_changes SET status='failed', error=?, decided_at=? WHERE id=?",
                     (msg[:500], db.now(), r["id"]))
        stats["failed"] += 1

    def first_part_done(r):
        conn.execute("UPDATE pending_changes SET step='added' WHERE id=?", (r["id"],))

    def added_to(pid, r):
        db.upsert_video(conn, r["video_id"], source=pid)
        conn.execute("UPDATE playlists SET item_count=item_count+1 WHERE id=?", (pid,))

    def removed_from(pid, r):
        conn.execute("DELETE FROM video_sources WHERE video_id=? AND source=?", (r["video_id"], pid))
        conn.execute("UPDATE playlists SET item_count=max(item_count-1, 0) WHERE id=?", (pid,))

    def report():
        conn.commit()
        if progress:
            progress(f"{stats['applied']} applied, {stats['failed']} failed")

    try:
        stats["created"] = _resolve_targets(conn, client, rows)
        tid = {r["id"]: r["target_id"] for r in conn.execute(
            f"SELECT id, target_id FROM pending_changes WHERE id IN ({','.join('?' * len(rows))})", [r["id"] for r in rows])}
        for r in rows:
            r["target_id"] = tid[r["id"]]
        two_part = ("move", "restore")
        second: list[dict] = [r for r in rows if r["action"] in two_part and r["step"] == "added"]

        # 1. adds: copy/move to their target, restore back to Watch Later
        adds = [r for r in rows if r["action"] == "copy" or (r["action"] in two_part and r["step"] != "added")]
        dest = lambda r: wl if r["action"] == "restore" else r["target_id"]  # noqa: E731
        for pid in dict.fromkeys(dest(r) for r in adds):
            def ok(r, pid=pid):
                added_to(pid, r)
                if r["action"] in two_part and (r["action"] == "move" or r["target_id"]):
                    first_part_done(r)
                    second.append(r)
                else:
                    done(r)
            _run_chunks(client.add, pid, [r for r in adds if dest(r) == pid], ok, fail)
            report()

        # 2. removals from Watch Later: removes, and moves whose add succeeded
        def out_of_wl(r):
            removed_from(wl, r)
            v = db.video(conn, r["video_id"])
            if v and v["title"] in ("[Deleted video]", "[Private video]", "") and not db.sources_of(conn, r["video_id"]):
                _purge_video(conn, r["video_id"])
            done(r)

        def wl_failed(r, msg):
            fail(r, ("added to the playlist, but " if r["action"] == "move" else "") + "not removed from Watch Later: " + msg)
        _run_chunks(client.remove, wl, [r for r in rows if r["action"] == "remove"] +
                    [r for r in second if r["action"] == "move"], out_of_wl, wl_failed)
        report()

        # 3. restores: out of the playlist the undone move had put them in
        undo = [r for r in second if r["action"] == "restore"]
        for pid in dict.fromkeys(r["target_id"] for r in undo):
            def back(r, pid=pid):
                removed_from(pid, r)
                done(r)
            _run_chunks(client.remove, pid, [r for r in undo if r["target_id"] == pid], back,
                        lambda r, msg: fail(r, "back in Watch Later, but not removed from the playlist: " + msg))
            report()
    finally:
        conn.commit()
        if own:
            client.close()
    stats["remaining"] = conn.execute("SELECT count(*) FROM pending_changes WHERE status='approved'").fetchone()[0]
    return stats
