"""Pluggable LLM providers. The LLM only ever receives text the app gives it; it gets no credentials and
no network access. Tool use (chat) is limited to the functions in tools.py."""
import json
import logging
import os
import sqlite3
from contextlib import closing

import httpx

from .config import db_path

log = logging.getLogger(__name__)


class LLMError(RuntimeError):
    pass


class LLMDisabled(LLMError):
    pass


# ── kill switch ──
# One switch for every AI path: triage, summaries, apps, built-in chat and the MCP server. Stored in the DB so all
# processes see a flip on their next call. Fails closed: if the state cannot be read, AI counts as off.
AI_KEY = "ai_enabled"
FORCE_OFF_ENV = "YTTRIAGE_AI_OFF"


def ai_forced_off() -> bool:
    return os.environ.get(FORCE_OFF_ENV, "").strip().lower() in ("1", "true", "yes", "on")


def ai_enabled(cfg: dict) -> bool:
    if ai_forced_off():
        return False
    try:
        with closing(sqlite3.connect(f"file:{db_path(cfg)}?mode=ro", uri=True, timeout=5)) as c:
            r = c.execute("SELECT value FROM settings WHERE key=?", (AI_KEY,)).fetchone()
    except Exception:  # noqa: BLE001 - fail closed
        log.warning("kill switch state unreadable; treating AI as off", exc_info=True)
        return False
    return r is None or r[0] == "1"


def set_ai_enabled(conn, on: bool):
    conn.execute("INSERT INTO settings(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                 (AI_KEY, "1" if on else "0"))
    conn.commit()
    log.warning("AI kill switch: AI %s", "enabled" if on else "DISABLED")


def guard(cfg: dict):
    """Raise LLMDisabled unless AI is switched on. Called before every model request and every tool call."""
    if not ai_enabled(cfg):
        raise LLMDisabled("AI is switched off (kill switch)" + (f", forced by {FORCE_OFF_ENV}" if ai_forced_off() else ""))


class Provider:
    name = "base"

    def json(self, system: str, user: str, schema: dict, model: str, effort: str = "low",
             max_tokens: int = 16000) -> dict:
        raise NotImplementedError

    def text(self, system: str, user: str, model: str, effort: str = "medium", max_tokens: int = 16000) -> str:
        raise NotImplementedError


class AnthropicProvider(Provider):
    name = "anthropic"

    def __init__(self, cfg: dict, fallbacks: bool = True):
        self.cfg = cfg
        import anthropic
        self._anthropic = anthropic
        self.client = anthropic.Anthropic()  # ANTHROPIC_API_KEY, or an `ant auth login` profile
        self.fallbacks = fallbacks

    def create(self, model: str, **kw):
        """messages.create with server-side refusal fallback where the model supports it."""
        guard(self.cfg)
        if self.fallbacks and "haiku" not in model:
            resp = self.client.beta.messages.create(model=model, betas=["server-side-fallback-2026-07-01"],
                                                    fallbacks="default", **kw)
        else:
            resp = self.client.messages.create(model=model, **kw)
        if resp.stop_reason == "refusal":
            raise LLMError(f"model declined the request ({getattr(resp.stop_details, 'category', None)})")
        return resp

    def stream(self, model: str, on_text, **kw):
        """Like create, but streams: on_text(delta) for each text piece; returns the final message.
        A server-side fallback continues on the same stream, so text already passed on stays valid."""
        guard(self.cfg)
        if self.fallbacks and "haiku" not in model:
            ctx = self.client.beta.messages.stream(model=model, betas=["server-side-fallback-2026-07-01"],
                                                   fallbacks="default", **kw)
        else:
            ctx = self.client.messages.stream(model=model, **kw)
        with ctx as s:
            for text in s.text_stream:
                on_text(text)
            resp = s.get_final_message()
        if resp.stop_reason == "refusal":
            raise LLMError(f"model declined the request ({getattr(resp.stop_details, 'category', None)})")
        return resp

    def _call(self, system, user, model, effort, max_tokens, fmt=None):
        output_config = {"effort": effort}
        if fmt:
            output_config["format"] = fmt
        try:
            resp = self.create(
                model, max_tokens=max_tokens,
                system=[{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
                messages=[{"role": "user", "content": user}], output_config=output_config)
        except self._anthropic.APIStatusError as e:
            raise LLMError(f"Anthropic API error {e.status_code}: {e.message}") from e
        except self._anthropic.APIConnectionError as e:
            raise LLMError(f"Anthropic API unreachable: {e}") from e
        if resp.stop_reason == "max_tokens":
            raise LLMError("response hit max_tokens")
        return next((b.text for b in resp.content if b.type == "text"), "")

    def json(self, system, user, schema, model, effort="low", max_tokens=16000):
        txt = self._call(system, user, model, effort, max_tokens, {"type": "json_schema", "schema": schema})
        return json.loads(txt)

    def text(self, system, user, model, effort="medium", max_tokens=16000):
        return self._call(system, user, model, effort, max_tokens)


class OpenAICompatProvider(Provider):
    """Any OpenAI-compatible /chat/completions endpoint (Ollama, LM Studio, vLLM, OpenRouter, OpenAI)."""
    name = "openai"

    def __init__(self, cfg: dict, base_url: str):
        self.cfg = cfg
        if not base_url:
            raise LLMError("llm.base_url is required for provider 'openai' (Ollama: http://localhost:11434/v1)")
        self.base_url = base_url.rstrip("/")
        key = os.environ.get("OPENAI_API_KEY", "")
        self.headers = {"Authorization": f"Bearer {key}"} if key else {}
        # OpenAI deprecated max_tokens (rejected by reasoning models); local servers still expect it.
        self.token_param = "max_completion_tokens" if "api.openai.com" in self.base_url else "max_tokens"

    def complete(self, model: str, messages: list[dict], max_tokens: int = 16000, **extra) -> dict:
        """Raw /chat/completions call; returns choices[0] ({'message', 'finish_reason'})."""
        guard(self.cfg)
        body = {"model": model, self.token_param: max_tokens, "messages": messages, **extra}
        try:
            r = httpx.post(f"{self.base_url}/chat/completions", json=body, headers=self.headers, timeout=600)
            if r.status_code >= 400:
                raise LLMError(f"LLM endpoint error {r.status_code}: {r.text[:300]}")
            choice = r.json()["choices"][0]
        except (httpx.HTTPError, KeyError, IndexError, ValueError) as e:
            raise LLMError(f"LLM endpoint error: {e}") from e
        if choice.get("message", {}).get("refusal"):
            raise LLMError(f"model declined the request: {choice['message']['refusal'][:200]}")
        if choice.get("finish_reason") == "length":
            raise LLMError("response hit the token limit")
        return choice

    def complete_stream(self, model: str, messages: list[dict], on_text, max_tokens: int = 16000, **extra) -> dict:
        """complete() with stream=True: on_text(delta) for each content piece; returns the same choices[0] shape,
        tool calls assembled from their streamed fragments. No retry: a cut-off stream raises LLMError."""
        guard(self.cfg)
        body = {"model": model, self.token_param: max_tokens, "messages": messages, "stream": True, **extra}
        content, refusal, finish, calls = [], [], None, {}
        try:
            with httpx.stream("POST", f"{self.base_url}/chat/completions", json=body, headers=self.headers,
                              timeout=600) as r:
                if r.status_code >= 400:
                    raise LLMError(f"LLM endpoint error {r.status_code}: {r.read().decode(errors='replace')[:300]}")
                for line in r.iter_lines():
                    if not line.startswith("data:"):
                        continue
                    data = line[5:].strip()
                    if data == "[DONE]":
                        break
                    chunk = json.loads(data)
                    if not chunk.get("choices"):
                        continue
                    ch = chunk["choices"][0]
                    finish = ch.get("finish_reason") or finish
                    delta = ch.get("delta") or {}
                    if delta.get("content"):
                        content.append(delta["content"])
                        on_text(delta["content"])
                    if delta.get("refusal"):
                        refusal.append(delta["refusal"])
                    for tc in delta.get("tool_calls") or []:
                        cur = calls.setdefault(tc.get("index", 0),
                                               {"id": "", "type": "function", "function": {"name": "", "arguments": ""}})
                        cur["id"] = tc.get("id") or cur["id"]
                        fn = tc.get("function") or {}
                        cur["function"]["name"] += fn.get("name") or ""
                        cur["function"]["arguments"] += fn.get("arguments") or ""
        except (httpx.HTTPError, KeyError, IndexError, ValueError) as e:
            raise LLMError(f"LLM endpoint error: {e}") from e
        if refusal:
            raise LLMError(f"model declined the request: {''.join(refusal)[:200]}")
        if finish == "length":
            raise LLMError("response hit the token limit")
        msg = {"role": "assistant", "content": "".join(content) or None}
        if calls:
            msg["tool_calls"] = [calls[i] for i in sorted(calls)]
        return {"message": msg, "finish_reason": finish}

    def _call(self, system, user, model, max_tokens, response_format=None):
        extra = {"response_format": response_format} if response_format else {}
        choice = self.complete(model, [{"role": "system", "content": system}, {"role": "user", "content": user}],
                               max_tokens, **extra)
        return choice["message"].get("content") or ""

    def json(self, system, user, schema, model, effort="low", max_tokens=16000):
        fmt = {"type": "json_schema", "json_schema": {"name": "result", "schema": schema, "strict": True}}
        txt = self._call(system, user, model, max_tokens, fmt)
        try:
            return json.loads(txt)
        except json.JSONDecodeError as e:
            raise LLMError(f"model did not return valid JSON: {txt[:200]}") from e

    def text(self, system, user, model, effort="medium", max_tokens=16000):
        return self._call(system, user, model, max_tokens)


def get(cfg: dict) -> Provider:
    guard(cfg)
    c = cfg["llm"]
    if c["provider"] == "anthropic":
        return AnthropicProvider(cfg, fallbacks=bool(c["fallbacks"]))
    if c["provider"] == "openai":
        return OpenAICompatProvider(cfg, c["base_url"])
    raise LLMError(f"unknown llm.provider {c['provider']!r}")
