"""The AI providers the app can switch between, whether each can be used here, and the models each offers with a
cost hint. Listing models is free (no tokens), so it is not logged as usage and ignores the kill switch. Results are
cached for a few minutes per process."""
import os
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlparse

import httpx

from . import config

CACHE_S = 600
_cache: dict[str, tuple[float, dict]] = {}
_lock = threading.Lock()

LABELS = {"anthropic": "Anthropic (Claude)", "openai": "OpenAI", "ollama": "Ollama (local)"}

# Anthropic list prices, USD per million tokens (input, output), longest prefix wins. A snapshot (2026-11) used only
# for the cost hint when [usage.prices] has no entry; the AI usage page keeps using [usage.prices] alone.
ANTHROPIC_PRICES = {
    "claude-fable-5-2": (8, 40), "claude-mythos-5-2": (8, 40), "claude-fable-5-1": (10, 50),
    "claude-mythos-5-1": (10, 50), "claude-fable-5": (10, 50), "claude-opus-5-5": (4, 20), "claude-opus-5": (5, 25),
    "claude-opus-4": (5, 25), "claude-sonnet-5": (2, 10), "claude-sonnet-4": (3, 15), "claude-haiku-5-5": (0.1, 0.5),
    "claude-haiku-4": (1, 5),
}
# OpenAI's list has embeddings, audio and image models too; only chat models can triage or summarize
_OPENAI_CHAT = re.compile(r"^(gpt-|o\d|chatgpt-)")
_OPENAI_SKIP = ("embedding", "tts", "whisper", "dall-e", "image", "audio", "realtime", "transcribe", "moderation",
                "search", "instruct")
_DATED = re.compile(r"-\d{4}-\d{2}-\d{2}$|-\d{8}$")  # snapshot suffix: gpt-5-2025-08-07, claude-x-20250101
_LOW = re.compile(r"haiku|nano|mini|flash|lite|small|tiny|\b[0-9.]+b\b|:[0-9.]+b$")
_HIGH = re.compile(r"opus|fable|mythos|-pro\b|pro$|o\d-pro|gpt-4\.5")


def tier_of(price: tuple[float, float] | None, name: str, provider: str) -> str:
    """low | mid | high by output price per million tokens (<= $2, <= $15, more), else a guess from the name;
    free for models running on your own machine."""
    if provider == "ollama":
        return "free"
    if price:
        out = price[1]
        return "low" if out <= 2 else "mid" if out <= 15 else "high"
    n = name.lower()
    return "low" if _LOW.search(n) else "high" if _HIGH.search(n) else "mid"


def cost(cfg: dict, provider: str, model: str) -> dict:
    """{"tier", "price": [in, out] | None, "source": "config" | "list" | "guess" | "local"} for one model."""
    if provider == "ollama":
        return {"tier": "free", "price": None, "source": "local"}
    prices = cfg["usage"].get("prices") or {}
    # [usage.prices] for this model or its dated snapshot only: a plain prefix would give gpt-5.4-mini gpt-5.4's price
    key = model if model in prices else next((k for k in prices if _DATED.fullmatch(model[len(k):] or "x")
                                              and model.startswith(k)), None)
    p = prices.get(key) if key else None
    if p and "input" in p and "output" in p:
        price, source = (float(p["input"]), float(p["output"])), "config"
    elif provider == "anthropic":
        best = max((k for k in ANTHROPIC_PRICES if model.startswith(k)), key=len, default=None)
        price, source = (ANTHROPIC_PRICES[best] if best else None), ("list" if best else "guess")
    else:
        price, source = None, "guess"
    return {"tier": tier_of(price, model, provider), "price": list(price) if price else None, "source": source}


def _anthropic(cfg: dict) -> dict:
    has_env = bool(os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN"))
    try:
        import anthropic
        client = anthropic.Anthropic(timeout=8, max_retries=0)  # ANTHROPIC_API_KEY, or an `ant auth login` profile
        items = [m for m in client.models.list(limit=100) if getattr(m, "lifecycle", "active") != "retired"]
    except Exception as e:  # noqa: BLE001 - any failure means "can't use it from here"; the message says why
        auth = type(e).__name__ in ("AuthenticationError", "PermissionDeniedError")
        if not has_env and (auth or "credential" in str(e).lower() or "api_key" in str(e).lower()):
            return {"available": False, "reason": "No ANTHROPIC_API_KEY in .env and no `ant auth login` sign-in"}
        if auth:
            return {"available": False, "reason": "ANTHROPIC_API_KEY was rejected by Anthropic"}
        return {"available": True, "models_error": f"Couldn't load the model list: {e}"[:300], "models": []}
    items.sort(key=lambda m: m.created_at, reverse=True)
    return {"available": True, "models": [{"id": m.id, "label": m.display_name} for m in items]}


def _openai_compat(base_url: str, key: str, provider: str) -> dict:
    try:
        r = httpx.get(f"{base_url}/models", headers={"Authorization": f"Bearer {key}"} if key else {},
                      timeout=8 if provider != "ollama" else 3)
    except httpx.HTTPError as e:
        if provider == "ollama":
            return {"available": False, "reason": f"Ollama isn't reachable at {base_url} (set OLLAMA_BASE_URL in "
                                                  ".env; from Docker http://host.docker.internal:11434/v1)"}
        return {"available": True, "models_error": f"Couldn't load the model list: {e}"[:300], "models": []}
    if r.status_code in (401, 403):
        return {"available": False, "reason": "OPENAI_API_KEY was rejected"}
    if r.status_code != 200:
        return {"available": True, "models_error": f"Couldn't load the model list (HTTP {r.status_code})",
                "models": []}
    data = [m for m in (r.json().get("data") or []) if isinstance(m, dict) and m.get("id")]
    ids = {m["id"] for m in data}
    data = [m for m in data if not (_DATED.search(m["id"]) and _DATED.sub("", m["id"]) in ids)]  # alias is enough
    if provider == "openai":
        data = [m for m in data if _OPENAI_CHAT.match(m["id"]) and not any(s in m["id"] for s in _OPENAI_SKIP)]
        data.sort(key=lambda m: m.get("created") or 0, reverse=True)
    else:
        data.sort(key=lambda m: m["id"])
    return {"available": True, "models": [{"id": m["id"], "label": m["id"]} for m in data]}


def _check(cfg: dict, provider: str) -> dict:
    key = os.environ.get("OPENAI_API_KEY", "").strip()
    if provider == "anthropic":
        return _anthropic(cfg)
    if provider == "openai":
        if not key:
            return {"available": False, "reason": "No OPENAI_API_KEY in .env"}
        return _openai_compat(config.OPENAI_URL, key, "openai")
    if provider == "ollama":
        return _openai_compat(config.ollama_url(), "", "ollama")
    url = (cfg["llm"].get("base_url") or "").rstrip("/")  # custom: the file's OpenAI-compatible endpoint
    return _openai_compat(url, key, "custom")


def status(cfg: dict, provider: str, refresh: bool = False) -> dict:
    """{"available", "reason"?, "models": [...], "models_error"?} for one provider, cached for CACHE_S."""
    ck = provider if provider != "custom" else f"custom:{cfg['llm'].get('base_url')}"
    with _lock:
        hit = _cache.get(ck)
    if hit and not refresh and time.time() - hit[0] < CACHE_S:
        return hit[1]
    s = _check(cfg, provider)
    with _lock:
        _cache[ck] = (time.time(), s)
    return s


def _suggest(models: list[dict], cfg_file: dict, provider: str) -> dict:
    """Defaults when switching to a provider: config.toml's own model where it uses this provider and the model is
    offered, else the newest cheap model for triage and the newest mid model for summaries and chat."""
    if not models:
        return {}
    by = lambda t: next((m["id"] for m in models if m["cost"]["tier"] == t), None)  # noqa: E731 - newest first
    cheap = by("low") or by("free") or models[0]["id"]
    main = by("mid") or by("high") or models[0]["id"]
    out = {"llm.triage_model": cheap, "llm.summary_model": main, "llm.chat_model": main, "llm.help_model": ""}
    if config.provider_preset(cfg_file) == provider:
        ids = {m["id"] for m in models}
        for k in out:
            own = cfg_file["llm"].get(k.split(".")[1]) or ""
            if own in ids:
                out[k] = own
    return out


def overview(cfg_file: dict, cfg: dict, refresh: bool = False) -> dict:
    """Every provider choice with availability, models (with cost) and suggested models; current = the one in effect.
    "custom" is listed only when config.toml itself points at another OpenAI-compatible endpoint."""
    ids = list(config.PROVIDERS) + (["custom"] if config.provider_preset(cfg_file) == "custom" else [])
    with ThreadPoolExecutor(len(ids)) as ex:
        results = dict(zip(ids, ex.map(lambda p: status(cfg_file, p, refresh), ids)))
    out = []
    for p in ids:
        s = results[p]
        models = [{**m, "cost": cost(cfg, p, m["id"])} for m in s.get("models", [])]
        label = LABELS.get(p) or f"OpenAI-compatible ({urlparse(cfg_file['llm'].get('base_url') or '').netloc})"
        out.append({"id": p, "label": label, "available": s["available"], "reason": s.get("reason"),
                    "models": models, "models_error": s.get("models_error"), "suggested": _suggest(models, cfg_file, p)})
    return {"current": config.provider_preset(cfg), "providers": out}
