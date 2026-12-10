"""LLM call log: every model request with its origin, tokens, cost, prompt and response (Settings -> AI usage).

Two kinds of data, kept differently:
  llm_calls        one small row per call (time, origin, provider, model, tokens, status). Kept forever (~200 bytes).
  llm_texts        prompt/response text, zlib-compressed and stored once per distinct content (sha256 key).
  llm_call_parts   which texts a call sent and received, in order.

A chat request resends the whole conversation every time, so its system prompt, tool list and earlier messages are
the same texts as in the previous call: they are referenced again, not stored again.
Text is pruned by age ([usage] keep_text_days) and total size (max_text_mb, oldest first); call rows and their
token counts survive pruning, so stats and costs stay complete.

Origin comes from tag(): a context manager the call sites wrap around model requests (feature, ref) and that job
runners / the CLI wrap around whole jobs (trigger, job). Cost is not stored: it is computed from [usage.prices] when
read, so fixing a price corrects history too."""
import hashlib
import json
import logging
import sqlite3
import threading
import time
import zlib
from contextlib import closing, contextmanager
from contextvars import ContextVar
from datetime import datetime, timedelta, timezone

from .config import db_path

log = logging.getLogger(__name__)

_origin: ContextVar[dict] = ContextVar("llm_origin", default={})
PRUNE_EVERY_S = 3600
_last_prune = 0.0
_prune_lock = threading.Lock()


# ── origin ──

@contextmanager
def tag(**kw):
    """Add origin fields (feature, ref, trigger, job) for model calls made inside the block."""
    token = _origin.set({**_origin.get(), **{k: v for k, v in kw.items() if v is not None}})
    try:
        yield
    finally:
        _origin.reset(token)


def set_base(**kw):
    """Origin for the rest of this thread/process (the CLI: trigger=cli, job=<command>)."""
    _origin.set({**_origin.get(), **kw})


def current() -> dict:
    """The origin in effect here (copy it into a new thread: threads start with an empty context)."""
    return dict(_origin.get())


# ── recording ──

def _jsonable(o):
    if hasattr(o, "model_dump"):  # anthropic SDK objects (content blocks)
        return o.model_dump(exclude_none=True)
    return str(o)


def _dump(o) -> str:
    return json.dumps(o, default=_jsonable, ensure_ascii=False, sort_keys=True)


def _put_text(c, text: str) -> str:
    h = hashlib.sha256(text.encode()).hexdigest()
    c.execute("INSERT OR IGNORE INTO llm_texts(hash, data, size) VALUES(?, ?, ?)",
              (h, zlib.compress(text.encode(), 6), len(text.encode())))
    return h


def record(cfg: dict, *, provider: str, model: str, started: float, parts: list[tuple[str, object]],
           response=None, tokens: dict | None = None, error: str | None = None, params: dict | None = None):
    """Store one call. parts: [(role, content)] as sent (system, tools, each message); response: what came back.
    Never raises: a logging failure must not break the model call."""
    o = current()
    t = tokens or {}
    try:
        with closing(sqlite3.connect(db_path(cfg), timeout=30)) as c:
            cur = c.execute(
                """INSERT INTO llm_calls(created_at, duration_ms, feature, ref, trigger, job, provider, model,
                   input_tokens, output_tokens, cache_read_tokens, cache_write_tokens, reasoning_tokens, status,
                   error, params) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (datetime.now(timezone.utc).isoformat(timespec="seconds"), int((time.time() - started) * 1000),
                 o.get("feature", "other"), str(o.get("ref", ""))[:500], o.get("trigger", "ui"), o.get("job", ""),
                 provider, model, t.get("input", 0), t.get("output", 0), t.get("cache_read", 0),
                 t.get("cache_write", 0), t.get("reasoning", 0), "error" if error else "ok",
                 (error or "")[:2000] or None, _dump(params or {})))
            cid = cur.lastrowid
            seq = 0
            for role, content in parts + ([("response", response)] if response is not None else []):
                c.execute("INSERT INTO llm_call_parts(call_id, seq, role, hash) VALUES(?, ?, ?, ?)",
                          (cid, seq, role, _put_text(c, _dump(content))))
                seq += 1
            c.commit()
    except Exception:  # noqa: BLE001
        log.warning("could not log LLM call", exc_info=True)
        return
    maybe_prune(cfg)


# ── pruning ──

def maybe_prune(cfg: dict):
    global _last_prune
    with _prune_lock:
        if time.time() - _last_prune < PRUNE_EVERY_S:
            return
        _last_prune = time.time()
    try:
        with closing(sqlite3.connect(db_path(cfg), timeout=30)) as c:
            prune(c, cfg)
    except Exception:  # noqa: BLE001
        log.warning("LLM log prune failed", exc_info=True)


def _drop_orphans(c) -> int:
    n = c.execute("DELETE FROM llm_texts WHERE hash NOT IN (SELECT hash FROM llm_call_parts)").rowcount
    c.commit()
    return n


def text_bytes(c) -> int:
    return c.execute("SELECT coalesce(sum(length(data)), 0) FROM llm_texts").fetchone()[0]


def prune(c, cfg: dict, before: str | None = None) -> dict:
    """Drop prompt/response text of calls older than keep_text_days (or `before`, an ISO date), then of the oldest
    calls until the text fits in max_text_mb. Call rows (stats) stay."""
    u = cfg["usage"]
    cutoff = before or (datetime.now(timezone.utc) - timedelta(days=float(u["keep_text_days"]))).isoformat()
    old = "SELECT id FROM llm_calls WHERE created_at < ?"
    calls = c.execute(f"SELECT count(DISTINCT call_id) FROM llm_call_parts WHERE call_id IN ({old})",
                      (cutoff,)).fetchone()[0]
    c.execute(f"DELETE FROM llm_call_parts WHERE call_id IN ({old})", (cutoff,))
    texts = _drop_orphans(c)
    limit = float(u["max_text_mb"]) * 1024 * 1024
    while text_bytes(c) > limit:
        # about 1% of the logged calls per round: fine-grained enough, without one query per call on a big log
        step = max(1, c.execute("SELECT count(DISTINCT call_id) FROM llm_call_parts").fetchone()[0] // 100)
        ids = [r[0] for r in c.execute("SELECT DISTINCT call_id FROM llm_call_parts ORDER BY call_id LIMIT ?",
                                       (step,))]
        if not ids:
            break
        c.execute(f"DELETE FROM llm_call_parts WHERE call_id IN ({','.join('?' * len(ids))})", ids)
        calls += len(ids)
        texts += _drop_orphans(c)
    return {"calls_text_dropped": calls, "texts_deleted": texts, "text_mb": round(text_bytes(c) / 1048576, 1)}


def clear(c) -> dict:
    n = c.execute("DELETE FROM llm_calls").rowcount
    c.execute("DELETE FROM llm_call_parts")
    c.execute("DELETE FROM llm_texts")
    c.commit()
    c.execute("VACUUM")
    return {"calls_deleted": n}


# ── cost ──

def price_for(cfg: dict, model: str) -> dict | None:
    """[usage.prices] entry for a model: exact name, else the longest configured prefix (dated model ids)."""
    prices = cfg["usage"].get("prices") or {}
    if model in prices:
        return prices[model]
    best = max((k for k in prices if model.startswith(k)), key=len, default=None)
    return prices[best] if best else None


def cost(cfg: dict, model: str, t: dict) -> float | None:
    """USD for these token counts, or None when the model has no price. Prices are per million tokens."""
    p = price_for(cfg, model)
    if not p:
        return None
    inp = float(p.get("input", 0))
    return (t.get("input_tokens", 0) * inp + t.get("output_tokens", 0) * float(p.get("output", 0))
            + t.get("cache_read_tokens", 0) * float(p.get("cache_read", inp))
            + t.get("cache_write_tokens", 0) * float(p.get("cache_write", inp))) / 1e6


def spent_today(c, cfg: dict) -> float | None:
    """Estimated USD spent since local midnight, for the daily limit. A model without a price counts at the dearest
    configured price, so the estimate errs high; None when no model has a price (nothing to estimate with)."""
    prices = cfg["usage"].get("prices") or {}
    if not prices:
        return None
    worst = {k: max(float(p.get(k, p.get("input", 0))) for p in prices.values())
             for k in ("input", "output", "cache_read", "cache_write")}
    total = 0.0
    for r in c.execute(f"""SELECT model, {_SUMS} FROM llm_calls WHERE created_at >= ? GROUP BY model""",
                       (_local_midnight_utc(),)):
        r = dict(r)
        c_ = cost(cfg, r["model"], r)
        if c_ is None:
            c_ = sum(r[f"{k}_tokens"] * worst[k] for k in worst) / 1e6
        total += c_
    return total


# ── reading ──

def decode(data: bytes) -> str:
    return zlib.decompress(data).decode()


TOKEN_COLS = ("input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens", "reasoning_tokens")
_SUMS = ", ".join(f"coalesce(sum({c}), 0) {c}" for c in TOKEN_COLS)


def _local_midnight_utc(days_back: int = 0) -> str:
    d = datetime.now().astimezone().replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=days_back)
    return d.astimezone(timezone.utc).isoformat(timespec="seconds")


def _total(cfg: dict, rows) -> dict:
    """Sum rows grouped by model (each with calls, errors and token columns) into one total with cost."""
    out = {"calls": 0, "errors": 0, **{c: 0 for c in TOKEN_COLS}, "cost": 0.0, "unpriced_calls": 0}
    for r in rows:
        r = dict(r)
        for k in ("calls", "errors", *TOKEN_COLS):
            out[k] += r[k]
        c = cost(cfg, r["model"], r)
        if c is None:
            out["unpriced_calls"] += r["calls"]
        else:
            out["cost"] += c
    return out


def stats(c, cfg: dict, days: int = 30) -> dict:
    """Totals (today, 7 / 30 days, all time), breakdown by feature x model and per day for the last `days` days."""
    def by_model(since: str | None):
        where, args = ("WHERE created_at >= ?", (since,)) if since else ("", ())
        return c.execute(f"""SELECT model, count(*) calls, sum(status='error') errors, {_SUMS}
                             FROM llm_calls {where} GROUP BY model""", args).fetchall()

    since = _local_midnight_utc(days - 1)
    totals = {"today": _total(cfg, by_model(_local_midnight_utc())), "d7": _total(cfg, by_model(_local_midnight_utc(6))),
              "d30": _total(cfg, by_model(_local_midnight_utc(29))), "all": _total(cfg, by_model(None))}
    breakdown = []
    for r in c.execute(f"""SELECT feature, provider, model, count(*) calls, sum(status='error') errors,
                           avg(duration_ms) avg_ms, {_SUMS} FROM llm_calls WHERE created_at >= ?
                           GROUP BY feature, provider, model ORDER BY calls DESC""", (since,)):
        r = dict(r)
        r["cost"] = cost(cfg, r["model"], r)
        breakdown.append(r)
    daily: dict[str, list] = {}
    # day in server local time; SQLite's 'localtime' modifier uses the same zone as the process
    for r in c.execute(f"""SELECT date(created_at, 'localtime') day, model, count(*) calls,
                           sum(status='error') errors, {_SUMS} FROM llm_calls WHERE created_at >= ?
                           GROUP BY day, model""", (since,)):
        daily.setdefault(r["day"], []).append(r)
    models = [r[0] for r in c.execute("SELECT DISTINCT model FROM llm_calls")]
    u = cfg["usage"]
    return {
        "days": days, "totals": totals, "breakdown": breakdown,
        "daily": [{"day": d, **_total(cfg, rs)} for d, rs in sorted(daily.items(), reverse=True)],
        "unpriced_models": sorted(m for m in models if not price_for(cfg, m)),
        "filters": {
            "features": [r[0] for r in c.execute("SELECT DISTINCT feature FROM llm_calls ORDER BY 1")],
            "models": sorted(models),
            "triggers": [r[0] for r in c.execute("SELECT DISTINCT trigger FROM llm_calls ORDER BY 1")],
        },
        "storage": {"calls": c.execute("SELECT count(*) FROM llm_calls").fetchone()[0],
                    "calls_with_text": c.execute("SELECT count(DISTINCT call_id) FROM llm_call_parts").fetchone()[0],
                    "text_mb": round(text_bytes(c) / 1048576, 2),
                    "text_raw_mb": round(c.execute("SELECT coalesce(sum(size), 0) FROM llm_texts").fetchone()[0]
                                         / 1048576, 2),
                    "keep_text_days": u["keep_text_days"], "max_text_mb": u["max_text_mb"]},
    }


def calls(c, cfg: dict, feature: str = "", model: str = "", status: str = "", trigger: str = "", ref: str = "",
          since: str = "", until: str = "", before: int | None = None, limit: int = 50) -> dict:
    """Newest first; page with before=<last id>. since/until are YYYY-MM-DD (local days)."""
    where, args = [], []
    for col, v in (("feature", feature), ("model", model), ("status", status), ("trigger", trigger)):
        if v:
            where.append(f"{col}=?")
            args.append(v)
    if ref:
        where.append("ref LIKE ?")
        args.append(f"%{ref}%")
    if since:
        where.append("date(created_at, 'localtime') >= ?")
        args.append(since)
    if until:
        where.append("date(created_at, 'localtime') <= ?")
        args.append(until)
    if before:
        where.append("id < ?")
        args.append(before)
    sql = (f"""SELECT id, created_at, duration_ms, feature, ref, trigger, job, provider, model, status, error,
               {', '.join(TOKEN_COLS)}, EXISTS(SELECT 1 FROM llm_call_parts p WHERE p.call_id=llm_calls.id) has_text
               FROM llm_calls {'WHERE ' + ' AND '.join(where) if where else ''} ORDER BY id DESC LIMIT ?""")
    limit = max(1, min(200, int(limit)))
    out = []
    for r in c.execute(sql, [*args, limit + 1]):
        r = dict(r)
        r["cost"] = cost(cfg, r["model"], r)
        r["has_text"] = bool(r["has_text"])
        out.append(r)
    more = len(out) > limit
    return {"calls": out[:limit], "more": more}


def call(c, cfg: dict, call_id: int) -> dict | None:
    r = c.execute("SELECT * FROM llm_calls WHERE id=?", (call_id,)).fetchone()
    if r is None:
        return None
    r = dict(r)
    r["params"] = json.loads(r["params"] or "{}")
    r["cost"] = cost(cfg, r["model"], r)
    r["price"] = price_for(cfg, r["model"])
    parts = []
    for p in c.execute("""SELECT p.role, t.data, t.size FROM llm_call_parts p JOIN llm_texts t ON t.hash=p.hash
                          WHERE p.call_id=? ORDER BY p.seq""", (call_id,)):
        text = decode(p["data"])
        try:
            content = json.loads(text)
        except ValueError:
            content = text
        parts.append({"role": p["role"], "content": content, "size": p["size"]})
    r["parts"] = parts
    r["has_text"] = bool(parts)
    return r
