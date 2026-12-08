import json
import logging
import threading
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote

import markdown as md_lib
import nh3
from fastapi import Body, FastAPI, File, HTTPException, Query, Request, UploadFile
from fastapi.responses import HTMLResponse, PlainTextResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates

from . import chat, core, curate, db, llm, runner
from .apps import GENERIC_ICON, registry
from .config import cookies_path, load_config, youtube_api_key
from .youtube import links as linkmod
from .youtube import oauth
from .youtube.transcript import fmt_ts

log = logging.getLogger(__name__)
templates = Jinja2Templates(directory=Path(__file__).parent / "templates")


def render_md(text: str) -> str:
    """LLM/third-party Markdown -> sanitized HTML."""
    html = md_lib.markdown(text or "", extensions=["tables", "fenced_code", "sane_lists"])
    return nh3.clean(html, link_rel="noopener noreferrer nofollow")


def _localtime(iso: str) -> str:
    try:
        return datetime.fromisoformat(iso).astimezone().strftime("%d.%m %H:%M")
    except (TypeError, ValueError):
        return iso or ""


def _dur(s) -> str:
    return fmt_ts(s) if s else ""


def _ago(iso: str) -> str:
    """ISO timestamp -> '3 weeks ago'."""
    try:
        t = datetime.fromisoformat(iso)
        if t.tzinfo is None:
            t = t.astimezone()
        days = (datetime.now(t.tzinfo) - t).total_seconds() / 86400
    except (TypeError, ValueError):
        return (iso or "")[:10]
    for n, unit in ((365, "year"), (30, "month"), (7, "week"), (1, "day")):
        if days >= n:
            k = int(days // n)
            return f"{k} {unit}{'s' if k > 1 else ''} ago"
    return "today"


def _localdate(iso: str) -> str:
    try:
        return datetime.fromisoformat(iso).astimezone().strftime("%d.%m.%Y %H:%M")
    except (TypeError, ValueError):
        return iso or ""


templates.env.filters.update(md=render_md, localtime=_localtime, localdate=_localdate, dur=_dur, ago=_ago, loads=lambda s: json.loads(s or "[]"))


def _conn():
    return runner.conn()


def _ctx(request: Request, page: str, **kw) -> dict:
    c = _conn()
    counts = {r["verdict"] or "untriaged": r["n"] for r in c.execute(
        "SELECT verdict, count(*) n FROM videos WHERE status IN ('new','saved') GROUP BY verdict")}
    saved_n = c.execute("SELECT count(*) FROM videos WHERE status='saved'").fetchone()[0]
    c.close()
    cfg = load_config()
    return {"request": request, "page": page, "counts": counts, "saved_n": saved_n, "jobs": runner.running(),
            "ai_on": llm.ai_enabled(cfg), "ai_forced": llm.ai_forced_off(), **kw}


@asynccontextmanager
async def lifespan(app: FastAPI):
    stop = threading.Event()
    if getattr(app.state, "scheduler", True):
        threading.Thread(target=runner.scheduler, args=(stop,), daemon=True, name="scheduler").start()
    yield
    stop.set()


app = FastAPI(lifespan=lifespan, title="yt-triage")

AV = "coalesce(nullif((SELECT ch.thumb FROM channels ch WHERE ch.id=v.channel_id), ''), (SELECT ca.thumb FROM channel_avatars ca WHERE ca.channel_id=v.channel_id), '')"  # channel avatar URL for row v

ORDERS = {"score": "v.score IS NULL, v.score DESC, v.published_at DESC",
          "newest": "v.published_at DESC", "oldest": "v.published_at ASC",
          "shortest": "v.duration_s IS NULL, v.duration_s ASC", "position": "s.position ASC"}


# ── pages ──

@app.get("/", response_class=HTMLResponse)
def inbox(request: Request, verdict: str = "watch", source: str = "", status: str = "open", q: str = "",
          order: str = "score", max_min: int = 0, watched: str = "", page: int = 1):
    c = _conn()
    where, args = [], []
    join = ""
    if source:
        join = "JOIN video_sources s ON s.video_id=v.id AND s.source=?"
        args.append(source)
    elif order == "position":
        order = "score"
    if verdict == "untriaged":
        where.append("v.verdict IS NULL")
    elif verdict in db.VERDICTS:
        where.append("v.verdict=?")
        args.append(verdict)
    if status == "open":  # inbox default: new + saved
        where.append("v.status IN ('new','saved')")
    elif status != "all":
        where.append("v.status=?")
        args.append(status)
    if watched == "yes":
        where.append("v.watched_at IS NOT NULL")
    elif watched == "no":
        where.append("v.watched_at IS NULL")
    if max_min:
        where.append("v.duration_s <= ?")
        args.append(max_min * 60)
    for w in q.split():
        where.append("(v.title LIKE ? OR v.channel_title LIKE ? OR v.topics LIKE ? OR v.description LIKE ?)")
        args += [f"%{w}%"] * 4
    sql = f"FROM videos v {join}" + (" WHERE " + " AND ".join(where) if where else "")
    total = c.execute("SELECT count(*) " + sql, args).fetchone()[0]
    per = 60
    rows = c.execute(f"""SELECT v.*, (SELECT 1 FROM summaries m WHERE m.video_id=v.id) AS has_summary,
                         coalesce(nullif((SELECT ch.thumb FROM channels ch WHERE ch.id=v.channel_id), ''), (SELECT ca.thumb FROM channel_avatars ca WHERE ca.channel_id=v.channel_id), '') AS channel_thumb,
                         (SELECT group_concat(vs.source, char(31)) FROM video_sources vs WHERE vs.video_id=v.id) AS sources {sql}
                         ORDER BY {"v.status='saved' DESC, " if status == "open" else ""}{ORDERS.get(order, ORDERS['score'])}
                         LIMIT ? OFFSET ?""",
                     [*args, per, (page - 1) * per]).fetchall()
    hours = c.execute("SELECT coalesce(sum(v.duration_s),0) " + sql, args).fetchone()[0] / 3600
    playlists = c.execute("SELECT id, title, item_count FROM playlists ORDER BY title").fetchall()
    c.close()
    return templates.TemplateResponse(request, "inbox.html", _ctx(
        request, "inbox", rows=rows, total=total, hours=hours, playlists=playlists, page_no=page,
        pages=(total + per - 1) // per,
        f={"verdict": verdict, "source": source, "status": status, "q": q, "order": order, "max_min": max_min,
           "watched": watched}))


@app.get("/video/{vid}", response_class=HTMLResponse)
def video_page(request: Request, vid: str):
    c = _conn()
    v = db.video(c, vid)
    if v is None:
        raise HTTPException(404)
    ex = linkmod.extract(v["description"] or "")
    av = c.execute(f"SELECT {AV} FROM videos v WHERE v.id=?", (vid,)).fetchone()[0]
    data = dict(video=v, channel_thumb=av, channel_rating=db.channel_rating(c, v["channel_id"]) if v["channel_id"] else None,
                links=ex["links"], chapters=ex["chapters"], comments=db.comments_of(c, vid, 20),
                summary=db.summary_of(c, vid), sources=db.sources_of(c, vid),
                transcript=c.execute("SELECT language, is_generated, error, snippets IS NOT NULL AS ok "
                                     "FROM transcripts WHERE video_id=?", (vid,)).fetchone())
    c.close()
    return templates.TemplateResponse(request, "video.html", _ctx(request, "video", **data))


@app.get("/channels", response_class=HTMLResponse)
def channels_page(request: Request):
    c = _conn()
    rows = c.execute("""SELECT ch.*, cr.rating, (SELECT count(*) FROM videos v WHERE v.channel_id=ch.id) AS n,
                        (SELECT count(*) FROM videos v WHERE v.channel_id=ch.id AND v.verdict='watch') AS n_watch,
                        (SELECT count(*) FROM videos v WHERE v.channel_id=ch.id AND v.verdict='skip') AS n_skip,
                        (SELECT count(*) FROM videos v JOIN video_sources s ON s.video_id=v.id
                           WHERE v.channel_id=ch.id AND s.source='WL') AS n_wl,
                        (SELECT count(*) FROM videos v WHERE v.channel_id=ch.id AND v.verdict='summary') AS n_summary
                        FROM channels ch LEFT JOIN channel_ratings cr ON cr.channel_id=ch.id
                        ORDER BY coalesce(cr.rating, -1)=0, ch.title COLLATE NOCASE""").fetchall()
    last_sync = c.execute("SELECT started, ok, error FROM runs WHERE kind='subsync' ORDER BY id DESC LIMIT 1").fetchone()
    c.close()
    cfg = load_config()
    return templates.TemplateResponse(request, "channels.html", _ctx(
        request, "channels", rows=rows, google=oauth.status(cfg), last_sync=last_sync,
        max_age=cfg["general"]["max_age_days"],
        sync_hours=cfg["youtube"]["subscription_sync_hours"]))


# ── Google sign-in (subscription sync only) ──
_PENDING: dict[str, tuple[str, float]] = {}  # state -> (PKCE verifier, created)


@app.get("/oauth/start")
def oauth_start():
    url, state, verifier = oauth.start(load_config())
    now = datetime.now().timestamp()
    for s, (_, t) in list(_PENDING.items()):
        if now - t > 600:
            _PENDING.pop(s, None)
    _PENDING[state] = (verifier, now)
    return RedirectResponse(url, status_code=303)


@app.get("/oauth/callback")
def oauth_callback(state: str = "", code: str = "", error: str = ""):
    pending = _PENDING.pop(state, None)
    if error:
        return RedirectResponse(f"/channels?google_error={quote(error)}", status_code=303)
    if not pending or not code or datetime.now().timestamp() - pending[1] > 600:
        return RedirectResponse("/channels?google_error=" + quote("sign-in expired or invalid; try again"),
                                status_code=303)
    try:
        oauth.finish(load_config(), code, pending[0])
    except oauth.OAuthError as e:
        return RedirectResponse(f"/channels?google_error={quote(str(e))}", status_code=303)
    runner.start("subsync", "Sync subscriptions", runner.subsync_job)
    return RedirectResponse("/channels?google_connected=1", status_code=303)


@app.post("/api/google/disconnect")
def google_disconnect():
    oauth.disconnect(load_config())
    return {"ok": True}


@app.post("/api/subscriptions/sync")
def subscriptions_sync():
    if not oauth.status(load_config())["connected"]:
        raise HTTPException(409, "Connect your YouTube account first")
    return {"started": runner.start("subsync", "Sync subscriptions", runner.subsync_job)}


@app.get("/playlists", response_class=HTMLResponse)
def playlists_page(request: Request):
    c = _conn()
    rows = c.execute("""SELECT p.*, (SELECT count(*) FROM video_sources s JOIN videos v ON v.id=s.video_id
                        WHERE s.source=p.id AND v.verdict IS NULL) AS untriaged,
                        (SELECT s.video_id FROM video_sources s WHERE s.source=p.id ORDER BY s.position LIMIT 1) AS cover,
                        (SELECT count(*) FROM video_sources s JOIN videos v ON v.id=s.video_id
                           WHERE s.source=p.id AND v.verdict='watch') AS n_watch,
                        (SELECT coalesce(sum(v.duration_s),0) FROM video_sources s JOIN videos v ON v.id=s.video_id
                           WHERE s.source=p.id) AS secs
                        FROM playlists p ORDER BY p.id<>'WL', title""").fetchall()
    c.close()
    cfg = load_config()
    return templates.TemplateResponse(request, "playlists.html", _ctx(
        request, "playlists", rows=rows, has_cookies=cookies_path(cfg) is not None,
        cookies_file=cfg["youtube"]["cookies_file"]))


HISTORY_PAGE = 100
H_AT = "CASE WHEN h.watched_at<>'' THEN h.watched_at ELSE h.imported_at END"  # watch time (sync time if unknown)


def _date_bound(s: str, end: bool = False):
    """'2021' | '2021-05' | '2021-05-14' -> first (or, with end, last) day it covers; None if empty/invalid."""
    import calendar
    from datetime import date
    try:
        parts = [int(x) for x in (s or "").strip().split("-")]
        if not parts or len(parts) > 3 or not 1900 < parts[0] < 3000:
            return None
        y, m, d = parts[0], parts[1] if len(parts) > 1 else (12 if end else 1), parts[2] if len(parts) > 2 else 0
        return date(y, m, d or (calendar.monthrange(y, m)[1] if end else 1))
    except (ValueError, IndexError):
        return None


def _utc_midnight(d) -> str:
    """Local midnight of date d as a UTC ISO string (history times are stored in UTC)."""
    return datetime(d.year, d.month, d.day).astimezone().astimezone(timezone.utc).isoformat(timespec="seconds")


LENGTHS = {"u1": (None, 60), "1-4": (61, 240), "4-20": (241, 1200), "20-60": (1201, 3600), "60+": (3601, None)}
MEANING_K = 300  # meaning search: how many nearest videos are listed


@app.get("/history", response_class=HTMLResponse)
def history_page(request: Request, q: str = "", channel: str = "", start: str = "", end: str = "", order: str = "",
                 length: list[str] = Query(default=[]), mode: str = "", page: int = 1):
    """Watch history. Each row is one video (latest watch in the selected period); re-watches are counted.
    Text mode: FTS5 (prefix words, bm25). Meaning mode: embeddings, nearest MEANING_K videos within the filters.
    Synced entries share their sync time; insertion order (rowid) keeps the feed's newest-first order among them."""
    from datetime import timedelta
    from . import embed
    q = q.strip()
    mode = "meaning" if mode == "meaning" else "text"
    length = [k for k in LENGTHS if k in length]  # several ranges allowed (OR), kept in display order
    order = order if order in ("relevance", "newest", "oldest") else ("relevance" if q else "newest")
    if order == "relevance" and not q:
        order = "newest"
    d0, d1 = _date_bound(start), _date_bound(end, end=True)
    if d0 and d1 and d0 > d1:
        d0, d1 = _date_bound(end), _date_bound(start, end=True)
    cfg = load_config()
    c = _conn()
    if c.execute("SELECT 1 FROM history_fts LIMIT 1").fetchone() is None:
        core.index_history(c)  # first use after an upgrade: build the index once

    # filters: (sql, args) pieces; the timeline uses all but the date range
    filt: list[tuple[str, list]] = []
    if channel:
        filt.append(("h.channel_id=?", [channel]))
    if length:
        conds, largs = [], []
        for k in length:
            lo, hi = LENGTHS[k]
            conds.append("hm.duration_s >= ?" if hi is None else "hm.duration_s <= ?" if lo is None
                         else "hm.duration_s BETWEEN ? AND ?")
            largs += [x for x in (lo, hi) if x is not None]
        filt.append(("(" + " OR ".join(conds) + ")", largs))
    dates: list[tuple[str, list]] = []
    if d0:
        dates.append((f"{H_AT} >= ?", [_utc_midnight(d0)]))
    if d1:
        dates.append((f"{H_AT} < ?", [_utc_midnight(d1 + timedelta(days=1))]))
    FROM = "FROM watch_history h LEFT JOIN history_meta hm ON hm.video_id=h.video_id"

    def where(parts):
        return " AND ".join(["1=1", *(p for p, _ in parts)]), [a for _, xs in parts for a in xs]

    cte, join, cte_args, fuzzy, note = "", "", [], False, ""
    hits: list[tuple[str, float]] | None = None  # meaning mode result
    if q and mode == "text":
        fq = core.fts_query(q)
        n = c.execute("SELECT count(*) FROM history_fts WHERE history_fts MATCH ?", (fq,)).fetchone()[0] if fq else 0
        if n:
            # MATERIALIZED: bm25() only works in a direct FTS query, so the planner must not inline it
            cte = ("WITH m AS MATERIALIZED (SELECT video_id AS vid, bm25(history_fts, 0, 3.0, 1.5, 0.5) AS rel "
                   "FROM history_fts WHERE history_fts MATCH ?) ")
            join, cte_args = "JOIN m ON m.vid=h.video_id", [fq]
        else:  # no word-prefix match: fall back to substring ("craft" inside "Minecraft")
            fuzzy = True
            filt.append(("(h.title LIKE ? OR h.channel_title LIKE ?)", [f"%{q}%"] * 2))
    elif q and mode == "meaning":
        def allowed(parts):
            if not parts:
                return None
            w, a = where(parts)
            return {r[0] for r in c.execute(f"SELECT DISTINCT h.video_id {FROM} WHERE {w}", a)}
        try:
            if not c.execute("SELECT 1 FROM history_embeddings WHERE model=? LIMIT 1",
                             (cfg["embed"]["model"],)).fetchone():
                note = "Meaning search needs the index first: Sources → “Index for meaning search”."
                hits, tl_hits = [], []
            else:
                hits = embed.search_history(c, cfg, q, allowed(filt + dates), MEANING_K)
                tl_hits = embed.search_history(c, cfg, q, allowed(filt), MEANING_K) if dates else hits
                # partial index (job still running or stopped): those videos can't match, so say so
                w, a = where(filt + dates)
                missing = c.execute(
                    f"""SELECT count(DISTINCT h.video_id) {FROM}
                        LEFT JOIN history_embeddings e ON e.video_id=h.video_id AND e.model=?
                        WHERE {w} AND e.video_id IS NULL AND h.title<>'' AND h.title NOT LIKE 'https://%'""",
                    [cfg["embed"]["model"], *a]).fetchone()[0]
                if missing:
                    note = (f"{missing:,} video{'s' if missing != 1 else ''} in these filters "
                            f"{'are' if missing != 1 else 'is'} not indexed yet, so meaning search can't find "
                            "them: Sources → “Index for meaning search”.")
        except llm.LLMDisabled:
            note = "Meaning search uses the embedding model, which counts as AI: switch AI on to use it."
            hits, tl_hits = [], []
        ids = [v for v, _ in hits]
        sim = dict(hits)
        filt = [(f"h.video_id IN ({','.join('?' * len(ids)) or 'NULL'})", ids)]
        tl_filter = [(f"h.video_id IN ({','.join('?' * len(tl_hits)) or 'NULL'})", [v for v, _ in tl_hits])]

    tl_w, tl_a = where(tl_filter if hits is not None else filt)
    months = c.execute(f"{cte}SELECT substr({H_AT}, 1, 7) AS m, count(*) AS n {FROM} {join} WHERE {tl_w} "
                       "GROUP BY m ORDER BY m", [*cte_args, *tl_a]).fetchall()
    w, wa = where(filt if hits is not None else filt + dates)
    args = [*cte_args, *wa]
    total = c.execute(f"{cte}SELECT count(DISTINCT h.video_id) {FROM} {join} WHERE {w}", args).fetchone()[0]
    page = max(1, page)
    sel = f"""{cte}SELECT h.video_id, max(h.title) AS title, max(h.channel_id) AS channel_id,
               max(h.channel_title) AS channel_title, max({H_AT}) AS at, max(h.watched_at<>'') AS exact,
               count(*) AS times, v.id AS tracked, v.verdict, v.score,
               coalesce(v.duration_s, hm.duration_s) AS duration_s, hm.available
        {FROM} LEFT JOIN videos v ON v.id=h.video_id {join} WHERE {w} GROUP BY h.video_id"""
    if hits is not None:  # meaning: rank in Python by similarity (or by date if asked), then page
        rows = c.execute(sel, args).fetchall()
        key = {"relevance": lambda r: -sim.get(r["video_id"], 0), "newest": lambda r: r["at"] or ""}.get(order)
        rows = sorted(rows, key=key or (lambda r: r["at"] or ""), reverse=order == "newest")
        rows = rows[(page - 1) * HISTORY_PAGE:page * HISTORY_PAGE]
    else:
        sort = {"relevance": "min(m.rel), at DESC" if join else "at DESC",
                "newest": "at DESC, min(h.rowid)", "oldest": "at ASC, min(h.rowid) DESC"}[order]
        rows = c.execute(f"{sel} ORDER BY {sort} LIMIT ? OFFSET ?",
                         [*args, HISTORY_PAGE, (page - 1) * HISTORY_PAGE]).fetchall()
    top = c.execute("""SELECT channel_id, max(channel_title) AS title, count(DISTINCT video_id) AS n FROM watch_history
                       WHERE channel_id<>'' GROUP BY channel_id ORDER BY n DESC LIMIT 12""").fetchall()
    ch_title = c.execute("SELECT max(channel_title) FROM watch_history WHERE channel_id=?",
                         (channel,)).fetchone()[0] if channel else ""
    stats = core.history_stats(c)
    cover = core.history_coverage(c, cfg["embed"]["model"])
    c.close()

    days: list[tuple[str, list]] = []  # group by local calendar day (date orders only)
    for r in rows:
        if order == "relevance":
            day = ""
        else:
            try:
                day = datetime.fromisoformat(r["at"]).astimezone().strftime("%A, %d %B %Y")
            except (TypeError, ValueError):
                day = "Unknown date"
        if not days or days[-1][0] != day:
            days.append((day, []))
        days[-1][1].append(r)

    # timeline: every month from the first to the last match, zeros included
    timeline, peak = [], max((m["n"] for m in months), default=0)
    if months:
        counts = {m["m"]: m["n"] for m in months}
        y, mo = map(int, months[0]["m"].split("-"))
        ly, lmo = map(int, months[-1]["m"].split("-"))
        sel0 = d0.strftime("%Y-%m") if d0 else ""
        sel1 = d1.strftime("%Y-%m") if d1 else ""
        while (y, mo) <= (ly, lmo):
            k = f"{y:04d}-{mo:02d}"
            timeline.append({"m": k, "y": y, "mo": mo, "n": counts.get(k, 0),
                             "sel": bool(d0 or d1) and (not sel0 or k >= sel0) and (not sel1 or k <= sel1)})
            y, mo = (y + 1, 1) if mo == 12 else (y, mo + 1)
    years: list[dict] = []
    for t in timeline:
        if not years or years[-1]["y"] != t["y"]:
            years.append({"y": t["y"], "months": 0, "n": 0})
        years[-1]["months"] += 1
        years[-1]["n"] += t["n"]

    state = {"q": q, "channel": channel, "start": d0.isoformat() if d0 else "", "end": d1.isoformat() if d1 else "",
             "length": length, "mode": "meaning" if mode == "meaning" else "",
             "order": order if order != ("relevance" if q else "newest") else ""}

    def url(**kw) -> str:
        from urllib.parse import urlencode
        p = {**state, **kw}
        return "/history" + ("?" + urlencode({k: v for k, v in p.items() if v}, doseq=True) if any(p.values()) else "")

    def toggle_length(k: str) -> list[str]:
        return [x for x in LENGTHS if (x in length) != (x == k)]

    return templates.TemplateResponse(request, "history.html", _ctx(
        request, "history", days=days, total=total, top=top, stats=stats, cover=cover, ch_title=ch_title,
        fuzzy=fuzzy, note=note, meaning_k=MEANING_K, timeline=timeline, years=years, peak=peak, url=url,
        cur_order=order, cur_mode=mode, toggle_length=toggle_length, **state, d0=d0, d1=d1,
        pg=page, pages=max(1, -(-total // HISTORY_PAGE)), has_cookies=cookies_path(cfg) is not None,
        has_key=bool(youtube_api_key()), cookies_file=cfg["youtube"]["cookies_file"]))


@app.get("/apps", response_class=HTMLResponse)
def apps_page(request: Request):
    c = _conn()
    outputs = c.execute("SELECT app, count(*) n FROM outputs GROUP BY app").fetchall()
    c.close()
    counts = {r["app"]: r["n"] for r in outputs}
    return templates.TemplateResponse(request, "apps.html", _ctx(
        request, "apps", apps=registry(), counts_by_app=counts, total_outputs=sum(counts.values()),
        generic_icon=GENERIC_ICON))


@app.get("/apps/{name}", response_class=HTMLResponse)
def app_page(request: Request, name: str):
    apps = registry()
    if name not in apps:
        raise HTTPException(404, "No such mini-app")
    if apps[name].href:
        return RedirectResponse(apps[name].href)
    c = _conn()
    playlists = c.execute("SELECT * FROM playlists ORDER BY title").fetchall()
    outputs = c.execute("SELECT id, title, created_at FROM outputs WHERE app=? ORDER BY id DESC LIMIT 100",
                        (name,)).fetchall()
    c.close()
    return templates.TemplateResponse(request, "app.html", _ctx(
        request, "apps", name=name, a=apps[name], playlists=playlists, outputs=outputs, generic_icon=GENERIC_ICON))


@app.get("/curate", response_class=HTMLResponse)
def curate_page(request: Request, tab: str = "filter"):
    """Watch Later curator: filters + checklist (tab=filter), proposed changes (tab=pending)."""
    cfg = load_config()
    f = curate.clean_filters(dict(request.query_params))
    c = _conn()
    try:
        rows, note = curate.filter_wl(c, cfg, f) if tab == "filter" and curate.active(f) else ([], "")
        wl = c.execute(f"""SELECT count(*), coalesce(sum(v.title IN {curate.GONE_TITLES}), 0)
                           FROM video_sources s JOIN videos v ON v.id=s.video_id WHERE s.source=?""",
                       (db.WATCH_LATER,)).fetchone()
        runs = c.execute("SELECT id, prompt, candidates, json_array_length(result) AS matched, created_at "
                         "FROM curate_runs ORDER BY id DESC LIMIT 15").fetchall()
        targets = [r["title"] for r in c.execute("SELECT title FROM playlists WHERE id <> ? ORDER BY title",
                                                 (db.WATCH_LATER,))]
        pend = curate.pending(c)
        log_rows = curate.done_log(c) if tab == "done" else []
        ov = curate.overview(c) if tab == "filter" else None
        cid_title = (c.execute("SELECT max(channel_title) FROM videos WHERE channel_id=?", (f["cid"],)).fetchone()[0]
                     if f["cid"] else "")
        topics = curate.wl_topics(c)
    finally:
        c.close()
    if curate.PURGATORY not in targets:
        targets.insert(0, curate.PURGATORY)
    return templates.TemplateResponse(request, "curate.html", _ctx(
        request, "apps", tab=tab, cf=f, filtered=curate.active(f), rows=rows, note=note, wl_total=wl[0],
        wl_gone=wl[1], runs=runs, targets=targets, pend=pend, topics=topics, actions=curate.ACTIONS,
        purgatory=curate.PURGATORY, log_rows=log_rows, labels=curate.LABELS, ov=ov, cid_title=cid_title,
        applying=runner.JOBS.get("apply", {}).get("state") == "running", hours=sum(r["duration_s"] or 0 for r in rows) / 3600))


@app.get("/outputs", response_class=HTMLResponse)
def outputs_page(request: Request):
    c = _conn()
    outputs = c.execute("SELECT id, app, title, created_at FROM outputs ORDER BY id DESC LIMIT 500").fetchall()
    c.close()
    return templates.TemplateResponse(request, "outputs.html", _ctx(
        request, "apps", outputs=outputs, apps=registry()))


@app.get("/outputs/{oid}", response_class=HTMLResponse)
def output_page(request: Request, oid: int):
    c = _conn()
    o = c.execute("SELECT * FROM outputs WHERE id=?", (oid,)).fetchone()
    c.close()
    if o is None:
        raise HTTPException(404)
    return templates.TemplateResponse(request, "output.html", _ctx(request, "apps", o=o, apps=registry()))


@app.get("/outputs/{oid}.md", response_class=PlainTextResponse)
def output_md(oid: int):
    c = _conn()
    o = c.execute("SELECT * FROM outputs WHERE id=?", (oid,)).fetchone()
    c.close()
    if o is None:
        raise HTTPException(404)
    return PlainTextResponse(f"# {o['title']}\n\n{o['markdown']}", headers={
        "Content-Disposition": f'attachment; filename="output-{oid}.md"'})


@app.get("/chat", response_class=HTMLResponse)
def chat_page(request: Request):
    return templates.TemplateResponse(request, "chat.html", _ctx(request, "chat"))


@app.get("/settings", response_class=HTMLResponse)
def settings_page(request: Request):
    cfg = load_config()
    c = _conn()
    data = dict(profile=db.profile(c), cfg=cfg, has_api_key=bool(youtube_api_key()),
                has_cookies=cookies_path(cfg) is not None,
                runs=c.execute("SELECT * FROM runs ORDER BY id DESC LIMIT 15").fetchall())
    c.close()
    return templates.TemplateResponse(request, "settings.html", _ctx(request, "settings", **data))


# ── API ──

_FAVICON = (Path(__file__).parent / "static" / "favicon.svg").read_bytes()


@app.get("/favicon.svg", include_in_schema=False)
@app.get("/favicon.ico", include_in_schema=False)
def favicon():
    return Response(_FAVICON, media_type="image/svg+xml", headers={"Cache-Control": "max-age=86400"})


@app.get("/api/state")
def state():
    return {"jobs": runner.running(), "ai_on": llm.ai_enabled(load_config()), "ai_forced": llm.ai_forced_off()}


@app.post("/api/ai")
def ai_switch(body: dict = Body(...)):
    on = bool(body.get("on"))
    if on and llm.ai_forced_off():
        raise HTTPException(409, f"AI is forced off by {llm.FORCE_OFF_ENV}; unset it and restart to turn AI on")
    c = _conn()
    try:
        llm.set_ai_enabled(c, on)
    finally:
        c.close()
    return {"ai_on": llm.ai_enabled(load_config())}


@app.post("/api/run")
def run_now():
    return {"started": runner.start("cycle", "Check subscriptions", runner.cycle)}


@app.post("/api/triage")
def triage_now(body: dict = Body(default={})):
    ids = body.get("ids")
    if body.get("source"):
        c = _conn()
        ids = [r["video_id"] for r in c.execute(
            "SELECT s.video_id FROM video_sources s JOIN videos v ON v.id=s.video_id WHERE s.source=? AND v.verdict IS NULL",
            (body["source"],))]
        c.close()
        if not ids:
            return {"started": False}
    key =f"triage:{ids[0]}" if ids and len(ids) == 1 else "triage"
    return {"started": runner.start(key, "Triage", runner.triage_job, body.get("limit"), ids)}


@app.post("/api/video/{vid}")
def update_video(vid: str, body: dict = Body(...)):
    c = _conn()
    if db.video(c, vid) is None:
        raise HTTPException(404)
    if "status" in body:
        if body["status"] not in db.STATUSES:
            raise HTTPException(400, "bad status")
        c.execute("UPDATE videos SET status=? WHERE id=?", (body["status"], vid))
    if "user_verdict" in body:
        uv = body["user_verdict"] if body["user_verdict"] in ("up", "down") else None
        c.execute("UPDATE videos SET user_verdict=? WHERE id=?", (uv, vid))
    if "verdict" in body:  # manual override
        db.set_triage(c, vid, body["verdict"], body.get("score"), body.get("reason", "set by you"), None, "user")
    if "notes" in body:
        c.execute("UPDATE videos SET notes=? WHERE id=?", (str(body["notes"])[:5000], vid))
    if "watched" in body:  # informational flag only: no status or triage change
        c.execute("UPDATE videos SET watched_at=? WHERE id=?", (db.now() if body["watched"] else None, vid))
    c.commit()
    c.close()
    return {"ok": True}


@app.post("/api/video/{vid}/summarize")
def summarize_video(vid: str):
    return {"started": runner.start(f"summarize:{vid}", "Summary", runner.summarize_job, vid)}


@app.get("/api/video/{vid}/transcript", response_class=PlainTextResponse)
def transcript_text(vid: str):
    from .youtube.transcript import as_text
    c = _conn()
    t = core.get_transcript(c, load_config(), vid)
    c.close()
    return t.get("error") or as_text(t["snippets"])


@app.post("/api/channels")
def add_channel(body: dict = Body(...)):
    c = _conn()
    try:
        cid, title = core.add_channel(c, load_config(), body["url"], _rating(body.get("rating")))
    except Exception as e:  # noqa: BLE001
        raise HTTPException(400, f"Could not add channel: {e}")
    finally:
        c.close()
    return {"id": cid, "title": title}


@app.post("/api/channels/import")
async def import_channels(file: UploadFile = File(...)):
    data = await file.read()
    c = _conn()
    n = core.import_subscriptions(c, data)
    c.close()
    return {"added": n}


def _rating(v) -> int | None:
    """'' / None = unrated; otherwise an integer 0-10."""
    if v in (None, ""):
        return None
    try:
        r = int(v)
    except (TypeError, ValueError):
        raise HTTPException(400, "rating must be 0-10")
    if not db.RATING_MUTE <= r <= db.RATING_ALWAYS:
        raise HTTPException(400, "rating must be 0-10")
    return r


@app.post("/api/channels/{cid}")
def update_channel(cid: str, body: dict = Body(...)):
    """Works for any channel id, followed or not (a rating can be set from a Watch Later video's page)."""
    c = _conn()
    if body.get("delete"):
        c.execute("DELETE FROM channels WHERE id=?", (cid,))
    elif "rating" in body:
        try:
            db.set_channel_rating(c, cid, _rating(body["rating"]))
        except HTTPException:
            c.close()
            raise
        if body.get("apply"):  # re-apply to this channel's untouched videos
            c.execute("UPDATE videos SET verdict=NULL WHERE channel_id=? AND status='new' AND user_verdict IS NULL",
                      (cid,))
    c.commit()
    c.close()
    return {"ok": True}


@app.post("/api/playlists/import")
def import_playlist(body: dict = Body(...)):
    url = body["url"].strip()
    wl = url.upper() in ("WL", "WATCH_LATER") or "list=WL" in url
    key = "import:WL" if wl else f"import:{url}"
    return {"started": runner.start(key, "Import Watch Later" if wl else "Import playlist", runner.import_job,
                                    "WL" if wl else url)}


@app.post("/api/history/import")
async def import_history(file: UploadFile = File(...)):
    data = await file.read()
    c = _conn()
    try:
        return core.import_watch_history(c, data)
    except ValueError as e:
        raise HTTPException(400, str(e))
    finally:
        c.close()


@app.post("/api/history/{vid}/track")
def history_track(vid: str):
    """Add a history video to yt-triage (untriaged, marked watched) so it can be triaged/summarized like any other."""
    c = _conn()
    try:
        h = c.execute("""SELECT max(title) AS title, max(channel_id) AS channel_id, max(channel_title) AS channel_title,
                         max(CASE WHEN watched_at<>'' THEN watched_at ELSE imported_at END) AS at
                         FROM watch_history WHERE video_id=?""", (vid,)).fetchone()
        if h["at"] is None:
            raise HTTPException(404, "Not in your watch history")
        db.upsert_video(c, vid, title=h["title"], channel_id=h["channel_id"], channel_title=h["channel_title"],
                        meta_source="history")
        c.execute("UPDATE videos SET watched_at=coalesce(watched_at, ?) WHERE id=?", (h["at"], vid))
        c.commit()
    finally:
        c.close()
    return {"ok": True}


@app.post("/api/history/enrich")
def history_enrich():
    return {"started": runner.start("history_enrich", "Look up history details", runner.history_enrich_job)}


@app.post("/api/history/embed")
def history_embed():
    return {"started": runner.start("history_embed", "Index history for meaning search", runner.history_embed_job)}


@app.post("/api/history/sync")
def history_sync():
    return {"started": runner.start("history", "Sync watch history", runner.history_job)}


@app.post("/api/jobs/dismiss")
def jobs_dismiss(body: dict = Body(default={})):
    runner.dismiss(body.get("key"))
    return {"jobs": runner.running()}


@app.post("/api/playlists/{pid}/delete")
def delete_playlist(pid: str):
    c = _conn()
    c.execute("DELETE FROM video_sources WHERE source=?", (pid,))
    c.execute("DELETE FROM playlists WHERE id=?", (pid,))
    c.commit()
    c.close()
    return {"ok": True}


@app.post("/api/apps/{name}")
def run_app(name: str, body: dict = Body(default={})):
    if name not in registry():
        raise HTTPException(404)
    return {"started": runner.start(f"app:{name}", registry()[name].title, runner.app_job, name, body)}


@app.post("/api/curate/propose")
def curate_propose(body: dict = Body(...)):
    c = _conn()
    try:
        return curate.propose(c, [str(i) for i in body.get("ids", [])], body.get("action", ""),
                              body.get("target", ""), body.get("reasons") or {}, "user")
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    finally:
        c.close()


@app.post("/api/curate/discard")
def curate_discard(body: dict = Body(default={})):
    c = _conn()
    try:
        return {"discarded": curate.discard(c, None if body.get("all") else body.get("ids", []))}
    finally:
        c.close()


@app.post("/api/curate/approve")
def curate_approve(body: dict = Body(default={})):
    """Approve proposals (ids, or all) and start applying approved changes on YouTube. The only path to a YouTube
    write: the LLM tools can propose but not approve."""
    c = _conn()
    try:
        n = curate.approve(c, None if body.get("all") else body.get("ids", []))
    finally:
        c.close()
    return {"approved": n, "started": runner.start("apply", "Apply changes on YouTube", runner.apply_job)}


@app.post("/api/curate/undo")
def curate_undo(body: dict = Body(...)):
    """Put done removes/moves back (ids of Done-tab rows) and start applying. Like approve, a web-UI-only path."""
    c = _conn()
    try:
        out = curate.undo(c, [int(i) for i in body.get("ids", [])])
    finally:
        c.close()
    out["started"] = runner.start("apply", "Apply changes on YouTube", runner.apply_job) if out["queued"] else False
    return out


@app.post("/api/curate/apply")
def curate_apply():
    """Resume applying changes that are already approved (e.g. after a stopped run)."""
    return {"started": runner.start("apply", "Apply changes on YouTube", runner.apply_job)}


@app.post("/api/curate/prompt")
def curate_prompt(body: dict = Body(...)):
    prompt = str(body.get("prompt", "")).strip()
    if not prompt:
        raise HTTPException(400, "Describe which videos to find")
    if not llm.ai_enabled(load_config()):
        raise HTTPException(409, "AI is switched off (kill switch)")
    return {"started": runner.start("curate", "Prompt filter", runner.curate_prompt_job, prompt,
                                    body.get("filters") or {})}


@app.get("/api/curate/last-run")
def curate_last_run():
    c = _conn()
    r = c.execute("SELECT id FROM curate_runs ORDER BY id DESC LIMIT 1").fetchone()
    c.close()
    return {"run": r["id"] if r else None}


@app.post("/api/outputs/{oid}/delete")
def delete_output(oid: int):
    c = _conn()
    c.execute("DELETE FROM outputs WHERE id=?", (oid,))
    c.commit()
    c.close()
    return {"ok": True}


@app.post("/api/chat")
def chat_api(body: dict = Body(...)):
    c = _conn()
    try:
        out = chat.run(c, load_config(), body.get("messages", []))
    except Exception as e:  # noqa: BLE001
        log.exception("chat failed")
        out = {"reply": f"Error: {e}", "tool_calls": []}
    finally:
        c.close()
    out["html"] = render_md(out["reply"])
    return out


@app.post("/api/settings/profile")
def save_profile(body: dict = Body(...)):
    c = _conn()
    db.set_setting(c, "profile", body["profile"])
    c.close()
    return {"ok": True}


@app.post("/api/retriage")
def retriage(body: dict = Body(default={})):
    """Clear model verdicts (not your feedback or manual ones) on unwatched videos so they get re-triaged."""
    c = _conn()
    n = c.execute("""UPDATE videos SET verdict=NULL WHERE status='new' AND triaged_by NOT IN ('user')
                     AND user_verdict IS NULL""").rowcount
    c.commit()
    c.close()
    started = runner.start("triage", "Triage", runner.triage_job, None, None) if body.get("start") else False
    return {"cleared": n, "started": started}


@app.get("/out/{vid}")
def open_on_youtube(vid: str):
    """Marks the video as done when you open it on YouTube."""
    c = _conn()
    c.execute("UPDATE videos SET status='done' WHERE id=? AND status IN ('new','saved')", (vid,))
    c.commit()
    c.close()
    return RedirectResponse(f"https://www.youtube.com/watch?v={vid}")
