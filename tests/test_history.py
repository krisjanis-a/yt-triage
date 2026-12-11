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


# ── how much you watched + estimated watch time ──

@pytest.fixture
def assume_full(monkeypatch):
    """Watch time tests assume 100 %, whatever the local config.toml says."""
    real = history.load_config

    def cfg():
        c = real()
        c["general"]["assume_watched_pct"] = 100
        c["general"]["max_watch_hours"] = 4
        return c
    monkeypatch.setattr(history, "load_config", cfg)
    return cfg


def test_progress_on_an_untracked_video_adds_it_and_keeps_the_watch_time(client):
    tc, open_db = client
    r = tc.post("/api/history/ok1/progress", json={"watched_pct": 40})
    assert r.status_code == 200 and r.json()["added"] is True
    v = db.video(open_db(), "ok1")
    assert v["watched_pct"] == 40 and v["watched_at"] == "2026-01-05T10:00:00+00:00"
    assert tc.post("/api/history/ok1/progress", json={"watched_pct": ""}).json()["added"] is False
    assert db.video(open_db(), "ok1")["watched_pct"] is None


@pytest.mark.parametrize("bad", [0, 101, "x"])
def test_progress_must_be_1_to_100(client, bad):
    tc, open_db = client
    assert tc.post("/api/history/ok1/progress", json={"watched_pct": bad}).status_code == 400
    assert db.video(open_db(), "ok1") is None


def test_clearing_progress_never_adds_a_video(client):
    tc, open_db = client
    assert tc.post("/api/history/ok1/progress", json={"watched_pct": None}).json()["added"] is False
    assert db.video(open_db(), "ok1") is None


def test_watch_time_uses_length_times_percent_and_assumes_the_rest(client, assume_full):
    tc, _ = client
    w = tc.get("/api/history").json()["watch"]
    # ok1: 600 s, watched twice, unknown % -> 100 %; sub1 has no length -> not counted
    assert w == {"s": 1200, "entries": 3, "known": 0, "no_length": 1, "assumed_pct": 100, "max_s": 14400,
                 "assume": {"mode": "config", "pct": 100, "config_pct": 100, "n": 0}}
    tc.post("/api/history/ok1/progress", json={"watched_pct": 25})
    d = tc.get("/api/history").json()
    assert d["watch"]["s"] == 300 and d["watch"]["known"] == 2
    assert sum(t["h"] for t in d["timeline"]) == round(300 / 3600, 2)
    ok1 = next(r for day in d["days"] for r in day["rows"] if r["video_id"] == "ok1")
    assert ok1["watched_pct"] == 25


def test_one_watch_counts_at_most_max_watch_hours(client, assume_full):
    tc, open_db = client
    c = open_db()
    c.execute("UPDATE history_meta SET duration_s=78743428 WHERE video_id='ok1'")  # a 24/7 stream: years long
    c.commit()
    assert tc.get("/api/history").json()["watch"]["s"] == 2 * 4 * 3600


def test_watched_pct_on_the_video_endpoint(tmp_path, monkeypatch):
    from yttriage.api import videos
    path = tmp_path / "v.db"
    c = db.connect(path)
    db.upsert_video(c, "v1", source="sub", title="T", duration_s=1000)
    c.commit()
    c.close()
    monkeypatch.setattr(runner, "conn", lambda: db.connect(path))
    app = FastAPI()
    app.include_router(videos.router, prefix="/api")
    tc = TestClient(app)
    get = lambda: db.video(db.connect(path), "v1")  # noqa: E731
    assert tc.post("/api/video/v1", json={"watched_pct": 50}).status_code == 200  # a percent marks it watched
    v = get()
    assert v["watched_pct"] == 50 and v["watched_at"]
    stamp = v["watched_at"]
    tc.post("/api/video/v1", json={"watched_pct": 75})  # changing it keeps when you watched it
    assert get()["watched_pct"] == 75 and get()["watched_at"] == stamp
    assert tc.post("/api/video/v1", json={"watched_pct": 0}).status_code == 400
    tc.post("/api/video/v1", json={"watched": True})  # plain Watched: amount unknown
    assert get()["watched_pct"] is None and get()["watched_at"]
    tc.post("/api/video/v1", json={"watched_pct": 20})
    tc.post("/api/video/v1", json={"watched": False})  # not watched clears both
    assert get()["watched_pct"] is None and get()["watched_at"] is None


def test_settings_overview_counts_watch_time(tmp_path):
    from datetime import datetime, timezone
    from yttriage.api import settings
    from yttriage.config import load_config
    c = db.connect(tmp_path / "s.db")
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    c.execute("INSERT INTO watch_history(video_id, watched_at, title, origin, imported_at) VALUES('h1', ?, 'H', 'takeout', ?)",
              (now, now))
    c.execute("INSERT INTO history_meta(video_id, available, duration_s, fetched_at) VALUES('h1', 1, 3600, 'x')")
    db.upsert_video(c, "a1", source="sub", title="A", duration_s=1800)  # marked watched here, not in the history
    c.execute("UPDATE videos SET watched_at=?, watched_pct=50 WHERE id='a1'", (now,))
    c.commit()
    cfg = load_config()
    cfg["general"]["assume_watched_pct"] = 100
    cfg["general"]["max_watch_hours"] = 4
    o = settings._overview(c, cfg)
    assert o["history_7d"] == 2
    assert o["watch"]["h7"] == pytest.approx(1.25) and o["watch"]["known_30d"] == 1  # 1 h + 50 % of 30 min
    assert o["daily"][-1]["hours"] == pytest.approx(1.25)


# ── YouTube's progress bar from the history sync ──

def test_lockup_progress_reads_the_bar():
    from yttriage.youtube import ytdlp
    vm = {"contentId": "x", "contentImage": {"thumbnailViewModel": {"overlays": [
        {"thumbnailBottomOverlayViewModel": {"progressBar": {
            "thumbnailOverlayProgressBarViewModel": {"startPercent": 64}}}}]}}}
    assert ytdlp.lockup_progress(vm) == 64
    assert ytdlp.lockup_progress({"contentId": "x", "contentImage": {}}) is None  # no bar: unknown, not 0
    assert ytdlp.lockup_progress({"contentId": "x"}) is None


def test_progress_hook_is_installed():
    """Guards against a yt-dlp update renaming the parser: then no progress is read (the sync still works)."""
    from yt_dlp.extractor.youtube import _tab
    assert _tab.YoutubeTabBaseInfoExtractor._extract_lockup_view_model.__name__ == "_lockup_with_progress"


def test_sync_stores_progress_and_watch_time_prefers_your_percent(tmp_path, monkeypatch):
    from yttriage import core
    from yttriage.api import settings
    from yttriage.config import load_config
    from yttriage.youtube import ytdlp
    cookies = tmp_path / "cookies.txt"
    cookies.write_text("x\tLOGIN_INFO\ty\n")
    monkeypatch.setattr(core, "cookies_path", lambda cfg: cookies)
    monkeypatch.setattr(core, "youtube_api_key", lambda: "")
    entries = [{"id": i, "title": i.upper(), "channel_id": "", "channel_title": ""} for i in ("p1", "p2", "p3")]
    monkeypatch.setattr(ytdlp, "playlist_with_progress",
                        lambda *a, **k: {"entries": entries, "progress": {"p1": 40, "p2": 100}})
    c = db.connect(tmp_path / "p.db")
    out = core.sync_watch_history(c, {"youtube": {"cookies_file": str(cookies)}})
    assert out["progress"] == 2
    assert dict(c.execute("SELECT video_id, pct FROM history_progress").fetchall()) == {"p1": 40, "p2": 100}
    for vid in ("p1", "p2", "p3"):
        c.execute("INSERT INTO history_meta(video_id, available, duration_s, fetched_at) VALUES(?, 1, 3600, 'x')", (vid,))
    db.upsert_video(c, "p2", source="history", title="P2", duration_s=3600)
    c.execute("UPDATE videos SET watched_pct=10 WHERE id='p2'")  # your own percent beats YouTube's 100
    c.commit()
    cfg = load_config()
    cfg["general"]["assume_watched_pct"] = 50
    cfg["general"]["max_watch_hours"] = 4
    w = settings._overview(c, cfg)["watch"]
    assert w["h7"] == pytest.approx(0.4 + 0.1 + 0.5)  # p1 YouTube 40 %, p2 yours 10 %, p3 assumed 50 %
    assert w["known_30d"] == 2
    monkeypatch.setattr(ytdlp, "playlist_with_progress",  # a later sync updates the bar
                        lambda *a, **k: {"entries": entries, "progress": {"p1": 90}})
    core.sync_watch_history(c, {"youtube": {"cookies_file": str(cookies)}})
    assert c.execute("SELECT pct FROM history_progress WHERE video_id='p1'").fetchone()[0] == 90


def test_assume_modes(tmp_path):
    from yttriage import core
    c = db.connect(tmp_path / "a.db")
    cfg = {"general": {"assume_watched_pct": 70}}
    assert core.assume_info(c, cfg) == {"mode": "config", "pct": 70, "config_pct": 70, "n": 0}  # unset = config
    assert core.assume_info(c, {"general": {}})["pct"] == 100  # config.toml without a value
    for mode, want in (("full", 100), ("average", 100), ("median", 100)):  # no known percents yet -> 100
        db.set_setting(c, "assume_mode", mode)
        assert core.assume_info(c, cfg)["pct"] == want
    db.upsert_video(c, "m1", source="sub", title="M")
    c.execute("UPDATE videos SET watched_pct=10 WHERE id='m1'")
    c.executemany("INSERT INTO history_progress(video_id, pct, seen_at) VALUES(?, ?, 'x')",
                  [("m1", 90), ("y1", 30), ("y2", 100)])  # m1: your 10 % beats YouTube's 90
    db.set_setting(c, "assume_mode", "average")
    assert core.assume_info(c, cfg) == {"mode": "average", "pct": 47, "config_pct": 70, "n": 3}  # (10+30+100)/3
    db.set_setting(c, "assume_mode", "median")
    assert core.assume_info(c, cfg)["pct"] == 30
    db.set_setting(c, "assume_mode", "config")
    assert core.assume_info(c, cfg)["pct"] == 70


def test_watch_assume_endpoint(tmp_path, monkeypatch):
    from yttriage.api import settings
    path = tmp_path / "e.db"
    db.connect(path).close()
    monkeypatch.setattr(runner, "conn", lambda: db.connect(path))
    monkeypatch.setattr(settings, "conn", lambda: db.connect(path))
    app = FastAPI()
    app.include_router(settings.router, prefix="/api")
    tc = TestClient(app)
    assert tc.post("/api/settings/watch-assume", json={"mode": "full"}).json()["pct"] == 100
    assert tc.post("/api/settings/watch-assume", json={"mode": "bogus"}).status_code == 400


def test_importing_a_playlist_marks_videos_from_history_watched(tmp_path, monkeypatch):
    from yttriage.config import load_config
    from yttriage.youtube import ytdlp
    c = db.connect(tmp_path / "p.db")
    c.execute("INSERT INTO watch_history(video_id, watched_at, title, origin, imported_at)"
              " VALUES('seen1', '2024-05-01T10:00:00+00:00', 'S', 'takeout', 'x')")
    c.commit()
    monkeypatch.setattr(ytdlp, "playlist", lambda url, cookies: {"id": "PL1", "title": "Concerts", "entries": [
        {"id": "seen1", "title": "S"}, {"id": "fresh1", "title": "F"}]})
    out = core.import_playlist(c, load_config(), "https://www.youtube.com/playlist?list=PL1")
    assert out["watched"] == 1
    rows = dict(c.execute("SELECT id, watched_at FROM videos").fetchall())
    assert rows == {"seen1": "2024-05-01T10:00:00+00:00", "fresh1": None}
