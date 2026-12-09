"""Channels: followed list with ratings, adding/importing, and the Google subscription sync."""
from fastapi import APIRouter, Body, File, HTTPException, UploadFile

from .. import core, db, runner
from ..config import load_config
from ..youtube import oauth
from .deps import AVATAR_SQL, conn, parse_rating, row, rows

router = APIRouter(tags=["channels"])


@router.get("/channels")
def list_channels():
    with conn() as c:
        out = rows(c.execute(
            """SELECT ch.id, ch.title, ch.thumb, ch.origin, ch.last_polled, ch.last_error, cr.rating,
                      (SELECT n.note FROM channel_notes n WHERE n.channel_id=ch.id) AS note,
                      (SELECT count(*) FROM videos v WHERE v.channel_id=ch.id) AS n,
                      (SELECT count(*) FROM videos v WHERE v.channel_id=ch.id AND v.verdict='watch') AS n_watch,
                      (SELECT count(*) FROM videos v WHERE v.channel_id=ch.id AND v.verdict='summary') AS n_summary,
                      (SELECT count(*) FROM videos v WHERE v.channel_id=ch.id AND v.verdict='skip') AS n_skip,
                      (SELECT count(*) FROM videos v JOIN video_sources s ON s.video_id=v.id
                         WHERE v.channel_id=ch.id AND s.source='WL') AS n_wl
               FROM channels ch LEFT JOIN channel_ratings cr ON cr.channel_id=ch.id
               ORDER BY coalesce(cr.rating, -1)=0, ch.title COLLATE NOCASE"""))
        last_sync = row(c.execute("SELECT started, ok, error FROM runs WHERE kind='subsync' ORDER BY id DESC LIMIT 1")
                        .fetchone())
    cfg = load_config()
    return {"rows": out, "google": oauth.status(cfg), "last_sync": last_sync,
            "max_age_days": cfg["general"]["max_age_days"],
            "sync_hours": cfg["youtube"]["subscription_sync_hours"]}


@router.post("/channels")
def add_channel(body: dict = Body(...)):
    rating = parse_rating(body.get("rating"))
    with conn() as c:
        try:
            cid, title = core.add_channel(c, load_config(), body["url"], rating)
        except Exception as e:  # noqa: BLE001
            raise HTTPException(400, f"Could not add channel: {e}")
    return {"id": cid, "title": title}


@router.post("/channels/import")
async def import_channels(file: UploadFile = File(...)):
    data = await file.read()
    with conn() as c:
        return {"added": core.import_subscriptions(c, data)}


@router.get("/channels/{cid}")
def get_channel(cid: str):
    """One channel's page data; works for channels you don't follow too (known from their videos)."""
    with conn() as c:
        ch = row(c.execute("SELECT id, title, thumb, origin, last_polled, last_error FROM channels WHERE id=?",
                           (cid,)).fetchone())
        v = row(c.execute(f"""SELECT v.channel_title AS title, {AVATAR_SQL} AS thumb FROM videos v
                              WHERE v.channel_id=? AND v.channel_title<>'' LIMIT 1""", (cid,)).fetchone())
        if ch is None and v is None:
            raise HTTPException(404, "No such channel")
        stats = row(c.execute("""SELECT count(*) AS n, count(watched_at) AS n_watched,
                       sum(verdict='watch') AS n_watch, sum(verdict='summary') AS n_summary, sum(verdict='skip') AS n_skip,
                       count(user_rating) AS n_rated, avg(user_rating) AS avg_rating,
                       (SELECT count(*) FROM video_sources s JOIN videos x ON x.id=s.video_id
                          WHERE x.channel_id=? AND s.source='WL') AS n_wl
                     FROM videos WHERE channel_id=?""", (cid, cid)).fetchone())
        out = {"id": cid, "followed": ch is not None,
               "title": (ch and ch["title"]) or (v and v["title"]) or cid,
               "thumb": (ch and ch["thumb"]) or (v and v["thumb"]) or "",
               "origin": ch and ch["origin"], "last_polled": ch and ch["last_polled"],
               "last_error": ch and ch["last_error"],
               "rating": db.channel_rating(c, cid), "note": db.channel_note(c, cid),
               **{k: stats[k] or 0 for k in stats if k != "avg_rating"}, "avg_rating": stats["avg_rating"]}
    return out


@router.post("/channels/{cid}")
def update_channel(cid: str, body: dict = Body(...)):
    """Works for any channel id, followed or not (a rating can be set from a Watch Later video's page)."""
    with conn() as c:
        if body.get("delete"):
            c.execute("DELETE FROM channels WHERE id=?", (cid,))
        elif "rating" in body:
            db.set_channel_rating(c, cid, parse_rating(body["rating"]))
            if body.get("apply"):  # re-apply to this channel's open videos (not ones you set a verdict on)
                c.execute(f"""UPDATE videos SET verdict=NULL WHERE channel_id=? AND {db.OPEN_SQL.replace('v.', '')}
                               AND coalesce(triaged_by, '') <> 'user'""", (cid,))
        if "note" in body:
            db.set_channel_note(c, cid, str(body["note"]))
        c.commit()
    return {"ok": True}


@router.post("/google/disconnect")
def google_disconnect():
    oauth.disconnect(load_config())
    return {"ok": True}


@router.post("/subscriptions/sync")
def subscriptions_sync():
    if not oauth.status(load_config())["connected"]:
        raise HTTPException(409, "Connect your YouTube account first")
    return {"started": runner.start("subsync", "Sync subscriptions", runner.subsync_job)}
