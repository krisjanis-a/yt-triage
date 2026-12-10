"""Stored chat sessions: messages persist and the reply runs in the background with live tool progress."""
import threading

import pytest
from fastapi.testclient import TestClient

from yttriage import chat, db, runner
from yttriage.web import app


@pytest.fixture
def client(tmp_path, monkeypatch):
    path = tmp_path / "t.db"
    db.connect(path).close()
    monkeypatch.setattr(runner, "conn", lambda: db.connect(path))
    monkeypatch.setattr(chat, "load_config", lambda: {})
    return TestClient(app)


def test_chat_persists_and_reports_progress(client, monkeypatch):
    release, called, seen = threading.Event(), threading.Event(), []

    def fake_run(conn, cfg, history, on_tool=None, on_text=None, **kw):
        seen.append([m["content"] for m in history])
        on_tool("search_library", {"query": "synths"})
        on_text("**partial")
        called.set()
        release.wait(5)
        return {"reply": "**done**", "tool_calls": [{"name": "search_library", "input": {"query": "synths"}}]}

    monkeypatch.setattr(chat, "run", fake_run)
    sid = client.post("/api/chats", json={"text": "find synth videos"}).json()["id"]
    assert called.wait(5)

    live = client.get(f"/api/chats/{sid}").json()  # reply still running: progress visible, user message stored
    assert live["running"]["tools"][0]["name"] == "search_library"
    assert [m["role"] for m in live["messages"]] == ["user"]
    assert "partial" in live["running"]["html"]
    assert client.post(f"/api/chats/{sid}/messages", json={"text": "again"}).status_code == 409
    assert client.get("/api/chats").json()[0]["running"] is True

    release.set()
    for _ in range(100):
        if sid not in chat.ACTIVE:
            break
        threading.Event().wait(0.02)
    done = client.get(f"/api/chats/{sid}").json()
    assert done["running"] is None
    assert [m["role"] for m in done["messages"]] == ["user", "assistant"]
    assert "<strong>done</strong>" in done["messages"][1]["html"]
    assert done["messages"][1]["tools"][0]["input"] == {"query": "synths"}
    assert done["title"] == "find synth videos"

    client.post(f"/api/chats/{sid}/messages", json={"text": "more"})  # history is sent to the model on follow-ups
    for _ in range(100):
        if sid not in chat.ACTIVE:
            break
        threading.Event().wait(0.02)
    assert seen[-1] == ["find synth videos", "**done**", "more"]

    client.post(f"/api/chats/{sid}/delete")
    assert client.get(f"/api/chats/{sid}").status_code == 404
    assert client.get("/api/chats").json() == []


class FakeStream:
    """httpx.stream stand-in that serves canned server-sent-event lines."""
    def __init__(self, lines, status=200, body=b"bad request"):
        self.lines, self.status_code, self.body = lines, status, body

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def iter_lines(self):
        return iter(self.lines)

    def read(self):
        return self.body


def test_openai_stream_assembles_text_and_tool_calls(monkeypatch):
    import json

    from yttriage import llm
    chunks = [{"choices": [{"delta": {"content": "Let me "}}]}, {"choices": [{"delta": {"content": "look."}}]},
              {"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "c1", "function": {"name": "search_videos",
                                                                                          "arguments": '{"qu'}}]}}]},
              {"choices": [{"delta": {"tool_calls": [{"index": 0, "function": {"arguments": 'ery": "synth"}'}}]}}]},
              {"choices": [{"delta": {}, "finish_reason": "tool_calls"}]}, {"choices": []}]
    lines = ["", ": keep-alive"] + [f"data: {json.dumps(c)}" for c in chunks] + ["data: [DONE]"]
    monkeypatch.setattr(llm.httpx, "stream", lambda *a, **k: FakeStream(lines))
    monkeypatch.setattr(llm, "guard", lambda cfg: None)
    p = llm.OpenAICompatProvider({}, "http://x/v1")
    got = []
    choice = p.complete_stream("m", [], got.append)
    assert got == ["Let me ", "look."]
    assert choice["message"]["content"] == "Let me look."
    assert choice["message"]["tool_calls"] == [{"id": "c1", "type": "function",
                                                "function": {"name": "search_videos", "arguments": '{"query": "synth"}'}}]

    monkeypatch.setattr(llm.httpx, "stream", lambda *a, **k: FakeStream([], status=400))
    with pytest.raises(llm.LLMError, match="400"):
        p.complete_stream("m", [], got.append)


def test_openai_tools_retry_with_reasoning_off(monkeypatch):
    """Newer OpenAI models refuse function tools on /chat/completions while reasoning: retry once with it off,
    then send it off from the start for that model."""
    import json

    from yttriage import llm
    monkeypatch.setattr(llm, "guard", lambda cfg: None)
    monkeypatch.setattr(llm, "_NO_REASONING_WITH_TOOLS", set())
    refusal = (b'{"error": {"message": "Function tools with reasoning_effort are not supported for m in '
               b'/v1/chat/completions. To use function tools, use /v1/responses or set reasoning_effort to \'none\'.", '
               b'"param": "reasoning_effort"}}')
    ok = [f"data: {json.dumps({'choices': [{'delta': {'content': 'hi'}, 'finish_reason': 'stop'}]})}", "data: [DONE]"]
    bodies = []

    def stream(method, url, json, **k):
        bodies.append(json)
        return FakeStream(ok) if json.get("reasoning_effort") == "none" else FakeStream([], 400, refusal)
    monkeypatch.setattr(llm.httpx, "stream", stream)
    p = llm.OpenAICompatProvider({}, "http://x/v1")
    tools = [{"type": "function", "function": {"name": "t", "parameters": {}}}]
    assert p.complete_stream("m", [], lambda t: None, tools=tools)["message"]["content"] == "hi"
    assert [b.get("reasoning_effort") for b in bodies] == [None, "none"]
    p.complete_stream("m", [], lambda t: None, tools=tools)
    assert bodies[-1]["reasoning_effort"] == "none" and len(bodies) == 3
    with pytest.raises(llm.LLMError, match="400"):  # no tools: not this refusal, no retry
        p.complete_stream("other", [], lambda t: None)


# ── conversation starters ──

def test_prompts_without_ai_come_from_the_library(client, monkeypatch):
    from yttriage import llm
    monkeypatch.setattr(llm, "ai_enabled", lambda cfg: False)
    d = client.get("/api/chats/prompts").json()
    assert d["source"] == "library" and d["refresh"] is False
    assert d["prompts"] and all(p["title"] and p["prompt"] for p in d["prompts"])


def test_prompts_are_generated_stored_and_throttled(client, monkeypatch, tmp_path):
    from yttriage import chat_prompts, llm

    class Fake:
        def json(self, system, user, schema, model, effort="low", max_tokens=0):
            assert "Facts about the library" in user
            return {"prompts": [{"title": "Plan drawing", "prompt": "Make a plan from Drawing.", "icon": "plan"},
                                {"title": "", "prompt": "dropped", "icon": "plan"},
                                {"title": "Odd icon", "prompt": "Fine.", "icon": "rocket"}]}

    monkeypatch.setattr(llm, "ai_enabled", lambda cfg: True)
    monkeypatch.setattr(llm, "guard", lambda cfg: None)
    monkeypatch.setattr(llm, "get", lambda cfg: Fake())
    monkeypatch.setattr("yttriage.api.chat.load_config", lambda: {"llm": {"provider": "anthropic", "chat_model": "x"}})
    first = client.get("/api/chats/prompts").json()
    assert first["refresh"] is True
    assert client.get("/api/chats/prompts").json()["refresh"] is False  # one automatic attempt an hour
    d = client.post("/api/chats/prompts").json()
    assert [p["title"] for p in d["prompts"]] == ["Plan drawing", "Odd icon"]
    assert d["prompts"][1]["icon"] == "search"
    stored = client.get("/api/chats/prompts").json()
    assert stored["source"] == "ai" and stored["prompts"] == d["prompts"]
    assert not chat_prompts.stale(stored)


def test_prompt_refresh_reports_ai_off(client, monkeypatch):
    from yttriage import llm

    def off(cfg):
        raise llm.LLMDisabled("AI is switched off (kill switch)")

    monkeypatch.setattr(llm, "guard", off)
    monkeypatch.setattr("yttriage.api.chat.load_config", lambda: {"llm": {}})
    r = client.post("/api/chats/prompts")
    assert r.status_code == 409 and "switched off" in r.json()["detail"]


def _wait_done(sid):
    for _ in range(100):
        if sid not in chat.ACTIVE:
            return
        threading.Event().wait(0.02)


def test_chat_model_and_effort_override(client, monkeypatch):
    """The chat window's model/effort are stored per chat, reach the run, and the reply records who answered."""
    from yttriage import config
    cfg = {"llm": {**config.DEFAULTS["llm"]}}
    monkeypatch.setattr(chat, "load_config", lambda: cfg)
    monkeypatch.setattr("yttriage.api.chat.load_config", lambda overrides=True: cfg)
    seen = []

    def fake_run(conn, cfg_, history, model="", effort="", **kw):
        seen.append((model, effort))
        return {"reply": "ok", "tool_calls": [], "model": f"{model or 'default'} · {effort or 'default'}"}

    monkeypatch.setattr(chat, "run", fake_run)
    sid = client.post("/api/chats", json={"text": "hi", "model": "claude-sonnet-5-5", "effort": "high"}).json()["id"]
    _wait_done(sid)
    d = client.get(f"/api/chats/{sid}").json()
    assert seen[-1] == ("claude-sonnet-5-5", "high")
    assert (d["model"], d["effort"]) == ("claude-sonnet-5-5", "high")
    assert d["messages"][1]["model"] == "claude-sonnet-5-5 · high"

    assert client.post(f"/api/chats/{sid}/options", json={"model": "", "effort": "max!"}).status_code == 400
    assert client.post(f"/api/chats/{sid}/options", json={"model": "", "effort": "low"}).json() == {"ok": True}
    client.post(f"/api/chats/{sid}/messages", json={"text": "again"})
    _wait_done(sid)
    assert seen[-1] == ("", "low")

    # picked for Anthropic: dropped once the provider is Ollama, which also takes no effort
    client.post(f"/api/chats/{sid}/options", json={"model": "claude-haiku-5-5", "effort": "high"})
    cfg["llm"]["provider"] = "ollama"
    client.post(f"/api/chats/{sid}/messages", json={"text": "local"})
    _wait_done(sid)
    assert seen[-1] == ("", "")
    assert client.get(f"/api/chats/{sid}").json()["model"] == ""


def test_mode_uses_override_for_library_only():
    from yttriage import config
    cfg = {"llm": {**config.DEFAULTS["llm"]}}
    m = chat.Mode(cfg, "library", model="x-model", effort="high")
    assert (m.model, m.effort) == ("x-model", "high")
    assert chat.Mode(cfg, "library").model == cfg["llm"]["chat_model"]
    h = chat.Mode(cfg, "help", model="x-model", effort="high")
    assert (h.model, h.effort) == (chat.help_model(cfg), "low")


def test_app_links_point_to_library_pages(tmp_path):
    from yttriage.api.deps import app_links, render_md
    c = db.connect(tmp_path / "a.db")
    ch = "UC" + "a" * 22
    db.upsert_video(c, "abcdefghijk", title="Known", channel_id=ch)
    c.commit()
    md = ("[Known](https://youtu.be/abcdefghijk?t=42) [App](/video/abcdefghijk) [Gone](https://youtu.be/zzzzzzzzzzz) "
          f"[Chan](/channel/{ch}) [Help](/help#chat)")
    out = app_links(c, render_md(md))
    assert out.count('href="/video/abcdefghijk"') == 2
    assert 'href="https://youtu.be/abcdefghijk?t=42" class="yt-link"' in out  # timestamp kept on the YouTube link
    assert 'href="https://youtu.be/abcdefghijk" class="yt-link"' in out
    assert '<a href="https://youtu.be/zzzzzzzzzzz"' in out and "/video/zzzzzzzzzzz" not in out  # not in library
    assert f'href="/channel/{ch}"' in out and f"youtube.com/channel/{ch}" in out
    assert 'href="/help#chat"' in out
