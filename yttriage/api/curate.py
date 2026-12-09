"""Watch Later curator: overview, filtered checklist, pending changes and the applied log.
Approve and undo are the only paths to a YouTube write; the LLM tools can propose but not approve."""
from fastapi import APIRouter, Body, HTTPException, Request

from .. import curate, db, llm, runner
from ..config import load_config
from .deps import conn, json_list, rows

router = APIRouter(prefix="/curate", tags=["curate"])


def _applying() -> bool:
    return runner.JOBS.get("apply", {}).get("state") == "running"


@router.get("/summary")
def summary():
    """Header data and form options: Watch Later totals, pending count, overview, past prompt runs, targets."""
    with conn() as c:
        total, gone = c.execute(f"""SELECT count(*), coalesce(sum(v.title IN {curate.GONE_TITLES}), 0)
                                    FROM video_sources s JOIN videos v ON v.id=s.video_id WHERE s.source=?""",
                                (db.WATCH_LATER,)).fetchone()
        runs = rows(c.execute("SELECT id, prompt, candidates, json_array_length(result) AS matched, created_at "
                              "FROM curate_runs ORDER BY id DESC LIMIT 15"))
        targets = [r["title"] for r in c.execute("SELECT title FROM playlists WHERE id <> ? ORDER BY title",
                                                 (db.WATCH_LATER,))]
        pend = curate.pending(c)
        overview = curate.overview(c)
        topics = [{"topic": t, "n": n} for t, n in curate.wl_topics(c)]
    if curate.PURGATORY not in targets:
        targets.insert(0, curate.PURGATORY)
    return {"wl_total": total, "wl_gone": gone, "pending": len(pend),
            "approved": sum(p["status"] == "approved" for p in pend), "applying": _applying(),
            "overview": overview, "runs": runs, "targets": targets, "topics": topics,
            "actions": curate.ACTIONS, "labels": curate.LABELS, "purgatory": curate.PURGATORY}


@router.get("/results")
def results(request: Request):
    """Watch Later videos matching the filters in the query string (same names as the filter form)."""
    cfg = load_config()
    f = curate.clean_filters(dict(request.query_params))
    filtered = curate.active(f)
    with conn() as c:
        found, note = curate.filter_wl(c, cfg, f) if filtered else ([], "")
        cid_title = (c.execute("SELECT max(channel_title) FROM videos WHERE channel_id=?", (f["cid"],)).fetchone()[0]
                     if f["cid"] else "")
    out = []
    for r in found:
        r = {k: v for k, v in r.items() if k not in ("description", "tags")}
        r["topics"] = json_list(r.get("topics"))
        out.append(r)
    return {"filters": f, "filtered": filtered, "rows": out, "note": note, "cid_title": cid_title,
            "hours": sum(r["duration_s"] or 0 for r in out) / 3600}


@router.get("/pending")
def pending():
    with conn() as c:
        return curate.pending(c)


@router.get("/done")
def done():
    with conn() as c:
        return curate.done_log(c)


@router.post("/propose")
def propose(body: dict = Body(...)):
    with conn() as c:
        try:
            return curate.propose(c, [str(i) for i in body.get("ids", [])], body.get("action", ""),
                                  body.get("target", ""), body.get("reasons") or {}, "user")
        except ValueError as e:
            raise HTTPException(400, str(e)) from e


@router.post("/not-duplicates")
def not_duplicates(body: dict = Body(...)):
    """Mark same-title videos as different, so the duplicate filter stops grouping them. Local only."""
    ids = [str(i) for i in body.get("ids", [])]
    if len(ids) < 2:
        raise HTTPException(400, "need at least two videos")
    with conn() as c:
        return {"pairs": curate.mark_not_duplicates(c, ids)}


@router.post("/discard")
def discard(body: dict = Body(default={})):
    with conn() as c:
        return {"discarded": curate.discard(c, None if body.get("all") else body.get("ids", []))}


@router.post("/approve")
def approve(body: dict = Body(default={})):
    """Approve proposals (ids, or all) and start applying approved changes on YouTube."""
    with conn() as c:
        n = curate.approve(c, None if body.get("all") else body.get("ids", []))
    return {"approved": n, "started": runner.start("apply", "Apply changes on YouTube", runner.apply_job)}


@router.post("/undo")
def undo(body: dict = Body(...)):
    """Put done removes/moves back (ids of Done-tab rows) and start applying."""
    with conn() as c:
        out = curate.undo(c, [int(i) for i in body.get("ids", [])])
    out["started"] = runner.start("apply", "Apply changes on YouTube", runner.apply_job) if out["queued"] else False
    return out


@router.post("/apply")
def apply():
    """Resume applying changes that are already approved (e.g. after a stopped run)."""
    return {"started": runner.start("apply", "Apply changes on YouTube", runner.apply_job)}


@router.post("/prompt")
def prompt(body: dict = Body(...)):
    text = str(body.get("prompt", "")).strip()
    if not text:
        raise HTTPException(400, "Describe which videos to find")
    if not llm.ai_enabled(load_config()):
        raise HTTPException(409, "AI is switched off (kill switch)")
    return {"started": runner.start("curate", "Prompt filter", runner.curate_prompt_job, text,
                                    body.get("filters") or {})}


@router.get("/last-run")
def last_run():
    with conn() as c:
        r = c.execute("SELECT id FROM curate_runs ORDER BY id DESC LIMIT 1").fetchone()
    return {"run": r["id"] if r else None}
