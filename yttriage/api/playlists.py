"""Playlists: imported playlists (Watch Later first) with triage stats; import and remove; the playlist browser
(your YouTube library's playlists, several imported at once)."""
from fastapi import APIRouter, Body, HTTPException

from .. import core, runner
from ..config import cookies_path, load_config
from .deps import conn, rows

router = APIRouter(tags=["playlists"])


@router.get("/playlists")
def list_playlists():
    with conn() as c:
        out = rows(c.execute(
            """SELECT p.*, (SELECT count(*) FROM video_sources s JOIN videos v ON v.id=s.video_id
                            WHERE s.source=p.id AND v.verdict IS NULL) AS untriaged,
                      (SELECT s.video_id FROM video_sources s WHERE s.source=p.id ORDER BY s.position LIMIT 1) AS cover,
                      (SELECT count(*) FROM video_sources s JOIN videos v ON v.id=s.video_id
                         WHERE s.source=p.id AND v.verdict='watch') AS n_watch,
                      (SELECT coalesce(sum(v.duration_s),0) FROM video_sources s JOIN videos v ON v.id=s.video_id
                         WHERE s.source=p.id) AS secs
               FROM playlists p ORDER BY p.id<>'WL', title"""))
    cfg = load_config()
    return {"rows": out, "has_cookies": cookies_path(cfg) is not None, "cookies_file": cfg["youtube"]["cookies_file"]}


@router.post("/playlists/import")
def import_playlist(body: dict = Body(...)):
    url = body["url"].strip()
    wl = url.upper() in ("WL", "WATCH_LATER") or "list=WL" in url
    key = "import:WL" if wl else f"import:{url}"
    return {"started": runner.start(key, "Import Watch Later" if wl else "Import playlist", runner.import_job,
                                    "WL" if wl else url)}


@router.get("/playlists/library")
def library():
    """The playlists in your YouTube library (own, saved, Watch Later, Liked), read with the cookies file."""
    from ..youtube import innertube
    cfg = load_config()
    try:
        client = innertube.Client(cookies_path(cfg))
        try:
            return {"rows": client.library_playlists()}
        finally:
            client.close()
    except innertube.InnertubeError as e:
        raise HTTPException(502, str(e)) from e


@router.post("/playlists/import-many")
def import_many(body: dict = Body(...)):
    """body: {"playlists": [{"id", "title"}, ...]}. One background job imports them one after another."""
    items = [{"id": str(p["id"]), "title": str(p.get("title") or p["id"])} for p in body.get("playlists") or []
             if p.get("id")]
    if not items:
        raise HTTPException(400, "No playlists selected")
    label = f"Import {len(items)} playlist{'' if len(items) == 1 else 's'}"
    return {"started": runner.start("import:many", label, runner.import_many_job, items)}


@router.post("/playlists/{pid}/delete")
def delete_playlist(pid: str):
    with conn() as c:
        ids = [r["video_id"] for r in c.execute("SELECT video_id FROM video_sources WHERE source=?", (pid,))]
        c.execute("DELETE FROM video_sources WHERE source=?", (pid,))
        c.execute("DELETE FROM playlists WHERE id=?", (pid,))
        purged = core.forget_orphans(c, ids)
        c.commit()
    return {"ok": True, "purged": purged}
