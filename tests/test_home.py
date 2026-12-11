"""Home dashboard: period stats, facts and rotating picks."""
from datetime import datetime, timedelta, timezone

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from yttriage import db, runner
from yttriage.api import home


def _at(days_ago: float) -> str:
    return (datetime.now(timezone.utc) - timedelta(days=days_ago)).isoformat(timespec="seconds")


@pytest.fixture
def tc(tmp_path, monkeypatch):
    path = tmp_path / "t.db"
    c = db.connect(path)
    for i in range(30):
        db.upsert_video(c, f"v{i:02d}", source="sub", title=f"Video {i}", channel_id=f"UC{i % 3}",
                        channel_title=f"Chan {i % 3}", published_at=_at(i), duration_s=300 + i * 60)
        db.set_triage(c, f"v{i:02d}", "watch" if i < 20 else "skip", 50 + i, "r", ["cars" if i % 2 else "film"], "test")
    hist = [(f"h{i}", _at(i * .5), f"Watched {i}", "UCa" if i < 6 else "UCb", "Alpha" if i < 6 else "Beta")
            for i in range(10)]
    hist.append(("h_old", _at(400), "Old", "UCb", "Beta"))  # Beta was watched long ago; Alpha is new
    c.executemany("INSERT INTO watch_history(video_id, watched_at, title, channel_id, channel_title, origin, imported_at)"
                  " VALUES(?, ?, ?, ?, ?, 'takeout', ?)", [(*h[:5], h[1]) for h in hist])
    c.commit()
    c.close()
    monkeypatch.setattr(runner, "conn", lambda: db.connect(path))
    app = FastAPI()
    app.include_router(home.router, prefix="/api")
    return TestClient(app)


def test_week_stats(tc):
    d = tc.get("/api/home", params={"period": "week"}).json()
    assert d["days"] == 7 and len(d["daily"]) == 7
    assert d["totals"]["videos"] == 10 and d["totals"]["channels"] == 2
    assert d["totals"]["new_channels"] == 1  # Alpha
    assert d["top_channels"][0]["title"] == "Alpha"
    assert d["library"]["watch"] == 20
    assert sum(x["n"] for x in d["daily"]) == 10
    assert len(d["facts"]) <= home.FACTS


def test_picks_are_open_watch_videos_without_repeats(tc):
    d = tc.get("/api/home", params={"seed": 1}).json()
    ids = [r["id"] for s in d["picks"] for r in s["rows"]]
    assert d["picks"][0]["key"] == "best" and len(d["picks"][0]["rows"]) == home.PICKS
    assert len(ids) == len(set(ids))
    assert all(int(i[1:]) < 20 for i in ids)  # only Watch verdicts


def test_seed_decides_the_mix(tc):
    get = lambda s: [r["id"] for r in tc.get("/api/home", params={"seed": s}).json()["picks"][0]["rows"]]  # noqa: E731
    assert get(5) == get(5)
    assert any(get(5) != get(s) for s in range(6, 12))


def test_trend_colors():
    assert home._trend(.1, .3, .03) == "good"
    assert home._trend(.3, .1, .03) == "bad"
    assert home._trend(.31, .3, .03) == "same"
    assert home._trend(.8, .5, .05, lower_better=False) == "good"
    assert home._trend(None, .5, .05) == "none"


def test_habits(tc):
    d = tc.get("/api/home", params={"period": "week"}).json()
    by = {h["id"]: h for h in d["habits"]}
    # 10 watches this week, none the week before: time shows with no trend, shares need both periods
    assert by["time"]["trend"] == "none" and by["time"]["before"] is None
    assert by["late"]["trend"] == "none"
    assert all(h["tip"] for h in d["habits"])
    assert "ai" not in by  # no ratings yet
