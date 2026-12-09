"""History page: rating a watched video adds it to yt-triage (source History); removed/private videos are not listed."""
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from yttriage import core, db, runner
from yttriage.api import history


@pytest.fixture
def client(tmp_path, monkeypatch):
    path = tmp_path / "t.db"
    c = db.connect(path)
    entries = [("ok1", "2026-01-02T10:00:00+00:00", "Good video", "UC1", "Chan"),
               ("ok1", "2026-01-05T10:00:00+00:00", "Good video", "UC1", "Chan"),  # re-watch
               ("gone", "2026-01-03T10:00:00+00:00", "", "", ""),                    # Takeout: no title
               ("url", "2026-01-03T11:00:00+00:00", "https://www.youtube.com/watch?v=url", "", ""),
               ("priv", "2026-01-04T10:00:00+00:00", "Was public once", "UC2", "Other"),  # API: unavailable
               ("sub1", "2026-01-04T12:00:00+00:00", "From a subscription", "UC1", "Chan")]
    c.executemany("INSERT INTO watch_history(video_id, watched_at, title, channel_id, channel_title, origin, imported_at)"
                  " VALUES(?,?,?,?,?,'takeout','2026-01-06T00:00:00+00:00')", entries)
    c.execute("INSERT INTO history_meta(video_id, available, duration_s, fetched_at) VALUES('ok1', 1, 600, 'x')")
    c.execute("INSERT INTO history_meta(video_id, available, fetched_at) VALUES('priv', 0, 'x')")
    db.upsert_video(c, "sub1", source="sub", title="From a subscription", channel_id="UC1", channel_title="Chan")
    c.commit()
    c.close()
    monkeypatch.setattr(runner, "conn", lambda: db.connect(path))
    app = FastAPI()
    app.include_router(history.router, prefix="/api")
    yield TestClient(app), lambda: db.connect(path)


def test_rating_an_untracked_video_adds_it_with_source_history(client):
    tc, open_db = client
    r = tc.post("/api/history/ok1/rate", json={"user_rating": 8})
    assert r.status_code == 200 and r.json()["added"] is True
    c = open_db()
    v = db.video(c, "ok1")
    assert v["user_rating"] == 8 and v["verdict"] is None and v["duration_s"] == 600
    assert v["watched_at"] == "2026-01-05T10:00:00+00:00"  # latest watch
    assert db.sources_of(c, "ok1") == [db.HISTORY]
    # rating again only changes the rating
    assert tc.post("/api/history/ok1/rate", json={"user_rating": 3}).json()["added"] is False
    assert db.video(open_db(), "ok1")["user_rating"] == 3


def test_rating_a_tracked_video_keeps_its_sources(client):
    tc, open_db = client
    assert tc.post("/api/history/sub1/rate", json={"user_rating": 6}).json()["added"] is False
    c = open_db()
    assert db.video(c, "sub1")["user_rating"] == 6
    assert db.sources_of(c, "sub1") == ["sub"]


def test_clearing_a_rating_never_adds_a_video(client):
    tc, open_db = client
    assert tc.post("/api/history/ok1/rate", json={"user_rating": ""}).json()["added"] is False
    assert db.video(open_db(), "ok1") is None


@pytest.mark.parametrize("vid", ["gone", "url", "priv"])
def test_unavailable_videos_cannot_be_rated_or_added(client, vid):
    tc, open_db = client
    assert tc.post(f"/api/history/{vid}/rate", json={"user_rating": 5}).status_code == 400
    assert tc.post(f"/api/history/{vid}/track").status_code == 400
    assert db.video(open_db(), vid) is None


def test_not_in_history_is_404(client):
    tc, _ = client
    assert tc.post("/api/history/nope/rate", json={"user_rating": 5}).status_code == 404


def test_listing_hides_unavailable_but_stats_count_them(client):
    tc, _ = client
    d = tc.get("/api/history").json()
    listed = [r["video_id"] for day in d["days"] for r in day["rows"]]
    assert sorted(listed) == ["ok1", "sub1"] and d["total"] == 2
    assert sum(m["n"] for m in d["timeline"]) == 3  # ok1 twice + sub1
    assert d["stats"]["videos"] == 5 and d["cover"]["unavailable"] == 1
    ok1 = next(r for day in d["days"] for r in day["rows"] if r["video_id"] == "ok1")
    assert ok1["times"] == 2 and ok1["user_rating"] is None


def test_track_history_video_core(client):
    _, open_db = client
    c = open_db()
    assert core.track_history_video(c, "ok1") is True
    assert core.track_history_video(c, "ok1") is False


def test_commenting_an_untracked_video_adds_it_and_lists_the_comment(client):
    tc, open_db = client
    assert tc.post("/api/history/ok1/notes", json={"notes": "great intro"}).json()["added"] is True
    assert db.video(open_db(), "ok1")["notes"] == "great intro"
    # clearing keeps the video, empties the comment
    assert tc.post("/api/history/ok1/notes", json={"notes": ""}).json()["added"] is False
    assert db.video(open_db(), "ok1")["notes"] == ""


def test_empty_comment_never_adds_a_video(client):
    tc, open_db = client
    assert tc.post("/api/history/ok1/notes", json={"notes": "  "}).json()["added"] is False
    assert db.video(open_db(), "ok1") is None


def test_notes_endpoint_returns_one_videos_comment(client):
    from yttriage.api import videos
    _, open_db = client
    app = FastAPI()
    app.include_router(videos.router, prefix="/api")
    tc = TestClient(app)
    assert tc.get("/api/video/ok1/notes").json() == {"notes": "", "tracked": False}  # history-only video
    c = open_db()
    c.execute("UPDATE videos SET notes='keep this' WHERE id='sub1'")
    c.commit()
    assert tc.get("/api/video/sub1/notes").json() == {"notes": "keep this", "tracked": True}
