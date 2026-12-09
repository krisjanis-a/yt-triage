"""Infinite-scroll paging: offsets walk every video exactly once, also when rows leave the list in between."""
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from yttriage import db, runner
from yttriage.api import history, videos

N = 150  # > 2 pages of videos (60) and > 1 page of history (100)


@pytest.fixture
def tc(tmp_path, monkeypatch):
    path = tmp_path / "t.db"
    c = db.connect(path)
    for i in range(N):
        # same published date and duration for all: only the id tiebreak keeps the order stable
        db.upsert_video(c, f"v{i:03d}", source="sub", title=f"Video {i}", channel_id="UC1", channel_title="Chan",
                        published_at="2026-01-01T00:00:00+00:00", duration_s=300)
    c.execute("UPDATE videos SET verdict='watch'")
    c.executemany("INSERT INTO watch_history(video_id, watched_at, title, channel_id, channel_title, origin, imported_at)"
                  " VALUES(?, '2026-01-02T10:00:00+00:00', ?, 'UC1', 'Chan', 'takeout', '2026-01-06T00:00:00+00:00')",
                  [(f"h{i:03d}", f"Watched {i}") for i in range(N)])
    c.commit()
    c.close()
    monkeypatch.setattr(runner, "conn", lambda: db.connect(path))
    app = FastAPI()
    app.include_router(videos.router, prefix="/api")
    app.include_router(history.router, prefix="/api")
    return TestClient(app)


@pytest.mark.parametrize("order", ["score", "newest", "oldest", "shortest"])
def test_video_offsets_cover_every_video_once(tc, order):
    seen, offset, more = [], 0, True
    while more:
        d = tc.get("/api/videos", params={"order": order, "offset": offset}).json()
        seen += [r["id"] for r in d["rows"]]
        offset, more = offset + len(d["rows"]), d["more"]
    assert len(seen) == N == len(set(seen))


def test_offset_minus_left_rows_skips_nothing(tc):
    """The client sends loaded rows that still match; videos hidden after loading don't make it skip any."""
    first = tc.get("/api/videos", params={"order": "newest"}).json()["rows"]
    hidden = [r["id"] for r in first[:5]]
    for vid in hidden:
        assert tc.post(f"/api/video/{vid}", json={"status": "hidden"}).status_code == 200
    nxt = tc.get("/api/videos", params={"order": "newest", "offset": len(first) - len(hidden)}).json()["rows"]
    ref = tc.get("/api/videos", params={"order": "newest", "offset": 0}).json()["rows"]  # fresh list, hidden gone
    assert [r["id"] for r in nxt][:5] == [r["id"] for r in ref][55:60]
    assert not {r["id"] for r in nxt} & {r["id"] for r in first}


def test_page_param_still_works(tc):
    d = tc.get("/api/videos", params={"page": 3}).json()
    assert d["offset"] == 120 and len(d["rows"]) == N - 120 and d["more"] is False


def test_history_rows_only_pages(tc):
    first = tc.get("/api/history").json()
    assert first["more"] and "timeline" in first
    n1 = sum(len(g["rows"]) for g in first["days"])
    rest = tc.get("/api/history", params={"offset": n1, "rows_only": 1}).json()
    assert set(rest) == {"days", "total", "offset", "more"} and rest["more"] is False
    ids = [r["video_id"] for d in (first, rest) for g in d["days"] for r in g["rows"]]
    assert len(ids) == N == len(set(ids))
