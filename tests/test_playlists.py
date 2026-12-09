"""Removing a playlist forgets only videos left in no source that you never acted on."""
from fastapi import FastAPI
from fastapi.testclient import TestClient

from yttriage import db, runner
from yttriage.api import playlists


def test_remove_playlist_forgets_untouched_orphans(tmp_path, monkeypatch):
    path = tmp_path / "t.db"
    c = db.connect(path)
    for vid in ("only", "rated", "shared", "summarised"):
        db.upsert_video(c, vid, source="PLx", title=vid)
    db.upsert_video(c, "shared", source="WL")
    c.execute("UPDATE videos SET user_rating=7 WHERE id='rated'")
    c.execute("INSERT INTO summaries(video_id, markdown, model, created_at) VALUES('summarised', 's', 'm', 'now')")
    c.execute("INSERT INTO playlists(id, title, url, item_count, imported_at) VALUES('PLx', 'X', '', 4, 'now')")
    c.commit()
    c.close()
    monkeypatch.setattr(runner, "conn", lambda: db.connect(path))
    app = FastAPI()
    app.include_router(playlists.router, prefix="/api")

    assert TestClient(app).post("/api/playlists/PLx/delete").json() == {"ok": True, "purged": 1}
    c = db.connect(path)
    assert {r["id"] for r in c.execute("SELECT id FROM videos")} == {"rated", "shared", "summarised"}
    assert db.sources_of(c, "shared") == ["WL"]
