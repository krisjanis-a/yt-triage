"""Channels: followed list with ratings, adding/importing, and the Google subscription sync."""
from fastapi import APIRouter, Body, File, HTTPException, UploadFile

from .. import core, db, runner
from ..config import load_config
from ..youtube import oauth
from .deps import conn, row, rows

router = APIRouter(tags=["channels"])


@router.get("/channels")
def list_channels():
    with conn() as c:
        out = rows(c.execute(
            """SELECT ch.id, ch.title, ch.thumb, ch.origin, ch.last_polled, ch.last_error, cr.rating,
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


@router.post("/channels")
def add_channel(body: dict = Body(...)):
    rating = _rating(body.get("rating"))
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


@router.post("/channels/{cid}")
def update_channel(cid: str, body: dict = Body(...)):
    """Works for any channel id, followed or not (a rating can be set from a Watch Later video's page)."""
    with conn() as c:
        if body.get("delete"):
            c.execute("DELETE FROM channels WHERE id=?", (cid,))
        elif "rating" in body:
            db.set_channel_rating(c, cid, _rating(body["rating"]))
            if body.get("apply"):  # re-apply to this channel's untouched videos
                c.execute("UPDATE videos SET verdict=NULL WHERE channel_id=? AND status='new' AND user_verdict IS NULL",
                          (cid,))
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
