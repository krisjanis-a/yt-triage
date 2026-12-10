"""App-wide state (jobs, AI switch, sidebar counts) and the actions that start background jobs."""
from fastapi import APIRouter, Body, HTTPException

from .. import llm, runner
from ..config import load_config
from .deps import conn, nav_counts

router = APIRouter(tags=["system"])


@router.get("/state")
def state():
    """Polled by the frontend: running/finished jobs, the AI switch and the sidebar counts."""
    with conn() as c:
        counts = nav_counts(c)
    cfg = load_config()
    try:  # below this watched percent a video shows as "Opened" rather than "Watched"
        opened = min(100, max(0, int(cfg["general"].get("opened_below_pct", 5))))
    except (TypeError, ValueError):
        opened = 5
    return {"jobs": runner.running(), "ai_on": llm.ai_enabled(cfg), "ai_forced": llm.ai_forced_off(),
            "counts": counts, "opened_below_pct": opened}


@router.post("/ai")
def ai_switch(body: dict = Body(...)):
    on = bool(body.get("on"))
    if on and llm.ai_forced_off():
        raise HTTPException(409, f"AI is forced off by {llm.FORCE_OFF_ENV}; unset it and restart to turn AI on")
    with conn() as c:
        llm.set_ai_enabled(c, on)
    return {"ai_on": llm.ai_enabled(load_config())}


@router.post("/run")
def run_now():
    return {"started": runner.start("cycle", "Check subscriptions", runner.cycle)}


@router.post("/triage")
def triage_now(body: dict = Body(default={})):
    ids = body.get("ids")
    if body.get("source"):
        with conn() as c:
            ids = [r["video_id"] for r in c.execute(
                "SELECT s.video_id FROM video_sources s JOIN videos v ON v.id=s.video_id "
                "WHERE s.source=? AND v.verdict IS NULL", (body["source"],))]
        if not ids:
            return {"started": False}
    key = f"triage:{ids[0]}" if ids and len(ids) == 1 else "triage"
    return {"started": runner.start(key, "Triage", runner.triage_job, body.get("limit"), ids)}


@router.post("/retriage")
def retriage(body: dict = Body(default={})):
    """Clear model verdicts (not manual ones) on open videos so they get re-triaged."""
    with conn() as c:
        n = c.execute("""UPDATE videos SET verdict=NULL WHERE status='new' AND watched_at IS NULL
                         AND triaged_by NOT IN ('user')""").rowcount
        c.commit()
    started = runner.start("triage", "Triage", runner.triage_job, None, None) if body.get("start") else False
    return {"cleared": n, "started": started}


@router.post("/jobs/dismiss")
def jobs_dismiss(body: dict = Body(default={})):
    runner.dismiss(body.get("key"))
    return {"jobs": runner.running()}
