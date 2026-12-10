"""OpenAI specifics: reasoning effort, chat on /v1/responses, and the daily spending limit."""
import json
import time
from pathlib import Path

import httpx
import pytest

from yttriage import chat, db, llm, usage

URL = "https://api.openai.com/v1"
REAL_GUARD = llm.guard  # the fixture replaces it


@pytest.fixture
def cfg(tmp_path, monkeypatch):
    path = tmp_path / "t.db"
    db.connect(path).close()
    monkeypatch.setattr(llm, "guard", lambda cfg: None)
    monkeypatch.setattr(usage, "maybe_prune", lambda cfg: None)
    monkeypatch.setattr(llm, "_NO_EFFORT", set())
    return {"general": {"db_path": str(path)},
            "llm": {"provider": "openai", "base_url": URL, "chat_model": "gpt-x", "chat_effort": "high"},
            "usage": {"keep_text_days": 90, "max_text_mb": 200,
                      "prices": {"gpt-x": {"input": 1.0, "output": 10.0}, "gpt-dear": {"input": 2.0, "output": 40.0}}}}


def _calls(cfg):
    return usage.calls(db.connect(Path(cfg["general"]["db_path"])), cfg)["calls"]


# ── reasoning effort on /chat/completions (triage, summaries) ──

def test_effort_sent_to_openai_and_dropped_for_models_without_it(cfg, monkeypatch):
    bodies = []

    def post(url, json, headers, timeout):
        bodies.append(json)
        if "reasoning_effort" in json:
            return httpx.Response(400, json={"error": {"message": "Unsupported parameter", "param": "reasoning_effort"}},
                                  request=httpx.Request("POST", url))
        return httpx.Response(200, json={"choices": [{"message": {"content": "hi"}, "finish_reason": "stop"}]},
                              request=httpx.Request("POST", url))
    monkeypatch.setattr(llm.httpx, "post", post)
    p = llm.OpenAICompatProvider(cfg, URL)
    assert p.text("S", "U", "gpt-old", effort="low") == "hi"
    assert [b.get("reasoning_effort") for b in bodies] == ["low", None]
    p.text("S", "U", "gpt-old", effort="low")  # remembered: no second refusal
    assert len(bodies) == 3 and "reasoning_effort" not in bodies[-1]


def test_no_effort_sent_to_compatible_servers(cfg, monkeypatch):
    bodies = []
    monkeypatch.setattr(llm.httpx, "post", lambda url, json, **k: bodies.append(json) or httpx.Response(
        200, json={"choices": [{"message": {"content": "x"}, "finish_reason": "stop"}]},
        request=httpx.Request("POST", url)))
    llm.OpenAICompatProvider(cfg, "http://localhost:11434/v1").text("S", "U", "llama", effort="high")
    assert "reasoning_effort" not in bodies[0]


# ── chat on /v1/responses ──

class FakeStream:
    def __init__(self, events, status=200, body=b""):
        self.lines = [f"data: {json.dumps(e)}" for e in events]
        self.status_code, self.body = status, body

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def iter_lines(self):
        return iter(self.lines)

    def read(self):
        return self.body


USAGE = {"input_tokens": 1000, "output_tokens": 300, "input_tokens_details": {"cached_tokens": 200},
         "output_tokens_details": {"reasoning_tokens": 250}}


def _events(output, text=""):
    ev = [{"type": "response.output_text.delta", "delta": d} for d in text.split("|") if d]
    ev += [{"type": "response.output_item.done", "item": it} for it in output]
    return ev + [{"type": "response.completed",
                  "response": {"status": "completed", "model": "gpt-x", "output": output, "usage": USAGE}}]


def test_chat_uses_responses_with_reasoning_and_tools(cfg, monkeypatch):
    reasoning = {"id": "rs_1", "type": "reasoning", "summary": [], "encrypted_content": "ENC"}
    call = {"id": "fc_1", "type": "function_call", "call_id": "c1", "name": "search_videos",
            "arguments": '{"query": "life"}', "status": "completed"}
    answer = {"id": "msg_1", "type": "message", "role": "assistant",
              "content": [{"type": "output_text", "text": "Try this one.", "annotations": []}]}
    steps = iter([_events([reasoning, call]), _events([reasoning, answer], "Try |this one.")])
    bodies = []

    def stream(method, url, json, **k):
        assert url == f"{URL}/responses"
        bodies.append(json)
        return FakeStream(next(steps))
    monkeypatch.setattr(llm.httpx, "stream", stream)
    monkeypatch.setattr(chat.tools, "call_chat_tool", lambda conn, cfg, name, args: {"found": [args["query"]]})
    live = []
    out = chat.run(None, cfg, [{"role": "user", "content": "suggest a video"}], on_text=live.append)

    assert out == {"reply": "Try this one.", "tool_calls": [{"name": "search_videos", "input": {"query": "life"}}],
                   "model": "gpt-x · high"}
    assert live[-1] == "Try this one."
    first, second = bodies
    assert first["reasoning"] == {"effort": "high"} and first["store"] is False
    assert first["include"] == ["reasoning.encrypted_content"]
    assert first["tools"][0]["name"] == "search_videos" and "function" not in first["tools"][0]
    # the second step carries the reasoning, the call (without its stored-item id) and the tool's result
    assert second["input"][1:] == [reasoning, {k: v for k, v in call.items() if k != "id"},
                                   {"type": "function_call_output", "call_id": "c1",
                                    "output": '{"found": ["life"]}'}]
    r = _calls(cfg)[0]
    assert (r["input_tokens"], r["cache_read_tokens"], r["output_tokens"], r["reasoning_tokens"]) == (800, 200, 300, 250)


def test_responses_without_reasoning_for_models_that_refuse_it(cfg, monkeypatch):
    answer = {"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": "ok"}]}
    bodies = []

    def stream(method, url, json, **k):
        bodies.append(json)
        if "reasoning" in json:
            return FakeStream([], 400, b'{"error": {"message": "not supported", "param": "reasoning.effort"}}')
        return FakeStream(_events([answer]))
    monkeypatch.setattr(llm.httpx, "stream", stream)
    p = llm.OpenAICompatProvider(cfg, URL)
    assert p.respond("gpt-old", "S", [], [], "low")["text"] == "ok"
    assert ["reasoning" in b for b in bodies] == [True, False]


def test_responses_token_limit_raises(cfg, monkeypatch):
    monkeypatch.setattr(llm.httpx, "stream", lambda *a, **k: FakeStream([{"type": "response.incomplete", "response": {
        "status": "incomplete", "incomplete_details": {"reason": "max_output_tokens"}, "output": [], "usage": USAGE}}]))
    with pytest.raises(llm.LLMError, match="token limit"):
        llm.OpenAICompatProvider(cfg, URL).respond("gpt-x", "S", [], [], "high")
    assert _calls(cfg)[0]["status"] == "error"


# ── daily spending limit ──

def _spend(cfg, model, inp, out):
    usage.record(cfg, provider="openai", model=model, started=time.time(), parts=[],
                 tokens={"input": inp, "output": out})


def test_daily_limit(cfg):
    assert llm.over_daily_limit(cfg) is None  # no limit set
    cfg["llm"]["daily_limit_usd"] = 1.0
    _spend(cfg, "gpt-x", 100_000, 50_000)  # $0.10 + $0.50
    assert llm.over_daily_limit(cfg) is None
    # an unpriced model counts at the dearest configured price: $2 per M input
    _spend(cfg, "gpt-new", 200_000, 0)
    assert llm.over_daily_limit(cfg) == (pytest.approx(1.0), 1.0)


def test_daily_limit_blocks_requests(cfg, monkeypatch):
    monkeypatch.setattr(llm, "ai_enabled", lambda cfg: True)
    monkeypatch.setattr(llm, "over_daily_limit", lambda cfg: (5.2, 5.0))
    with pytest.raises(llm.LLMDisabled, match="daily AI spending limit"):
        REAL_GUARD(cfg)


def test_daily_limit_without_prices_does_not_block(cfg):
    cfg["llm"]["daily_limit_usd"] = 0.01
    cfg["usage"]["prices"] = {}
    _spend(cfg, "gpt-x", 10_000_000, 0)
    assert llm.over_daily_limit(cfg) is None
