"""LLM call log: recording, text dedup, pruning, cost and the read-only API."""
import time

import httpx
import pytest
from fastapi.testclient import TestClient

from yttriage import db, llm, runner, usage
from yttriage.api import usage as usage_api


@pytest.fixture
def cfg(tmp_path, monkeypatch):
    path = tmp_path / "t.db"
    db.connect(path).close()
    c = {"general": {"db_path": str(path)}, "llm": {"provider": "openai", "base_url": "https://api.openai.com/v1"},
         "usage": {"keep_text_days": 90, "max_text_mb": 200,
                   "prices": {"gpt-x": {"input": 1.0, "output": 10.0, "cache_read": 0.1}}}}
    monkeypatch.setattr(llm, "guard", lambda cfg: None)
    monkeypatch.setattr(usage, "maybe_prune", lambda cfg: None)
    monkeypatch.setattr(runner, "conn", lambda: db.connect(path))
    monkeypatch.setattr(usage_api, "load_config", lambda: c)
    return c


def _conn(cfg):
    from pathlib import Path
    return db.connect(Path(cfg["general"]["db_path"]))


def _fake_post(monkeypatch, usage_=None, status=200):
    def post(url, json, headers, timeout):
        body = {"model": "gpt-x-2026-01-01", "usage": usage_,
                "choices": [{"message": {"role": "assistant", "content": "hi"}, "finish_reason": "stop"}]}
        return httpx.Response(status, json=body if status == 200 else {"error": "boom"},
                              request=httpx.Request("POST", url))
    monkeypatch.setattr(llm.httpx, "post", post)


def test_openai_call_logged_with_origin_tokens_and_cost(cfg, monkeypatch):
    _fake_post(monkeypatch, {"prompt_tokens": 1000, "completion_tokens": 200,
                             "prompt_tokens_details": {"cached_tokens": 400}})
    p = llm.OpenAICompatProvider(cfg, cfg["llm"]["base_url"])
    with usage.tag(trigger="scheduled", job="cycle"), usage.tag(feature="triage", ref="a,b"):
        assert p.text("SYS", "USER", "gpt-x") == "hi"
    c = _conn(cfg)
    r = usage.calls(c, cfg)["calls"][0]
    assert (r["feature"], r["ref"], r["trigger"], r["job"]) == ("triage", "a,b", "scheduled", "cycle")
    assert r["model"] == "gpt-x-2026-01-01"  # answering model; priced by prefix
    assert (r["input_tokens"], r["cache_read_tokens"], r["output_tokens"]) == (600, 400, 200)
    assert r["cost"] == pytest.approx((600 * 1 + 400 * 0.1 + 200 * 10) / 1e6)
    d = usage.call(c, cfg, r["id"])
    assert [(p["role"], p["content"]) for p in d["parts"]] == [
        ("system", "SYS"), ("user", "USER"), ("response", {"role": "assistant", "content": "hi"})]


def test_failed_call_logged(cfg, monkeypatch):
    _fake_post(monkeypatch, status=500)
    p = llm.OpenAICompatProvider(cfg, cfg["llm"]["base_url"])
    with pytest.raises(llm.LLMError):
        p.text("SYS", "USER", "gpt-x")
    r = usage.calls(_conn(cfg), cfg)["calls"][0]
    assert r["status"] == "error" and "500" in r["error"] and r["has_text"]


def test_repeated_context_stored_once(cfg):
    history = [("system", "S" * 5000), ("user", "first question")]
    for i in range(5):
        usage.record(cfg, provider="openai", model="gpt-x", started=time.time(), parts=list(history),
                     response=f"answer {i}")
        history += [("assistant", f"answer {i}"), ("user", f"question {i}")]
    c = _conn(cfg)
    # system + first question + 5 answers + 5 follow-up questions (the last one never sent)
    assert c.execute("SELECT count(*) FROM llm_texts").fetchone()[0] == 2 + 5 + 4
    assert len(usage.call(c, cfg, 5)["parts"]) == 2 + 8 + 1


def test_prune_keeps_stats_drops_old_text(cfg):
    usage.record(cfg, provider="openai", model="gpt-x", started=time.time(), parts=[("user", "old")],
                 response="r", tokens={"input": 10, "output": 5})
    usage.record(cfg, provider="openai", model="gpt-x", started=time.time(), parts=[("user", "new")], response="r2")
    c = _conn(cfg)
    c.execute("UPDATE llm_calls SET created_at='2000-01-01T00:00:00+00:00' WHERE id=1")
    c.commit()
    out = usage.prune(c, cfg)
    assert out["calls_text_dropped"] == 1
    assert usage.call(c, cfg, 1)["parts"] == [] and usage.call(c, cfg, 2)["has_text"]
    assert usage.stats(c, cfg)["totals"]["all"]["input_tokens"] == 10


def test_prune_by_size(cfg):
    import os
    for i in range(3):
        usage.record(cfg, provider="openai", model="gpt-x", started=time.time(),
                     parts=[("user", os.urandom(400_000).hex())])
    c = _conn(cfg)
    cfg["usage"]["max_text_mb"] = 1  # each text ~0.45 MB compressed (random hex compresses ~2x)
    usage.prune(c, cfg)
    assert usage.text_bytes(c) <= 1024 * 1024
    assert usage.call(c, cfg, 3)["has_text"] and not usage.call(c, cfg, 1)["has_text"]


def test_api(cfg):
    usage.record(cfg, provider="openai", model="gpt-x", started=time.time(), parts=[("user", "q")], response="a",
                 tokens={"input": 100, "output": 10})
    usage.record(cfg, provider="openai", model="local-model", started=time.time(), parts=[("user", "q")],
                 response="a", tokens={"input": 7})
    from yttriage.web import app
    client = TestClient(app)
    s = client.get("/api/usage/stats").json()
    assert s["totals"]["today"]["calls"] == 2 and s["totals"]["today"]["unpriced_calls"] == 1
    assert s["unpriced_models"] == ["local-model"]
    page = client.get("/api/usage/calls", params={"limit": 1}).json()
    assert page["more"] and page["calls"][0]["model"] == "local-model"
    assert client.get("/api/usage/calls", params={"model": "gpt-x"}).json()["calls"][0]["cost"] == pytest.approx(0.0002)
    assert client.get("/api/usage/calls/1").json()["parts"][0]["content"] == "q"
    assert client.get("/api/usage/calls/99").status_code == 404


def test_anthropic_call_logged(cfg):
    from types import SimpleNamespace as NS

    class Block:
        type, text = "text", "ok"

        def model_dump(self, exclude_none=True):
            return {"type": "text", "text": "ok"}

    resp = NS(model="claude-x", stop_reason="end_turn", content=[Block()],
              usage=NS(input_tokens=50, output_tokens=5, cache_read_input_tokens=1000, cache_creation_input_tokens=0))
    p = object.__new__(llm.AnthropicProvider)
    p.cfg, p.fallbacks = cfg, False
    p.client = NS(messages=NS(create=lambda **kw: resp))
    with usage.tag(feature="summary", ref="vid1"):
        p.create("claude-x", max_tokens=10, system=[{"type": "text", "text": "SYS"}],
                 tools=[{"name": "t"}], messages=[{"role": "user", "content": "hello"}])
    c = _conn(cfg)
    r = usage.call(c, cfg, 1)
    assert (r["feature"], r["input_tokens"], r["cache_read_tokens"], r["params"]["max_tokens"]) == ("summary", 50, 1000, 10)
    assert [p["role"] for p in r["parts"]] == ["system", "tools", "user", "response"]
    assert r["parts"][-1]["content"] == [{"type": "text", "text": "ok"}]


def test_runner_job_carries_origin(cfg, monkeypatch):
    import threading
    seen, done = {}, threading.Event()
    monkeypatch.setattr(runner, "load_config", lambda: cfg)

    def job(c, cfg_, progress):
        seen.update(usage.current())
        done.set()
    with usage.tag(trigger="scheduled"):
        runner.start("cyc-test", "t", job)
    done.wait(5)
    assert seen == {"trigger": "scheduled", "job": "cyc-test"}
