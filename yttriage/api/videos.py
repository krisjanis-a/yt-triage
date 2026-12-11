"""Videos: the inbox list, one video's page data, and per-video actions."""
from fastapi import APIRouter, Body, HTTPException
from fastapi.responses import PlainTextResponse

from .. import core, db, runner
from ..config import load_config
from ..youtube import links as linkmod
from .deps import AVATAR_SQL, conn, json_list, parse_bool3, parse_pct, parse_rating, render_md, row, rows

router = APIRouter(tags=["videos"])

PER_PAGE = 60
# every order ends with v.id: a stable total order, so consecutive offsets never repeat or skip a video
ORDERS = {"score": "v.score IS NULL, v.score DESC, v.published_at DESC, v.id",
          "newest": "v.published_at DESC, v.id", "oldest": "v.published_at ASC, v.id",
          "shortest": "v.duration_s IS NULL, v.duration_s ASC, v.id", "position": "s.position ASC, v.id"}
LIST_COLS = ("v.id, v.title, v.channel_id, v.channel_title, v.published_at, v.duration_s, v.verdict, v.score, v.reason, "
             f"v.topics, v.status, v.user_rating, v.watched_at, v.watched_pct, {db.LISTEN_SQL} AS listen, "
             f"{db.LISTEN_BY_SQL} AS listen_by")
# Feed "show" filter
SHOWS = {"unwatched": db.OPEN_SQL, "watched": "v.watched_at IS NOT NULL", "hidden": "v.status='hidden'", "all": ""}


@router.get("/videos")
def list_videos(verdict: str = "watch", source: str = "", show: str = "unwatched", q: str = "", order: str = "score",
                max_min: int = 0, channel: str = "", listen: str = "", page: int = 1, offset: int | None = None):
    """Paged by offset (infinite scroll: the client sends how many still-matching rows it already has);
    page is the older page-number form of the same thing."""
    page = max(1, page)
    offset = max(0, offset) if offset is not None else (page - 1) * PER_PAGE
    where, args, join = [], [], ""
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
    if cond := SHOWS.get(show, db.OPEN_SQL):
        where.append(cond)
    if channel:
        where.append("v.channel_id=?")
        args.append(channel)
    if listen == "yes":  # fine as audio only (your toggle, the channel default or the AI guess)
        where.append(f"{db.LISTEN_SQL}=1")
    if max_min:
        where.append("v.duration_s <= ?")
        args.append(max_min * 60)
    for w in q.split():
        where.append("(v.title LIKE ? OR v.channel_title LIKE ? OR v.topics LIKE ? OR v.description LIKE ?)")
        args += [f"%{w}%"] * 4
    sql = f"FROM videos v {join}" + (" WHERE " + " AND ".join(where) if where else "")
    with conn() as c:
        total, secs = c.execute(f"SELECT count(*), coalesce(sum(v.duration_s), 0) {sql}", args).fetchone()
        out = rows(c.execute(
            f"""SELECT {LIST_COLS}, (SELECT 1 FROM summaries m WHERE m.video_id=v.id) IS NOT NULL AS has_summary,
                       {AVATAR_SQL} AS channel_thumb,
                       (SELECT group_concat(vs.source, char(31)) FROM video_sources vs WHERE vs.video_id=v.id) AS sources
                {sql} ORDER BY {ORDERS.get(order, ORDERS['score'])}
                LIMIT ? OFFSET ?""", [*args, PER_PAGE, offset]))
    for r in out:
        r["topics"] = json_list(r["topics"])
        r["sources"] = [s for s in (r["sources"] or "").split("\x1f") if s]
        r["has_summary"] = bool(r["has_summary"])
    return {"rows": out, "total": total, "hours": secs / 3600, "offset": offset, "more": offset + len(out) < total,
            "page": page, "pages": max(1, (total + PER_PAGE - 1) // PER_PAGE)}


@router.get("/sources")
def sources():
    """Playlists a video can come from (filter dropdowns, source labels)."""
    with conn() as c:
        return rows(c.execute("SELECT id, title, item_count FROM playlists ORDER BY title"))


@router.get("/video/{vid}")
def get_video(vid: str):
    with conn() as c:
        v = row(db.video(c, vid))
        if v is None:
            raise HTTPException(404, "No such video")
        ex = linkmod.extract(v["description"] or "")
        avatar = c.execute(f"SELECT {AVATAR_SQL} FROM videos v WHERE v.id=?", (vid,)).fetchone()[0]
        summary = row(db.summary_of(c, vid))
        t = row(c.execute("SELECT language, is_generated, error, snippets IS NOT NULL AS ok FROM transcripts "
                          "WHERE video_id=?", (vid,)).fetchone())
        listen, listen_by = c.execute(f"SELECT {db.LISTEN_SQL}, {db.LISTEN_BY_SQL} FROM videos v WHERE v.id=?",
                                      (vid,)).fetchone()
        data = {
            "video": {**v, "topics": json_list(v.get("topics")), "tags": json_list(v.get("tags")),
                      "listen": listen, "listen_by": listen_by},
            "channel_thumb": avatar,
            "channel_rating": db.channel_rating(c, v["channel_id"]) if v["channel_id"] else None,
            "channel_note": db.channel_note(c, v["channel_id"]) if v["channel_id"] else "",
            "channel_listen": db.channel_listen(c, v["channel_id"]) if v["channel_id"] else None,
            "links": ex["links"], "chapters": ex["chapters"],
            "comments": [{"author": r["author"], "likes": r["likes"], "text": r["text"]} for r in db.comments_of(c, vid, 20)],
            "summary": {"html": render_md(summary["markdown"]), "model": summary["model"],
                        "created_at": summary["created_at"]} if summary else None,
            "sources": db.sources_of(c, vid),
            "transcript": t,
        }
    return data


@router.post("/video/{vid}")
def update_video(vid: str, body: dict = Body(...)):
    with conn() as c:
        if db.video(c, vid) is None:
            raise HTTPException(404, "No such video")
        if "status" in body:
            if body["status"] not in db.STATUSES:
                raise HTTPException(400, "bad status")
            c.execute("UPDATE videos SET status=? WHERE id=?", (body["status"], vid))
        if "user_rating" in body:  # 0-10 or '' / None = unrated; no triage effect yet
            c.execute("UPDATE videos SET user_rating=? WHERE id=?", (parse_rating(body["user_rating"]), vid))
        if "verdict" in body:  # manual override
            db.set_triage(c, vid, body["verdict"], body.get("score"), body.get("reason", "set by you"), None, "user")
        if "listenable" in body:  # your override: true / false, or '' / None = back to the channel default / AI guess
            v = parse_bool3(body["listenable"])
            c.execute("UPDATE videos SET user_listenable=? WHERE id=?", (None if v is None else int(v), vid))
        if "notes" in body:
            c.execute("UPDATE videos SET notes=? WHERE id=?", (str(body["notes"])[:5000], vid))
        # watched videos leave the Feed's default view; watched_pct (1-100, '' = unknown) also marks it watched
        if "watched" in body and not body["watched"]:
            c.execute("UPDATE videos SET watched_at=NULL, watched_pct=NULL WHERE id=?", (vid,))
        elif "watched" in body or "watched_pct" in body:
            pct = parse_pct(body.get("watched_pct"))
            stamp = "?" if "watched" in body else "coalesce(watched_at, ?)"
            c.execute(f"UPDATE videos SET watched_at={stamp}, watched_pct=? WHERE id=?", (db.now(), pct, vid))
        c.commit()
    return {"ok": True}


@router.get("/video/{vid}/notes")
def video_notes(vid: str):
    """Your comment on one video, for the list pages' comment popup ('' for a video not in yt-triage)."""
    with conn() as c:
        r = c.execute("SELECT notes FROM videos WHERE id=?", (vid,)).fetchone()
    return {"notes": (r[0] or "") if r else "", "tracked": r is not None}


@router.post("/video/{vid}/summarize")
def summarize_video(vid: str):
    return {"started": runner.start(f"summarize:{vid}", "Summary", runner.summarize_job, vid)}


@router.get("/video/{vid}/transcript", response_class=PlainTextResponse)
def transcript_text(vid: str):
    from ..youtube.transcript import as_text
    with conn() as c:
        t = core.get_transcript(c, load_config(), vid)
    return t.get("error") or as_text(t["snippets"])
