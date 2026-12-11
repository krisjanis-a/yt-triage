"""Background jobs (one thread each, one at a time per key) and the scheduled poll cycle."""
import logging
import re
import threading
import time
import traceback
from datetime import datetime, timedelta, timezone

from . import core, db, embed, llm, triage, usage
from .config import db_path, load_config

log = logging.getLogger(__name__)
_lock = threading.Lock()
JOBS: dict[str, dict] = {}   # key -> {label, state: running|done|error, progress, result, error, started}


def conn():
    return db.connect(db_path(load_config()))


def start(key: str, label: str, fn, *args) -> bool:
    """Run fn(conn, cfg, progress, *args) in a thread unless a job with this key is running."""
    with _lock:
        if JOBS.get(key, {}).get("state") == "running":
            return False
        job = JOBS[key] = {"label": label, "state": "running", "progress": "", "result": None, "error": None,
                           "summary": "", "started": time.time(), "finished": None}

    def progress(msg: str):
        job["progress"] = msg

    origin = usage.current()  # trigger set by the caller (scheduler); the thread starts with an empty context

    def target():
        usage.set_base(**{"trigger": "ui", **origin, "job": key})
        c = conn()
        run_id = db.start_run(c, key.split(":")[0])
        try:
            job["result"] = fn(c, load_config(), progress, *args)
            job["summary"], warning = _summary(job["result"])
            job["state"], job["error"] = ("warning", warning) if warning else ("done", None)
            db.finish_run(c, run_id, True, str(job["result"])[:500])
        except Exception as e:  # noqa: BLE001 - surface any failure in the UI
            log.error("job %s failed: %s\n%s", key, e, traceback.format_exc())
            job["state"], job["error"] = "error", _message(e)
            db.finish_run(c, run_id, False, error=job["error"][:500])
        finally:
            job["finished"] = time.time()
            c.close()

    threading.Thread(target=target, daemon=True, name=f"job-{key}").start()
    return True


def _message(e: Exception) -> str:
    """User-facing error text: our own errors read as plain sentences; unexpected ones keep their type."""
    from . import llm
    if type(e).__name__ in ("DownloadError", "ExtractorError"):  # yt-dlp: "ERROR: [youtube:tab] PLxx: message"
        msg = re.sub(r"^(ERROR:\s*)?(\[[^\]]+\]\s*)?[\w-]+:\s*", "", str(e)).strip()
        msg = re.split(r"\. If you are not downloading private content|; please report this issue", msg)[0]
        if "require authentication" in msg or "does not exist" in msg:
            return ("YouTube: playlist not found or not accessible. Check the URL; private playlists need the cookies "
                    "file of the account that owns them.")
        return f"YouTube: {msg.rstrip('.')}."
    if isinstance(e, (RuntimeError, ValueError, llm.LLMError)) and type(e).__name__ not in ("NotImplementedError",):
        return str(e) or type(e).__name__
    return f"{type(e).__name__}: {e}"


def _plural(n, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


def _summary(r) -> tuple[str, str | None]:
    """(one-line result, warning or None) for the activity panel."""
    if not isinstance(r, dict):
        return "", None
    parts, warns = [], []
    if "poll" in r:
        p = r["poll"]
        parts.append(f"{_plural(p.get('new', 0), 'new video')} from {_plural(p.get('channels', 0), 'channel')}")
        if p.get("errors"):
            warns.append(f"{_plural(len(p['errors']) if isinstance(p['errors'], list) else p['errors'], 'channel')} failed to load")
        r = r.get("triage") or {}
    if "subscriptions" in r:
        parts.append(f"{_plural(r['subscriptions'], 'subscription')}: {r['added']} added, {r['removed']} removed")
        if r.get("removal_skipped"):
            warns.append(f"{r['removal_skipped']} channels look unsubscribed; not removed automatically "
                         "(unusually many). Check the Channels page.")
    if "google_warn" in r:
        warns.append(r["google_warn"])
    if "export_started" in r:
        parts.append("Google history export started" + (" (whole history, can take hours)" if r.get("full")
                                                         else "; usually ready in about 10 minutes"))
    if "export_waiting" in r:
        parts.append(f"Google history export still running ({r['export_waiting']} min)")
    if "marked_watched" in r:
        parts.append(f"History: {_plural(r['history'], 'entry')}, {r['new']} new, "
                     f"{r['marked_watched']} tracked videos marked watched"
                     + (f", {r['progress']} with YouTube's progress" if "progress" in r else ""))
    if "history_enriched" in r:
        parts.append(f"History details: {r['history_enriched']:,} looked up, {r['unavailable']:,} unavailable, "
                     f"{r['remaining']:,} left")
        if r.get("quota_exceeded"):
            warns.append(f"Daily YouTube API quota reached. Run it again tomorrow to continue ({r['remaining']:,} left).")
    if "history_embedded" in r:
        parts.append(f"{r['history_embedded']:,} history videos indexed for meaning search")
    if "output" in r:
        parts.append(f"Saved “{r.get('output_title', 'document')}” to Outputs")
    if "applied" in r and "remaining" in r:
        parts.append(f"YouTube: {_plural(r['applied'], 'change')} applied"
                     + (f", playlist created: {', '.join(r['created'])}" if r.get("created") else ""))
        if r.get("failed"):
            warns.append(f"{_plural(r['failed'], 'change')} failed; see the Pending tab")
        if r.get("remaining"):
            warns.append(f"{r['remaining']} approved changes left for the next run")
    if "matched" in r and "run" in r:
        parts.append(f"Prompt filter: {r['matched']} of {_plural(r['candidates'], 'video')} match")
        if r.get("failed_batches"):
            warns.append(f"{r['failed_batches']} LLM batch(es) failed; those videos were not checked")
    if "learned" in r:
        parts.append("Updated what the AI learned about you")
    if "suggestions" in r:
        parts.append(f"Interest profile: {_plural(r['suggestions'], 'suggestion')}")
    if "imported" in r and "videos" in r:
        parts.append(f"{_plural(len(r['imported']), 'playlist')} imported: {_plural(r['videos'], 'video')}, "
                     f"{r['new']} new")
        if r.get("errors"):
            warns.append(f"{_plural(len(r['errors']), 'playlist')} failed: " + "; ".join(r["errors"]))
    if "items" in r:
        parts.append(f"{r.get('title') or 'Playlist'}: {_plural(r['items'], 'video')}, {r.get('new', 0)} new, "
                     f"{r.get('removed', 0)} removed")
    if "triaged" in r:
        parts.append(f"{r['triaged']} triaged by AI, {r.get('by_rule', 0)} by rules")
        if r.get("ai_off"):
            warns.append("Triage stopped: AI is switched off")
        elif r.get("errors"):
            warns.append(f"{_plural(r['errors'], 'triage batch')} failed: {r.get('last_error', '')}")
    return " · ".join(parts), "\n".join(warns) or None


def dismiss(key: str | None = None):
    """Forget finished jobs (one, or all when key is None)."""
    with _lock:
        for k in [k for k in JOBS if (key is None or k == key) and JOBS[k]["state"] != "running"]:
            del JOBS[k]


def running() -> list[dict]:
    """Running jobs, errors/warnings until dismissed, and successes from the last 10 minutes."""
    cutoff = time.time() - 600
    return [{"key": k, **{x: v for x, v in j.items() if x != "result"}, **_output_ref(j["result"])}
            for k, j in JOBS.items()
            if j["state"] in ("running", "error", "warning") or (j["finished"] or j["started"]) > cutoff]


def _output_ref(result) -> dict:
    """The saved output of a mini-app job, so the UI can link to it."""
    if isinstance(result, dict) and result.get("output"):
        return {"output": result["output"], "output_title": result.get("output_title", "")}
    return {}


# ── job bodies ──

def cycle(c, cfg, progress) -> dict:
    progress("checking subscriptions")
    out = {"poll": core.poll_subscriptions(c, cfg)}
    try:
        core.fill_channel_thumbs(c)
    except Exception as e:  # noqa: BLE001 - avatars are cosmetic
        log.warning("channel avatars: %s", e)
    if cfg["triage"]["auto"]:
        progress("triaging new videos")
        out["triage"] = triage.run(c, cfg, progress=progress)
    _embed(c, cfg, progress)  # after triage: topics and reason are part of the embedded text
    return out


def _embed(c, cfg, progress):
    """Keep semantic search current. Never fails the job: search just lags until the next run."""
    if not cfg["embed"]["auto"]:
        return
    try:
        embed.index_all(c, cfg, progress=progress)
    except llm.LLMDisabled:
        pass
    except Exception as e:  # noqa: BLE001 - search index is secondary
        log.warning("embeddings: %s", e)


def triage_job(c, cfg, progress, limit=None, ids=None) -> dict:
    return triage.run(c, cfg, limit=limit, video_ids=ids, progress=progress)


def subsync_job(c, cfg, progress) -> dict:
    progress("reading your subscriptions")
    out = core.sync_subscriptions(c, cfg)
    try:
        core.fill_channel_thumbs(c)
    except Exception as e:  # noqa: BLE001 - avatars are cosmetic
        log.warning("channel avatars: %s", e)
    return out


def import_job(c, cfg, progress, url: str) -> dict:
    progress("reading playlist (large lists take a few minutes)")
    out = core.import_playlist(c, cfg, url)
    try:
        core.fill_channel_thumbs(c)
    except Exception as e:  # noqa: BLE001 - avatars are cosmetic
        log.warning("channel avatars: %s", e)
    _embed(c, cfg, progress)
    return out


def import_many_job(c, cfg, progress, items: list[dict]) -> dict:
    """Import several playlists one after another (playlist browser). A failing playlist doesn't stop the rest."""
    done, videos, new, errors = [], 0, 0, []
    for n, it in enumerate(items, 1):
        progress(f"{n}/{len(items)}: {it['title']}")
        url = "WL" if it["id"] == db.WATCH_LATER else f"https://www.youtube.com/playlist?list={it['id']}"
        try:
            out = core.import_playlist(c, cfg, url)
        except Exception as e:  # noqa: BLE001 - reported per playlist
            log.warning("import %s failed: %s", it["id"], e)
            errors.append(f"{it['title']}: {_message(e)}")
            continue
        done.append(out["title"])
        videos += out["items"]
        new += out["new"]
    if done:
        try:
            core.fill_channel_thumbs(c)
        except Exception as e:  # noqa: BLE001 - avatars are cosmetic
            log.warning("channel avatars: %s", e)
        _embed(c, cfg, progress)
    if not done and errors:
        raise RuntimeError("; ".join(errors))
    return {"imported": done, "videos": videos, "new": new, "errors": errors}


def history_job(c, cfg, progress, limit=1000) -> dict:
    progress("reading watch history")
    out = core.sync_watch_history(c, cfg, limit)
    _embed_history(c, cfg, progress)
    return out


def history_export_job(c, cfg, progress) -> dict:
    out = core.export_history(c, cfg, progress)
    if out.get("new"):
        _embed_history(c, cfg, progress)
    return out


def _embed_history(c, cfg, progress):
    """Keep history meaning search current when it is in use. Never fails the job."""
    if not c.execute("SELECT 1 FROM history_embeddings LIMIT 1").fetchone():
        return
    try:
        embed.index_history(c, cfg, progress)
    except llm.LLMDisabled:
        pass
    except Exception as e:  # noqa: BLE001 - search index is secondary
        log.warning("history embeddings: %s", e)


def history_enrich_job(c, cfg, progress) -> dict:
    return core.enrich_history(c, cfg, progress)


def history_embed_job(c, cfg, progress) -> dict:
    progress("loading the embedding model")
    return embed.index_history(c, cfg, progress)


def summarize_job(c, cfg, progress, vid: str) -> dict:
    from . import summarize
    progress("fetching transcript and writing summary")
    summarize.summarize(c, cfg, vid)
    _embed(c, cfg, progress)  # new transcript -> chunks; new summary -> video vector changes
    return {"video": vid}


def app_job(c, cfg, progress, name: str, params: dict) -> dict:
    from .apps import registry
    app = registry()[name]
    progress(f"running {app.title}")
    title, md = app.run(c, cfg, params)
    return {"output": db.save_output(c, name, title, md, params), "output_title": title}


def curate_prompt_job(c, cfg, progress, prompt: str, filters: dict) -> dict:
    from . import curate
    progress("asking the LLM")
    return curate.prompt_filter(c, cfg, prompt, filters, progress)


def taste_job(c, cfg, progress) -> dict:
    from . import taste
    progress("reading your ratings, comments, playlists and history")
    return taste.generate(c, cfg)


def profile_suggest_job(c, cfg, progress) -> dict:
    from . import profile_suggest
    progress("reading your library")
    return profile_suggest.generate(c, cfg)


def apply_job(c, cfg, progress) -> dict:
    progress("applying approved changes on YouTube")
    return core.apply_changes(c, cfg, progress)


def _maybe_sync_subscriptions(cfg):
    from .youtube import oauth
    if not (oauth.configured() and oauth.status(cfg)["connected"]) or oauth.status(cfg)["error"]:
        return
    c = conn()
    last = c.execute("SELECT started FROM runs WHERE kind='subsync' ORDER BY id DESC LIMIT 1").fetchone()
    c.close()
    hours = float(cfg["youtube"]["subscription_sync_hours"])
    if hours > 0 and (last is None or datetime.fromisoformat(last["started"]) <
                      datetime.now(timezone.utc) - timedelta(hours=hours)):
        start("subsync", "Sync subscriptions", subsync_job)


GOOGLE_CHECK_HOURS = 24
_google = {"checked": 0.0, "alerted": set()}  # last sign-in check; problems already shown (each is shown once)


def check_google(cfg):
    """Ask Google whether both sign-ins still work (subscription sync, history export), at start, after a connect and
    daily. A dead one is marked on its page (Reconnect) at once instead of at its next use; a new problem, or the
    export access ending within a week, also shows once in the activity panel."""
    from .youtube import oauth, portability
    problems = []
    if err := oauth.verify(cfg):
        problems.append(f"YouTube account (Channels page): {err}")
    if err := portability.verify(cfg):
        problems.append(f"History export (History → Sources): {err}")
    elif (st := portability.status(cfg))["ends_soon"]:
        problems.append(f"History export: Google access ends around {st['ends_at'][:10]} (180 days after you "
                        "connected). Reconnect it on History → Sources so the daily export keeps running.")
    _google["checked"] = time.time()
    new = [p for p in problems if p not in _google["alerted"]]
    _google["alerted"] = set(problems)
    if new:
        start("google_check", "Google sign-in", lambda c, cfg_, progress: {"google_warn": "\n".join(problems)})


def _maybe_export_history(cfg):
    """Daily Google export of the watch history: start one, or check the running one every few minutes."""
    from .youtube import portability
    what = portability.due(cfg)
    if what == "check":  # checked here, quietly: a job (and its pop-up) only once the export has ended
        try:
            if portability.check(cfg)["state"] == "IN_PROGRESS" and not portability.overdue(cfg):
                return
        except portability.PortabilityError as e:
            log.warning("history export check: %s", e)
            return
    if what:
        start("history_export", "Google history export", history_export_job)


def scheduler(stop: threading.Event):
    """Run a poll cycle when the last successful one is older than poll_interval_minutes."""
    while not stop.is_set():
        try:
            cfg = load_config()
            c = conn()
            # any attempt counts, so a failing cycle is retried next interval rather than every minute
            last = c.execute("SELECT started FROM runs WHERE kind='cycle' ORDER BY id DESC LIMIT 1").fetchone()
            c.close()
            due = last is None or datetime.fromisoformat(last["started"]) < datetime.now(timezone.utc) - timedelta(
                minutes=float(cfg["general"]["poll_interval_minutes"]))
            with usage.tag(trigger="scheduled"):
                if due:
                    start("cycle", "Check subscriptions", cycle)
                if time.time() - _google["checked"] > GOOGLE_CHECK_HOURS * 3600:  # first round: at start
                    check_google(cfg)
                _maybe_sync_subscriptions(cfg)
                _maybe_export_history(cfg)
        except Exception:  # noqa: BLE001 - never kill the scheduler
            log.exception("scheduler error")
        stop.wait(60)
