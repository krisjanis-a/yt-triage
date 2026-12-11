"""Learning from the user's own data (taste.py) and its use in triage. Fake provider, no network, no embedding model."""
import json
from datetime import datetime, timedelta, timezone

import pytest

from yttriage import db, llm, taste, triage

CFG = {"llm": {"summary_model": "fake-sum", "summary_effort": "low", "triage_model": "fake-tri", "triage_effort": "low"},
       "triage": {"learn": True, "batch_size": 15, "skip_shorts": True, "min_duration_s": 0, "max_duration_s": 0,
                  "use_comments": False},
       "embed": {"model": "none"}}


@pytest.fixture
def conn(tmp_path):
    c = db.connect(tmp_path / "t.db")
    for vid, title, ch in [("r1", "Drum solo live 1985", "UCa"), ("r2", "Ten drama facts", "UCb"),
                           ("n1", "New drum cover", "UCa")]:
        db.upsert_video(c, vid, source="sub", title=title, channel_id=ch, channel_title=f"Chan {ch}")
    db.set_video_rating(c, "r1", 9)
    c.execute("UPDATE videos SET notes='amazing groove, watch again' WHERE id='r1'")
    db.set_video_rating(c, "r2", 2)
    db.set_channel_rating(c, "UCb", 3)
    db.set_channel_note(c, "UCa", "best live drummer channel")
    c.execute("INSERT INTO playlists(id, title, url, item_count) VALUES('PL1', 'concerts', 'u', 1)")
    db.upsert_video(c, "p1", source="PL1", title="Live at Wacken", channel_id="UCc", channel_title="Chan UCc")
    c.commit()
    yield c
    c.close()


class FakeProvider:
    def __init__(self, text="", out=None):
        self.text_out, self.out, self.calls = text, out, []

    def text(self, system, user, model, effort="medium", max_tokens=16000):
        self.calls.append((system, user))
        return self.text_out

    def json(self, system, user, schema, model, effort="low", max_tokens=16000):
        self.calls.append((system, user))
        return self.out(user) if callable(self.out) else self.out


def test_render_carries_comments_ratings_and_playlists(conn):
    s = taste.signals(conn)
    text = taste.render(s)
    assert "amazing groove" in text and "best live drummer channel" in text
    assert "concerts" in text and "Live at Wacken" in text
    assert taste.evidence(s)["rated_videos"] == 2 and taste.evidence(s)["playlists"] == 1


def test_fingerprint_follows_own_inputs_only(conn):
    fp = taste.fingerprint(conn, "p")
    db.upsert_video(conn, "x", source="sub", title="unrelated")  # a new feed video is not your input
    assert taste.fingerprint(conn, "p") == fp
    db.set_video_rating(conn, "x", 7)
    assert taste.fingerprint(conn, "p") != fp
    assert taste.fingerprint(conn, "other profile") != taste.fingerprint(conn, "p")


def test_generate_and_due(conn, monkeypatch):
    fake = FakeProvider("## Values\n- Live drumming")
    monkeypatch.setattr(llm, "get", lambda cfg: fake)
    monkeypatch.setattr(llm, "guard", lambda cfg: None)
    assert taste.due(conn, CFG)
    taste.generate(conn, CFG)
    assert "amazing groove" in fake.calls[0][1]
    assert taste.prompt_text(conn, CFG) == "## Values\n- Live drumming"
    assert not taste.due(conn, CFG)  # nothing changed
    db.set_video_rating(conn, "n1", 8)
    assert not taste.due(conn, CFG)  # changed, but generated less than MIN_HOURS ago
    d = json.loads(db.get_setting(conn, taste.KEY))
    d["generated_at"] = (datetime.now(timezone.utc) - timedelta(hours=taste.MIN_HOURS + 1)).isoformat()
    db.set_setting(conn, taste.KEY, json.dumps(d))
    assert taste.due(conn, CFG)
    assert not taste.due(conn, {**CFG, "triage": {**CFG["triage"], "learn": False}})
    assert taste.prompt_text(conn, {**CFG, "triage": {**CFG["triage"], "learn": False}}) == ""


def test_generate_refuses_empty_library(tmp_path, monkeypatch):
    c = db.connect(tmp_path / "e.db")
    monkeypatch.setattr(llm, "get", lambda cfg: pytest.fail("no model call expected"))
    with pytest.raises(ValueError, match="Not enough data"):
        taste.generate(c, CFG)
    assert taste.maybe_refresh(c, CFG) is False  # never raises


def test_examples_same_channel(conn):
    ex = taste.Examples(conn, CFG)  # no embeddings stored: same-channel examples only, no model loaded
    rows = conn.execute("SELECT * FROM videos WHERE id='n1'").fetchall()
    lines = ex.for_batch(rows)["n1"]
    assert len(lines) == 1 and '9/10 "Drum solo live 1985"' in lines[0] and "amazing groove" in lines[0]


def test_agreement_counts_only_verdicts_made_before_the_rating(conn):
    db.set_triage(conn, "r1", "skip", 10, "", [], "fake-tri")  # big miss: rated 9
    db.set_triage(conn, "r2", "skip", 10, "", [], "fake-tri")  # agrees: rated 2
    conn.execute("UPDATE videos SET triaged_at='2000-01-01T00:00:00+00:00'")
    a = taste.agreement(conn)["all"]
    assert a == {"rated": 2, "agree": 1, "big_miss": 1}
    conn.execute("UPDATE videos SET triaged_at='2999-01-01T00:00:00+00:00' WHERE id='r1'")  # re-triaged after rating
    assert taste.agreement(conn)["all"]["rated"] == 1


def test_triage_prompt_uses_learned_summary_and_comments(conn, monkeypatch):
    db.set_setting(conn, taste.KEY, json.dumps({"text": "- Live drumming above all", "generated_at": db.now(),
                                                "fingerprint": taste.fingerprint(conn, db.profile(conn))}))
    conn.execute("UPDATE videos SET notes='saw the start, looked good' WHERE id='n1'")
    fake = FakeProvider(out=lambda user: {"results": [
        {"id": "n1", "verdict": "watch", "score": 90, "reason": "r", "topics": [], "listenable": False}]})
    monkeypatch.setattr(llm, "get", lambda cfg: fake)
    monkeypatch.setattr(llm, "guard", lambda cfg: None)
    monkeypatch.setattr(llm, "ai_enabled", lambda cfg: True)
    monkeypatch.setattr("yttriage.core.enrich", lambda *a, **k: None)
    out = triage.run(conn, CFG, video_ids=["n1"])
    assert out["triaged"] == 1
    system, user = fake.calls[-1]
    assert "Live drumming above all" in system and "the profile wins" in system
    assert "their comment on this video: saw the start" in user
    assert "their comment on the channel: best live drummer channel" in user
    assert "their ratings of this channel's other videos" in user
