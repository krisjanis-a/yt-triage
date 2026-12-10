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


# ── playlist browser ──

def _card(pid, title, label, count_text=None):
    overlays = [{"thumbnailOverlayBadgeViewModel": {"thumbnailBadges": [
        {"thumbnailBadgeViewModel": {"text": count_text}}]}}] if count_text else []
    return {"lockupViewModel": {"contentId": pid, "contentImage": {"collectionThumbnailViewModel": {"primaryThumbnail": {
        "thumbnailViewModel": {"image": {"sources": [{"url": f"https://i.ytimg.com/{pid}.jpg"}]}, "overlays": overlays}}}},
        "metadata": {"lockupMetadataViewModel": {"title": {"content": title}, "metadata": {"contentMetadataViewModel": {
            "metadataRows": [{"metadataParts": [{"text": {"content": label}}, {"text": {"content": "Playlist"}}]}]}}}}}}


def test_parse_library_lists_own_saved_and_special():
    from yttriage.youtube import innertube
    data = {"items": [_card("WL", "Watch later", "Private", "2,662 videos"), _card("LL", "Liked videos", "Private"),
                      _card("PLa", "drums", "Private", "91 videos"), _card("PLb", "CS50", "CS50", "1 video"),
                      _card("YS", "Saved Shorts", "Private"), _card("PLa", "drums", "Private")]}
    rows = {p["id"]: p for p in innertube.parse_library(data)}
    assert list(rows) == ["WL", "LL", "PLa", "PLb"]
    assert rows["WL"]["kind"] == "watch_later" and rows["WL"]["count"] == 2662
    assert rows["LL"]["kind"] == "liked" and rows["LL"]["count"] is None
    assert rows["PLa"] == {"id": "PLa", "title": "drums", "thumb": "https://i.ytimg.com/PLa.jpg", "count": 91,
                           "kind": "own", "privacy": "Private", "owner": ""}
    assert rows["PLb"]["kind"] == "saved" and rows["PLb"]["owner"] == "CS50" and rows["PLb"]["count"] == 1


def test_import_many_job_keeps_going_after_a_failure(tmp_path, monkeypatch):
    from yttriage import core
    seen = []

    def fake_import(c, cfg, url):
        seen.append(url)
        if "PLbad" in url:
            raise RuntimeError("gone")
        return {"playlist": url, "title": url[-3:], "items": 4, "new": 2, "removed": 0}

    monkeypatch.setattr(core, "import_playlist", fake_import)
    monkeypatch.setattr(core, "fill_channel_thumbs", lambda c: None)
    monkeypatch.setattr(runner, "_embed", lambda c, cfg, progress: None)
    items = [{"id": "WL", "title": "Watch later"}, {"id": "PLbad", "title": "Bad"}, {"id": "LL", "title": "Liked"}]
    out = runner.import_many_job(None, {}, lambda m: None, items)
    assert seen == ["WL", "https://www.youtube.com/playlist?list=PLbad", "https://www.youtube.com/playlist?list=LL"]
    assert out == {"imported": ["WL", "=LL"], "videos": 8, "new": 4, "errors": ["Bad: gone"]}
    summary, warning = runner._summary(out)
    assert "2 playlists imported" in summary and "Bad: gone" in warning


def test_import_many_needs_a_selection(monkeypatch):
    started = []
    monkeypatch.setattr(runner, "start", lambda key, label, fn, items: started.append((key, label, items)) or True)
    app = FastAPI()
    app.include_router(playlists.router, prefix="/api")
    client = TestClient(app)
    assert client.post("/api/playlists/import-many", json={"playlists": []}).status_code == 400
    r = client.post("/api/playlists/import-many", json={"playlists": [{"id": "PLa", "title": "drums"}, {"id": "LL"}]})
    assert r.json() == {"started": True}
    assert started == [("import:many", "Import 2 playlists", [{"id": "PLa", "title": "drums"}, {"id": "LL", "title": "LL"}])]
