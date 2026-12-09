"""Playlists: imported playlists (Watch Later first) with triage stats; import and remove."""
from fastapi import APIRouter, Body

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


@router.post("/playlists/{pid}/delete")
def delete_playlist(pid: str):
    with conn() as c:
        ids = [r["video_id"] for r in c.execute("SELECT video_id FROM video_sources WHERE source=?", (pid,))]
        c.execute("DELETE FROM video_sources WHERE source=?", (pid,))
        c.execute("DELETE FROM playlists WHERE id=?", (pid,))
        purged = core.forget_orphans(c, ids)
        c.commit()
    return {"ok": True, "purged": purged}
