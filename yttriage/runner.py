"""Background jobs (one thread each, one at a time per key) and the scheduled poll cycle."""
import logging
import threading
import time
import traceback
from datetime import datetime, timedelta, timezone

from . import core, db, triage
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
                           "started": time.time()}

    def progress(msg: str):
        job["progress"] = msg

    def target():
        c = conn()
        run_id = db.start_run(c, key.split(":")[0])
        try:
            job["result"] = fn(c, load_config(), progress, *args)
            job["state"] = "done"
            db.finish_run(c, run_id, True, str(job["result"])[:500])
        except Exception as e:  # noqa: BLE001 - surface any failure in the UI
            log.error("job %s failed: %s\n%s", key, e, traceback.format_exc())
            job["state"], job["error"] = "error", f"{type(e).__name__}: {e}"
            db.finish_run(c, run_id, False, error=job["error"][:500])
        finally:
            c.close()

    threading.Thread(target=target, daemon=True, name=f"job-{key}").start()
    return True


def running() -> list[dict]:
    cutoff = time.time() - 600
    return [{"key": k, **{x: v for x, v in j.items() if x != "result"}} for k, j in JOBS.items()
            if j["state"] == "running" or j["started"] > cutoff]


# ── job bodies ──

def cycle(c, cfg, progress) -> dict:
    progress("checking subscriptions")
    out = {"poll": core.poll_subscriptions(c, cfg)}
    if cfg["triage"]["auto"]:
        progress("triaging new videos")
        out["triage"] = triage.run(c, cfg, progress=progress)
    return out


def triage_job(c, cfg, progress, limit=None, ids=None) -> dict:
    return triage.run(c, cfg, limit=limit, video_ids=ids, progress=progress)


def import_job(c, cfg, progress, url: str) -> dict:
    progress("reading playlist (Watch Later with 2000+ videos takes a few minutes)")
    return core.import_playlist(c, cfg, url)


def summarize_job(c, cfg, progress, vid: str) -> dict:
    from . import summarize
    progress("fetching transcript and writing summary")
    summarize.summarize(c, cfg, vid)
    return {"video": vid}


def app_job(c, cfg, progress, name: str, params: dict) -> dict:
    from .apps import registry
    app = registry()[name]
    progress(f"running {app.title}")
    title, md = app.run(c, cfg, params)
    return {"output": db.save_output(c, name, title, md, params)}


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
            if due:
                start("cycle", "Check subscriptions + triage", cycle)
        except Exception:  # noqa: BLE001 - never kill the scheduler
            log.exception("scheduler error")
        stop.wait(60)
