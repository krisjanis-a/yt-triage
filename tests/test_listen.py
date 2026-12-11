"""Listenable: AI guess from triage, channel default, your own toggle (in that order of strength), and the Feed filter."""
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from yttriage import core, db, llm, runner, triage
from yttriage.api import channels, videos

CFG = {"triage": {"batch_size": 10, "use_comments": False, "skip_shorts": True, "min_duration_s": 0,
                  "max_duration_s": 0},
       "llm": {"triage_model": "fake", "triage_effort": "low"}}


class FakeLLM:
    """Says podcast-titled videos are listenable; records which schema each call used."""
    def __init__(self):
        self.schemas = []

    def json(self, system, user, schema, model, effort="low"):
        self.schemas.append(schema)
        ids = [line.split("id: ")[1] for line in user.splitlines() if line.startswith("### id: ")]
        if schema is triage.LISTEN_SCHEMA:
            return {"results": [{"id": i, "listenable": True} for i in ids]}
        return {"results": [{"id": i, "verdict": "watch", "score": 50, "reason": "r", "topics": [],
                             "listenable": i.startswith("pod")} for i in ids]}


@pytest.fixture
def fake(monkeypatch):
    f = FakeLLM()
    monkeypatch.setattr(llm, "get", lambda cfg: f)
    monkeypatch.setattr(llm, "guard", lambda cfg: None)
    monkeypatch.setattr(core, "enrich", lambda *a, **k: None)
    return f


@pytest.fixture
def path(tmp_path):
    p = tmp_path / "t.db"
    c = db.connect(p)
    for vid, ch in (("pod1", "UCa"), ("demo1", "UCa"), ("demo2", "UCb")):
        db.upsert_video(c, vid, source="sub", title=vid, channel_id=ch, channel_title=ch, duration_s=1200)
    c.commit()
    c.close()
    return p


def test_triage_stores_listenable_guess(path, fake):
    c = db.connect(path)
    triage.run(c, CFG)
    got = dict(c.execute("SELECT id, listenable FROM videos").fetchall())
    assert got == {"pod1": 1, "demo1": 0, "demo2": 0}


def test_user_verdict_keeps_ai_listenable(path, fake):
    c = db.connect(path)
    triage.run(c, CFG)
    db.set_triage(c, "pod1", "skip", None, "set by you", None, "user")
    assert c.execute("SELECT listenable FROM videos WHERE id='pod1'").fetchone()[0] == 1


def test_rule_watch_gets_listen_only_pass(path, fake):
    c = db.connect(path)
    db.set_channel_rating(c, "UCb", db.RATING_ALWAYS)
    triage.run(c, CFG)
    assert tuple(c.execute("SELECT triaged_by, listenable FROM videos WHERE id='demo2'").fetchone()) == ("rule", 1)
    assert triage.LISTEN_SCHEMA in fake.schemas


def test_backfill_only_open_watch_summary_without_guess(path, fake):
    c = db.connect(path)
    c.execute("UPDATE videos SET verdict='watch'")
    c.execute("UPDATE videos SET verdict='skip' WHERE id='demo2'")
    c.execute("UPDATE videos SET listenable=0 WHERE id='demo1'")
    c.commit()
    ids = triage.backfill_ids(c)
    assert ids == ["pod1"]
    assert triage.listen_pass(c, CFG, ids)["labelled"] == 1
    assert c.execute("SELECT listenable FROM videos WHERE id='pod1'").fetchone()[0] == 1


@pytest.fixture
def tc(path, monkeypatch):
    c = db.connect(path)
    c.execute("UPDATE videos SET verdict='watch'")
    c.execute("UPDATE videos SET listenable=1 WHERE id='pod1'")
    c.execute("UPDATE videos SET listenable=0 WHERE id IN ('demo1', 'demo2')")
    c.commit()
    c.close()
    monkeypatch.setattr(runner, "conn", lambda: db.connect(path))
    app = FastAPI()
    app.include_router(videos.router, prefix="/api")
    app.include_router(channels.router, prefix="/api")
    return TestClient(app)


def listen_ids(tc):
    return sorted(r["id"] for r in tc.get("/api/videos", params={"listen": "yes"}).json()["rows"])


def test_listen_filter_and_precedence(tc):
    assert listen_ids(tc) == ["pod1"]
    rows = {r["id"]: r for r in tc.get("/api/videos").json()["rows"]}
    assert (rows["pod1"]["listen"], rows["pod1"]["listen_by"]) == (1, "ai")

    # channel default beats the AI guess, for every video of that channel
    assert tc.post("/api/channels/UCa", json={"listenable": True}).status_code == 200
    assert listen_ids(tc) == ["demo1", "pod1"]
    assert tc.get("/api/channels/UCa").json()["listenable"] is True

    # your own toggle beats the channel default; null goes back to it
    tc.post("/api/video/demo1", json={"listenable": False})
    assert listen_ids(tc) == ["pod1"]
    d = tc.get("/api/video/demo1").json()
    assert (d["video"]["listen"], d["video"]["listen_by"], d["channel_listen"]) == (0, "you", True)
    tc.post("/api/video/demo1", json={"listenable": None})
    assert listen_ids(tc) == ["demo1", "pod1"]

    tc.post("/api/channels/UCa", json={"listenable": None})
    assert listen_ids(tc) == ["pod1"]


def test_bad_listenable_value(tc):
    assert tc.post("/api/video/pod1", json={"listenable": "maybe"}).status_code == 400
