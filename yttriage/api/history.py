"""Watch history: search (text or meaning), timeline, coverage, and the import/sync/index jobs."""
import calendar
from datetime import date, datetime, timedelta, timezone

from fastapi import APIRouter, Body, File, HTTPException, Query, UploadFile

from .. import core, db, llm, runner
from ..config import cookies_path, load_config, youtube_api_key
from ..youtube import portability
from .deps import conn, parse_pct, parse_rating, rows

router = APIRouter(tags=["history"])

PAGE = 100
H_AT = "CASE WHEN h.watched_at<>'' THEN h.watched_at ELSE h.imported_at END"  # watch time (sync time if unknown)
LENGTHS = {"u1": (None, 60), "1-4": (61, 240), "4-20": (241, 1200), "20-60": (1201, 3600), "60+": (3601, None)}
MEANING_K = 300  # meaning search: how many nearest videos are listed


def _date_bound(s: str, end: bool = False):
    """'2021' | '2021-05' | '2021-05-14' -> first (or, with end, last) day it covers; None if empty/invalid."""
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


def _by_day(found: list[dict], order: str) -> list[dict]:
    """Rows grouped by local calendar day (date orders only; relevance is one unlabelled group)."""
    days: list[dict] = []
    for r in found:
        r["tracked"], r["exact"] = bool(r["tracked"]), bool(r["exact"])
        if order == "relevance":
            day = ""
        else:
            try:
                day = datetime.fromisoformat(r["at"]).astimezone().strftime("%A, %d %B %Y")
            except (TypeError, ValueError):
                day = "Unknown date"
        if not days or days[-1]["day"] != day:
            days.append({"day": day, "rows": []})
        days[-1]["rows"].append(r)
    return days


@router.get("/history")
def history(q: str = "", channel: str = "", start: str = "", end: str = "", order: str = "",
            length: list[str] = Query(default=[]), mode: str = "", page: int = 1, offset: int | None = None,
            rows_only: bool = False):
    """One row per video (latest watch in the selected period); re-watches are counted.
    Text mode: FTS5 (prefix words, bm25). Meaning mode: embeddings, nearest MEANING_K videos within the filters.
    Synced entries share their sync time; insertion order (rowid) keeps the feed's newest-first order among them.
    Paged by offset (infinite scroll) or page; rows_only (later pages) skips the timeline, side panel and stats."""
    from .. import embed
    q = q.strip()
    mode = "meaning" if mode == "meaning" else "text"
    length = [k for k in LENGTHS if k in length]  # several ranges allowed (OR), kept in display order
    order = order if order in ("relevance", "newest", "oldest") else ("relevance" if q else "newest")
    if order == "relevance" and not q:
        order = "newest"
    d0, d1 = _date_bound(start), _date_bound(end, end=True)
    if d0 and d1 and d0 > d1:
        d0, d1 = _date_bound(end), _date_bound(start, end=True)
    page = max(1, page)
    offset = max(0, offset) if offset is not None else (page - 1) * PAGE
    cfg = load_config()
    with conn() as c:
        if c.execute("SELECT 1 FROM history_fts LIMIT 1").fetchone() is None:
            core.index_history(c)  # first use after an upgrade: build the index once

        # filters: (sql, args) pieces; the timeline uses all but the date range
        # removed/private videos are never listed (they stay in the stats and coverage counts)
        filt: list[tuple[str, list]] = [(core.HISTORY_AVAILABLE_SQL, [])]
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
        FROM = ("FROM watch_history h LEFT JOIN history_meta hm ON hm.video_id=h.video_id "
                "LEFT JOIN videos v ON v.id=h.video_id LEFT JOIN history_progress hp ON hp.video_id=h.video_id")
        assume = core.assume_info(c, cfg)
        secs = core.watch_secs_sql(cfg, assume["pct"])  # estimated seconds watched per history entry

        def where(parts):
            return " AND ".join(["1=1", *(p for p, _ in parts)]), [a for _, xs in parts for a in xs]

        cte, join, cte_args, fuzzy, note = "", "", [], False, ""
        hits: list[tuple[str, float]] | None = None  # meaning mode result
        tl_filter: list[tuple[str, list]] = []
        sim: dict[str, float] = {}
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
                w, a = where(parts)
                return {r[0] for r in c.execute(f"SELECT DISTINCT h.video_id {FROM} WHERE {w}", a)}
            try:
                if not c.execute("SELECT 1 FROM history_embeddings WHERE model=? LIMIT 1",
                                 (cfg["embed"]["model"],)).fetchone():
                    note = "Meaning search needs the index first: Sources → “Index for meaning search”."
                    hits, tl_hits = [], []
                else:
                    hits = embed.search_history(c, cfg, q, allowed(filt + dates), MEANING_K)
                    tl_hits = (embed.search_history(c, cfg, q, allowed(filt), MEANING_K)
                               if dates and not rows_only else hits)  # timeline only: not needed for later pages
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

        months = []
        if not rows_only:
            tl_w, tl_a = where(tl_filter if hits is not None else filt)
            months = c.execute(f"{cte}SELECT substr({H_AT}, 1, 7) AS m, count(*) AS n, sum({secs}) AS s {FROM} {join} "
                               f"WHERE {tl_w} GROUP BY m ORDER BY m", [*cte_args, *tl_a]).fetchall()
        w, wa = where(filt if hits is not None else filt + dates)
        args = [*cte_args, *wa]
        total = c.execute(f"{cte}SELECT count(DISTINCT h.video_id) {FROM} {join} WHERE {w}", args).fetchone()[0]
        watch = None
        if not rows_only:  # estimated watch time of everything listed (re-watches count again)
            watch = dict(c.execute(
                f"""{cte}SELECT coalesce(sum({secs}), 0) AS s, count(*) AS entries,
                       coalesce(sum({core.WATCHED_PCT_SQL} IS NOT NULL), 0) AS known,
                       coalesce(sum(coalesce(v.duration_s, hm.duration_s) IS NULL), 0) AS no_length
                    {FROM} {join} WHERE {w}""", args).fetchone())
            watch["assumed_pct"], watch["assume"] = assume["pct"], assume
            watch["max_s"] = core.max_watch_s(cfg)
        sel = f"""{cte}SELECT h.video_id, max(h.title) AS title, max(h.channel_id) AS channel_id,
                   max(h.channel_title) AS channel_title, max({H_AT}) AS at, max(h.watched_at<>'') AS exact,
                   count(*) AS times, v.id IS NOT NULL AS tracked, v.verdict, v.score, v.user_rating, v.watched_pct, hp.pct AS yt_pct,
                   coalesce(v.duration_s, hm.duration_s) AS duration_s, hm.available
            {FROM} {join} WHERE {w} GROUP BY h.video_id"""
        if hits is not None:  # meaning: rank in Python by similarity (or by date if asked), then page
            found = rows(c.execute(sel, args))
            found.sort(key=lambda r: r["video_id"])  # stable tiebreak, so pages never repeat or skip a video
            key = {"relevance": lambda r: -sim.get(r["video_id"], 0), "newest": lambda r: r["at"] or ""}.get(order)
            found = sorted(found, key=key or (lambda r: r["at"] or ""), reverse=order == "newest")
            found = found[offset:offset + PAGE]
        else:
            sort = {"relevance": "min(m.rel), at DESC, h.video_id" if join else "at DESC, h.video_id",
                    "newest": "at DESC, min(h.rowid)", "oldest": "at ASC, min(h.rowid) DESC"}[order]
            found = rows(c.execute(f"{sel} ORDER BY {sort} LIMIT ? OFFSET ?", [*args, PAGE, offset]))
        more = offset + len(found) < total
        if rows_only:
            return {"days": _by_day(found, order), "total": total, "offset": offset, "more": more}
        top = rows(c.execute("""SELECT channel_id, max(channel_title) AS title, count(DISTINCT video_id) AS n
                                FROM watch_history WHERE channel_id<>'' GROUP BY channel_id ORDER BY n DESC LIMIT 12"""))
        ch_title = c.execute("SELECT max(channel_title) FROM watch_history WHERE channel_id=?",
                             (channel,)).fetchone()[0] if channel else ""
        stats = core.history_stats(c)
        cover = core.history_coverage(c, cfg["embed"]["model"])

    days = _by_day(found, order)

    # timeline: every month from the first to the last match, zeros included
    timeline, peak = [], max((m["n"] for m in months), default=0)
    peak_s = max((m["s"] or 0 for m in months), default=0)
    if months:
        counts = {m["m"]: m["n"] for m in months}
        hours = {m["m"]: round((m["s"] or 0) / 3600, 2) for m in months}
        y, mo = map(int, months[0]["m"].split("-"))
        ly, lmo = map(int, months[-1]["m"].split("-"))
        sel0 = d0.strftime("%Y-%m") if d0 else ""
        sel1 = d1.strftime("%Y-%m") if d1 else ""
        while (y, mo) <= (ly, lmo):
            k = f"{y:04d}-{mo:02d}"
            timeline.append({"m": k, "y": y, "mo": mo, "n": counts.get(k, 0), "h": hours.get(k, 0),
                             "sel": bool(d0 or d1) and (not sel0 or k >= sel0) and (not sel1 or k <= sel1)})
            y, mo = (y + 1, 1) if mo == 12 else (y, mo + 1)
    years: list[dict] = []
    for t in timeline:
        if not years or years[-1]["y"] != t["y"]:
            years.append({"y": t["y"], "months": 0, "n": 0, "h": 0})
        years[-1]["months"] += 1
        years[-1]["n"] += t["n"]
        years[-1]["h"] += t["h"]

    return {
        "days": days, "total": total, "offset": offset, "more": more, "page": page, "pages": max(1, -(-total // PAGE)),
        "order": order, "mode": mode, "fuzzy": fuzzy, "note": note, "meaning_k": MEANING_K,
        # normalized filters (dates swapped if reversed, unknown lengths dropped)
        "filters": {"q": q, "channel": channel, "start": d0.isoformat() if d0 else "", "end": d1.isoformat() if d1 else "",
                    "length": length},
        "channel_title": ch_title, "timeline": timeline, "years": years, "peak": peak, "peak_h": round(peak_s / 3600, 2),
        "top": top, "watch": watch,
        "stats": stats, "cover": cover, "has_cookies": cookies_path(cfg) is not None,
        "has_key": bool(youtube_api_key()), "cookies_file": cfg["youtube"]["cookies_file"],
        "export": portability.status(cfg),
    }


@router.post("/history/import")
async def import_history(file: UploadFile = File(...)):
    data = await file.read()
    with conn() as c:
        try:
            return core.import_watch_history(c, data)
        except ValueError as e:
            raise HTTPException(400, str(e))


def _track(c, vid: str) -> bool:
    try:
        return core.track_history_video(c, vid)
    except LookupError as e:
        raise HTTPException(404, str(e))
    except ValueError as e:
        raise HTTPException(400, str(e))


@router.post("/history/{vid}/track")
def history_track(vid: str):
    """Add a history video to yt-triage (untriaged, marked watched, source History) to triage/summarize it."""
    with conn() as c:
        added = _track(c, vid)
        c.commit()
    return {"ok": True, "added": added}


@router.post("/history/{vid}/rate")
def history_rate(vid: str, body: dict = Body(...)):
    """Rate a history video 0-10 ('' / None clears). Rating an untracked video adds it to yt-triage first;
    clearing never adds one."""
    rating = parse_rating(body.get("user_rating"))
    with conn() as c:
        added = False
        if rating is not None:
            added = _track(c, vid)
        elif db.video(c, vid) is None:
            return {"ok": True, "added": False}
        c.execute("UPDATE videos SET user_rating=? WHERE id=?", (rating, vid))
        c.commit()
    return {"ok": True, "added": added}


@router.post("/history/{vid}/progress")
def history_progress(vid: str, body: dict = Body(...)):
    """How much of a history video you watched, 1-100 % ('' / None = unknown, counted at the assumed %).
    Setting it on an untracked video adds it to yt-triage first; clearing never adds one."""
    pct = parse_pct(body.get("watched_pct"))
    with conn() as c:
        added = False
        if pct is not None:
            added = _track(c, vid)
        elif db.video(c, vid) is None:
            return {"ok": True, "added": False}
        c.execute("UPDATE videos SET watched_pct=?, watched_at=coalesce(watched_at, ?) WHERE id=?", (pct, db.now(), vid))
        c.commit()
    return {"ok": True, "added": added}


@router.post("/history/{vid}/notes")
def history_notes(vid: str, body: dict = Body(...)):
    """Your comment on a history video. Commenting on an untracked video adds it to yt-triage first;
    an empty comment never adds one."""
    notes = str(body.get("notes") or "")[:5000]
    with conn() as c:
        added = False
        if notes.strip():
            added = _track(c, vid)
        elif db.video(c, vid) is None:
            return {"ok": True, "added": False}
        c.execute("UPDATE videos SET notes=? WHERE id=?", (notes, vid))
        c.commit()
    return {"ok": True, "added": added}


@router.post("/history/enrich")
def history_enrich():
    return {"started": runner.start("history_enrich", "Look up history details", runner.history_enrich_job)}


@router.post("/history/embed")
def history_embed():
    return {"started": runner.start("history_embed", "Index history for meaning search", runner.history_embed_job)}


@router.post("/history/export")
def history_export():
    """Daily Google export, now: starts an export, or checks (and imports) the running one."""
    return {"started": runner.start("history_export", "Google history export", runner.history_export_job)}


@router.post("/history/export/disconnect")
def history_export_disconnect():
    portability.disconnect(load_config())
    return {"ok": True}


@router.post("/history/sync")
def history_sync():
    return {"started": runner.start("history", "Sync watch history", runner.history_job)}
