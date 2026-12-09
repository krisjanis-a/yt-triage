"""Interest-profile suggestions: evidence gathering, validation of model output, storage. Fake provider, no network."""
import pytest

from yttriage import db, llm, profile_suggest as ps

PROFILE = """# What I want from YouTube

## Watch (worth my time as a video)
- Live music performances

## Summary is enough
- Tech news

## Skip
- Reaction videos
"""

CFG = {"llm": {"summary_model": "fake", "summary_effort": "low"}}


@pytest.fixture
def conn(tmp_path):
    c = db.connect(tmp_path / "t.db")
    db.set_setting(c, "profile", PROFILE)
    db.upsert_video(c, "v1", source="sub", title="Synth patch walkthrough", channel_title="Synth Chan")
    db.set_triage(c, "v1", "skip", 20, "", ["synths"], "claude-test")
    db.upsert_video(c, "v2", source="sub", title="Phone launch recap", channel_title="Tech Chan")
    db.set_triage(c, "v2", "watch", 80, "set by you", None, "user")
    c.execute("INSERT INTO watch_history(video_id, watched_at, title, channel_id, channel_title, origin, imported_at) "
              "VALUES('v1', ?, 'Synth patch walkthrough', 'UCs', 'Synth Chan', 'takeout', ?)", (db.now(), db.now()))
    c.commit()
    yield c
    c.close()


def test_signals_pick_up_library_evidence(conn):
    s = ps.signals(conn)
    assert s["history_channels"][0]["channel"] == "Synth Chan"
    assert [r["title"] for r in s["watched_despite"]] == ["Synth patch walkthrough"]  # AI said skip, watched anyway
    assert [r["verdict"] for r in s["own_verdicts"]] == ["watch"]
    assert "synths (1)" in s["feed_topics"]["skip"]
    assert "Synth Chan" in ps._render(s)


def _s(**kw):
    return {"kind": "add", "bucket": "", "rule": "", "existing": "", "question": "", "options": [], "why": "x"} | kw


def test_clean_keeps_only_applicable_suggestions():
    raw = [
        _s(kind="add", bucket="watch", rule="Synth patch walkthroughs"),
        _s(kind="add", bucket="watch", rule="live music  PERFORMANCES"),       # already in the profile
        _s(kind="add", bucket="nowhere", rule="x"),                              # unknown bucket
        _s(kind="move", bucket="watch", existing="tech news"),                   # case-insensitive match
        _s(kind="move", bucket="summary", existing="Tech news"),                 # same bucket: no-op
        _s(kind="remove", existing="Not a rule"),                                # does not exist
        _s(kind="remove", existing="Reaction videos", bucket="skip", rule="junk"),
        _s(kind="about", rule="Learning modular synths."),
        _s(kind="question", question="Podcasts?", options=[
            {"label": "Summary", "bucket": "summary", "rule": "Podcasts"},
            {"label": "Depends", "bucket": "", "rule": ""}]),
        _s(kind="question", question="One option only?", options=[{"label": "A", "bucket": "watch", "rule": "A"}]),
        _s(kind="add", bucket="skip", rule="Synth patch walkthroughs"),          # duplicate of the first
    ]
    out = ps.clean(raw, PROFILE)
    assert [(o["kind"], o["bucket"]) for o in out] == [
        ("add", "watch"), ("move", "watch"), ("remove", ""), ("about", "about"), ("question", "")]
    move = out[1]
    assert move["existing"] == "Tech news" and move["from"] == "summary"  # copied exactly from the profile
    assert out[2]["rule"] == "" and out[2]["from"] == "skip"
    assert len(out[4]["options"]) == 2


class FakeProvider:
    def __init__(self, out):
        self.out, self.calls = out, []

    def json(self, system, user, schema, model, effort="low", max_tokens=16000):
        self.calls.append((system, user))
        return self.out


def test_generate_stores_and_resolve_removes(conn, monkeypatch):
    fake = FakeProvider({"suggestions": [_s(kind="add", bucket="watch", rule="Synth patch walkthroughs"),
                                         _s(kind="remove", existing="Gone rule")]})
    monkeypatch.setattr(llm, "get", lambda cfg: fake)
    monkeypatch.setattr(llm, "guard", lambda cfg: None)
    assert ps.generate(conn, CFG) == {"suggestions": 1}
    system, user = fake.calls[0]
    assert "Live music performances" in system and "Synth patch walkthrough" in user
    d = ps.load(conn)
    assert d["generated_at"] and d["evidence"]["watched_despite"] == 1
    assert ps.resolve(conn, d["items"][0]["id"]) == 0
    assert ps.load(conn)["items"] == []


def test_generate_refuses_empty_library(tmp_path, monkeypatch):
    c = db.connect(tmp_path / "e.db")
    monkeypatch.setattr(llm, "get", lambda cfg: pytest.fail("no model call expected"))
    with pytest.raises(ValueError, match="Not enough data"):
        ps.generate(c, CFG)
