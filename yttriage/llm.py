"""Pluggable LLM providers. The LLM only ever receives text the app gives it; it gets no credentials and
no network access. Tool use (chat) is limited to the functions in tools.py."""
import json
import logging
import os
import sqlite3
from contextlib import closing

import time

import httpx

from . import config, usage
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
    """Raise LLMDisabled unless AI is switched on and today's spending is under the daily limit. Called before every
    model request and every tool call."""
    if not ai_enabled(cfg):
        raise LLMDisabled("AI is switched off (kill switch)" + (f", forced by {FORCE_OFF_ENV}" if ai_forced_off() else ""))
    over = over_daily_limit(cfg)
    if over:
        raise LLMDisabled(f"daily AI spending limit reached: about ${over[0]:.2f} of ${over[1]:.2f} today. "
                          "AI resumes after midnight, or raise the limit in Settings → Configure")


def over_daily_limit(cfg: dict) -> tuple[float, float] | None:
    """(spent, limit) once today's estimated cost reached [llm] daily_limit_usd; None under it, or with no limit.
    Fails open (unlike the kill switch): an unreadable log must not stop AI that is switched on."""
    limit = float(cfg["llm"].get("daily_limit_usd") or 0)
    if limit <= 0:
        return None
    try:
        with closing(sqlite3.connect(f"file:{db_path(cfg)}?mode=ro", uri=True, timeout=5)) as c:
            c.row_factory = sqlite3.Row
            spent = usage.spent_today(c, cfg)
    except Exception:  # noqa: BLE001
        log.warning("could not read today's AI spending; daily limit not checked", exc_info=True)
        return None
    return (spent, limit) if spent is not None and spent >= limit else None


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
        t0 = time.time()
        try:
            if self.fallbacks and "haiku" not in model:
                resp = self.client.beta.messages.create(model=model, betas=["server-side-fallback-2026-07-01"],
                                                        fallbacks="default", **kw)
            else:
                resp = self.client.messages.create(model=model, **kw)
        except Exception as e:
            self._log(model, kw, t0, error=e)
            raise
        self._log(model, kw, t0, resp=resp)
        if resp.stop_reason == "refusal":
            raise LLMError(f"model declined the request ({getattr(resp.stop_details, 'category', None)})")
        return resp

    def stream(self, model: str, on_text, **kw):
        """Like create, but streams: on_text(delta) for each text piece; returns the final message.
        A server-side fallback continues on the same stream, so text already passed on stays valid."""
        guard(self.cfg)
        t0 = time.time()
        try:
            if self.fallbacks and "haiku" not in model:
                ctx = self.client.beta.messages.stream(model=model, betas=["server-side-fallback-2026-07-01"],
                                                       fallbacks="default", **kw)
            else:
                ctx = self.client.messages.stream(model=model, **kw)
            with ctx as s:
                for text in s.text_stream:
                    on_text(text)
                resp = s.get_final_message()
        except Exception as e:
            self._log(model, kw, t0, error=e)
            raise
        self._log(model, kw, t0, resp=resp)
        if resp.stop_reason == "refusal":
            raise LLMError(f"model declined the request ({getattr(resp.stop_details, 'category', None)})")
        return resp

    def _log(self, model: str, kw: dict, t0: float, resp=None, error: Exception | None = None):
        parts = [("system", b.get("text", b) if isinstance(b, dict) else b) for b in
                 (kw["system"] if isinstance(kw.get("system"), list) else [kw["system"]] if kw.get("system") else [])]
        if kw.get("tools"):
            parts.append(("tools", kw["tools"]))
        parts += [(m["role"], m["content"]) for m in kw.get("messages", [])]
        params = {k: v for k, v in kw.items() if k not in ("system", "tools", "messages")}
        oc = params.get("output_config") or {}
        if "format" in oc:  # the JSON schema: a deduplicated text part, not part of the permanent call row
            parts.append(("format", oc["format"]))
            params["output_config"] = {k: v for k, v in oc.items() if k != "format"}
        if resp is None:
            usage.record(self.cfg, provider=self.name, model=model, started=t0, parts=parts, params=params,
                         error=f"{type(error).__name__}: {error}")
            return
        u = resp.usage
        tokens = {"input": u.input_tokens or 0, "output": u.output_tokens or 0,
                  "cache_read": getattr(u, "cache_read_input_tokens", 0) or 0,
                  "cache_write": getattr(u, "cache_creation_input_tokens", 0) or 0}
        params["stop_reason"] = resp.stop_reason
        usage.record(self.cfg, provider=self.name, model=resp.model or model, started=t0, parts=parts, params=params,
                     response=resp.content, tokens=tokens,
                     error="model declined the request" if resp.stop_reason == "refusal" else None)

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


# What a model refused, per (base_url, model), for the life of the process: providers are created per request.
_NO_EFFORT: set[tuple[str, str]] = set()                 # takes no reasoning effort (non-reasoning models)
_NO_REASONING_WITH_TOOLS: set[tuple[str, str]] = set()   # refuses tools on /chat/completions while reasoning


def _error_param(text: str) -> tuple[str, str]:
    """(error.param, error.message) of an OpenAI-style error body; empty strings when it isn't one."""
    try:
        e = json.loads(text).get("error") or {}
        return str(e.get("param") or ""), str(e.get("message") or "")
    except (ValueError, AttributeError):
        return "", ""


class OpenAICompatProvider(Provider):
    """Any OpenAI-compatible /chat/completions endpoint (Ollama, LM Studio, vLLM, OpenRouter, OpenAI)."""
    name = "openai"

    def __init__(self, cfg: dict, base_url: str):
        self.cfg = cfg
        if not base_url:
            raise LLMError("llm.base_url is required for provider 'openai' (Ollama: http://localhost:11434/v1)")
        self.base_url = base_url.rstrip("/")
        # Ollama needs no key: never send the OpenAI key to it
        key = "" if cfg.get("llm", {}).get("provider") == "ollama" else os.environ.get("OPENAI_API_KEY", "")
        self.headers = {"Authorization": f"Bearer {key}"} if key else {}
        # OpenAI deprecated max_tokens (rejected by reasoning models); local servers still expect it.
        self.token_param = "max_completion_tokens" if "api.openai.com" in self.base_url else "max_tokens"
        # token counts on streamed replies must be asked for; only sent where the field is known to be accepted
        self.stream_usage = any(h in self.base_url for h in ("api.openai.com", "openrouter.ai"))
        # OpenAI itself (not a compatible server): takes reasoning effort, and chat goes through /v1/responses
        self.native = "api.openai.com" in self.base_url

    def _body(self, model: str, messages: list[dict], max_tokens: int, extra: dict, effort: str | None) -> dict:
        body = {"model": model, self.token_param: max_tokens, "messages": messages, **extra}
        key = (self.base_url, model)
        if extra.get("tools") and key in _NO_REASONING_WITH_TOOLS:
            body["reasoning_effort"] = "none"
        elif effort and self.native and key not in _NO_EFFORT:
            body["reasoning_effort"] = effort
        if self.native:
            body["prompt_cache_key"] = cache_key()
        return body

    def _retry_without(self, body: dict, status: int, text: str) -> bool:
        """After a 400 about reasoning_effort: remember what the model refused and return True to send it again.
        Either it takes no effort setting (non-reasoning models), or it refuses function tools on /chat/completions
        while reasoning (newer OpenAI models, seen through compatible proxies): then reasoning goes off for tools."""
        if status != 400:
            return False
        param, msg = _error_param(text)
        if param != "reasoning_effort":
            return False
        key = (self.base_url, body["model"])
        if "reasoning_effort" not in body:
            if body.get("tools") and "'none'" in msg and key not in _NO_REASONING_WITH_TOOLS:
                _NO_REASONING_WITH_TOOLS.add(key)
                return True
            return False
        if body["reasoning_effort"] != "none" and key not in _NO_EFFORT:
            _NO_EFFORT.add(key)
            return True
        return False

    def complete(self, model: str, messages: list[dict], max_tokens: int = 16000, effort: str | None = None,
                 **extra) -> dict:
        """Raw /chat/completions call; returns choices[0] ({'message', 'finish_reason'}). effort: reasoning effort,
        sent to OpenAI only."""
        guard(self.cfg)
        body = self._body(model, messages, max_tokens, extra, effort)
        t0 = time.time()
        try:
            r = httpx.post(f"{self.base_url}/chat/completions", json=body, headers=self.headers, timeout=600)
            if self._retry_without(body, r.status_code, r.text):
                return self.complete(model, messages, max_tokens, effort, **extra)
            if r.status_code >= 400:
                raise LLMError(f"LLM endpoint error {r.status_code}: {r.text[:300]}")
            data = r.json()
            choice = data["choices"][0]
        except (httpx.HTTPError, KeyError, IndexError, ValueError) as e:
            self._log(body, t0, error=e)
            raise LLMError(f"LLM endpoint error: {e}") from e
        except LLMError as e:
            self._log(body, t0, error=e)
            raise
        self._log(body, t0, choice=choice, usage_=data.get("usage"), model=data.get("model"))
        if choice.get("message", {}).get("refusal"):
            raise LLMError(f"model declined the request: {choice['message']['refusal'][:200]}")
        if choice.get("finish_reason") == "length":
            raise LLMError("response hit the token limit")
        return choice

    def complete_stream(self, model: str, messages: list[dict], on_text, max_tokens: int = 16000, **extra) -> dict:
        """complete() with stream=True: on_text(delta) for each content piece; returns the same choices[0] shape,
        tool calls assembled from their streamed fragments. No retry: a cut-off stream raises LLMError."""
        guard(self.cfg)
        body = self._body(model, messages, max_tokens, {"stream": True, **extra}, None)
        if self.stream_usage:
            body["stream_options"] = {"include_usage": True}
        content, refusal, finish, calls = [], [], None, {}
        usage_, answered_by = None, None
        t0 = time.time()
        try:
            with httpx.stream("POST", f"{self.base_url}/chat/completions", json=body, headers=self.headers,
                              timeout=600) as r:
                if r.status_code >= 400:
                    err = r.read().decode(errors="replace")
                    if self._retry_without(body, r.status_code, err):
                        return self.complete_stream(model, messages, on_text, max_tokens, **extra)
                    raise LLMError(f"LLM endpoint error {r.status_code}: {err[:300]}")
                for line in r.iter_lines():
                    if not line.startswith("data:"):
                        continue
                    data = line[5:].strip()
                    if data == "[DONE]":
                        break
                    chunk = json.loads(data)
                    usage_ = chunk.get("usage") or usage_
                    answered_by = chunk.get("model") or answered_by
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
            self._log(body, t0, error=e, usage_=usage_)
            raise LLMError(f"LLM endpoint error: {e}") from e
        except LLMError as e:
            self._log(body, t0, error=e)
            raise
        msg = {"role": "assistant", "content": "".join(content) or None}
        if refusal:
            msg["refusal"] = "".join(refusal)
        if calls:
            msg["tool_calls"] = [calls[i] for i in sorted(calls)]
        choice = {"message": msg, "finish_reason": finish}
        self._log(body, t0, choice=choice, usage_=usage_, model=answered_by)
        if refusal:
            raise LLMError(f"model declined the request: {''.join(refusal)[:200]}")
        if finish == "length":
            raise LLMError("response hit the token limit")
        return choice

    def respond(self, model: str, instructions: str, items: list[dict], tools: list[dict], effort: str | None,
                on_text=None, max_tokens: int = 16000) -> dict:
        """One streamed step on OpenAI's /v1/responses: the API that allows reasoning together with function tools.
        Stateless (store=false): items carry the whole conversation, and the reasoning comes back encrypted so the
        next step can continue from it. on_text(delta) for each text piece. Returns {'output': items to send back,
        'text', 'calls': function_call items}."""
        guard(self.cfg)
        key = (self.base_url, model)
        body = {"model": model, "instructions": instructions, "input": items, "tools": tools,
                "max_output_tokens": max_tokens, "stream": True, "store": False, "prompt_cache_key": cache_key()}
        if effort and key not in _NO_EFFORT:
            body["reasoning"] = {"effort": effort}
            body["include"] = ["reasoning.encrypted_content"]
        resp, done, t0 = None, [], time.time()
        try:
            with httpx.stream("POST", f"{self.base_url}/responses", json=body, headers=self.headers,
                              timeout=600) as r:
                if r.status_code >= 400:
                    err = r.read().decode(errors="replace")
                    if r.status_code == 400 and "reasoning" in body and _error_param(err)[0].startswith("reasoning"):
                        _NO_EFFORT.add(key)  # not a reasoning model: ask again without the setting
                        return self.respond(model, instructions, items, tools, effort, on_text, max_tokens)
                    raise LLMError(f"LLM endpoint error {r.status_code}: {err[:300]}")
                for line in r.iter_lines():
                    if not line.startswith("data:"):
                        continue
                    ev = json.loads(line[5:].strip())
                    t = ev.get("type", "")
                    if t == "response.output_text.delta" and on_text:
                        on_text(ev.get("delta") or "")
                    elif t == "response.output_item.done":
                        done.append(ev["item"])
                    elif t in ("response.completed", "response.incomplete", "response.failed"):
                        resp = ev["response"]
                    elif t == "error":
                        raise LLMError(f"LLM endpoint error: {ev.get('message') or ev}")
        except (httpx.HTTPError, KeyError, ValueError) as e:
            self._log_response(body, t0, resp, error=e)
            raise LLMError(f"LLM endpoint error: {e}") from e
        except LLMError as e:
            self._log_response(body, t0, resp, error=e)
            raise
        if resp is None:
            e = LLMError("LLM endpoint error: the stream ended without a response")
            self._log_response(body, t0, None, error=e)
            raise e
        output = resp.get("output") or done
        parts = [p for it in output if it.get("type") == "message" for p in it.get("content") or []]
        text = "".join(p.get("text") or "" for p in parts if p.get("type") == "output_text")
        refusal = "".join(p.get("refusal") or "" for p in parts if p.get("type") == "refusal")
        error = None
        if resp.get("status") == "failed":
            error = LLMError(f"LLM endpoint error: {(resp.get('error') or {}).get('message') or 'response failed'}")
        elif resp.get("status") == "incomplete":
            reason = (resp.get("incomplete_details") or {}).get("reason")
            error = LLMError("response hit the token limit" if reason == "max_output_tokens"
                             else f"response incomplete: {reason}")
        elif refusal:
            error = LLMError(f"model declined the request: {refusal[:200]}")
        self._log_response(body, t0, resp, error=error)
        if error:
            raise error
        # sent back as input next step; ids of messages and calls refer to stored items, which store=false has none of
        back = [{k: v for k, v in it.items() if not (k == "id" and it.get("type") in ("message", "function_call"))}
                for it in output]
        return {"output": back, "text": text,
                "calls": [it for it in output if it.get("type") == "function_call"]}

    def _log_response(self, body: dict, t0: float, resp: dict | None, error: Exception | None = None):
        parts = [("tools", body["tools"])] if body.get("tools") else []
        parts.append(("system", body["instructions"]))
        for it in body["input"]:
            if it.get("type") == "reasoning":
                continue  # encrypted: unreadable and large
            role = it.get("role") or it.get("type", "item")
            parts.append((role, it.get("content") if set(it) <= {"role", "content"} else it))
        u = (resp or {}).get("usage") or {}
        cached = (u.get("input_tokens_details") or {}).get("cached_tokens") or 0
        tokens = {"input": max(0, (u.get("input_tokens") or 0) - cached), "output": u.get("output_tokens") or 0,
                  "cache_read": cached,
                  "reasoning": (u.get("output_tokens_details") or {}).get("reasoning_tokens") or 0}
        params = {k: v for k, v in body.items() if k not in ("input", "tools", "model", "instructions", "include")}
        if resp is not None:
            params["status"] = resp.get("status")
            if not u:
                params["usage_reported"] = False
        out = [it for it in (resp or {}).get("output") or [] if it.get("type") != "reasoning"]
        usage.record(self.cfg, provider=self.name, model=(resp or {}).get("model") or body["model"], started=t0,
                     parts=parts, params=params, response=out if resp is not None else None, tokens=tokens,
                     error=None if error is None else str(error))

    def _log(self, body: dict, t0: float, choice: dict | None = None, usage_: dict | None = None,
             model: str | None = None, error: Exception | None = None):
        parts = []
        if body.get("tools"):
            parts.append(("tools", body["tools"]))
        for m in body["messages"]:
            rest = {k: v for k, v in m.items() if k not in ("role", "content")}
            parts.append((m["role"], {"content": m.get("content"), **rest} if rest else m.get("content")))
        params = {k: v for k, v in body.items() if k not in ("messages", "tools", "model", "response_format")}
        if body.get("response_format"):  # the JSON schema: a deduplicated text part, not in the call row
            parts.append(("format", body["response_format"]))
        u = usage_ or {}
        cached = (u.get("prompt_tokens_details") or {}).get("cached_tokens") or 0
        tokens = {"input": max(0, (u.get("prompt_tokens") or 0) - cached), "output": u.get("completion_tokens") or 0,
                  "cache_read": cached,
                  "reasoning": (u.get("completion_tokens_details") or {}).get("reasoning_tokens") or 0}
        if not usage_ and choice is not None:
            params["usage_reported"] = False
        if choice is not None:
            params["finish_reason"] = choice.get("finish_reason")
        msg = (choice or {}).get("message", {})
        if error is None and msg.get("refusal"):
            error = "model declined the request"
        elif error is None and (choice or {}).get("finish_reason") == "length":
            error = "response hit the token limit"
        usage.record(self.cfg, provider=self.name, model=model or body["model"], started=t0, parts=parts,
                     params=params, response=msg if choice is not None else None, tokens=tokens,
                     error=None if error is None else str(error) if isinstance(error, str)
                     else f"{type(error).__name__}: {error}")

    def _call(self, system, user, model, max_tokens, effort, response_format=None):
        extra = {"response_format": response_format} if response_format else {}
        choice = self.complete(model, [{"role": "system", "content": system}, {"role": "user", "content": user}],
                               max_tokens, effort, **extra)
        return choice["message"].get("content") or ""

    def json(self, system, user, schema, model, effort="low", max_tokens=16000):
        fmt = {"type": "json_schema", "json_schema": {"name": "result", "schema": schema, "strict": True}}
        txt = self._call(system, user, model, max_tokens, effort, fmt)
        try:
            return json.loads(txt)
        except json.JSONDecodeError as e:
            raise LLMError(f"model did not return valid JSON: {txt[:200]}") from e

    def text(self, system, user, model, effort="medium", max_tokens=16000):
        return self._call(system, user, model, max_tokens, effort)


def cache_key() -> str:
    """OpenAI prompt_cache_key: one per feature (triage, chat, ...), so requests that share a long prompt start are
    routed to the same cache. Only a routing hint: it never changes the answer."""
    return "yttriage-" + str(usage.current().get("feature") or "other")


def get(cfg: dict) -> Provider:
    guard(cfg)
    c = cfg["llm"]
    if c["provider"] == "anthropic":
        return AnthropicProvider(cfg, fallbacks=bool(c["fallbacks"]))
    if c["provider"] == "openai":
        return OpenAICompatProvider(cfg, c["base_url"] or config.OPENAI_URL)
    if c["provider"] == "ollama":  # Ollama's OpenAI-compatible endpoint, no key
        return OpenAICompatProvider(cfg, c["base_url"] or config.ollama_url())
    raise LLMError(f"unknown llm.provider {c['provider']!r}")
