"""Settings: overview stats, the interest profile, configuration status and recent runs."""
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Body, HTTPException

from .. import core, db, llm, profile_suggest, runner, usage
from ..config import cookies_path, load_config, youtube_api_key
from .deps import conn, nav_counts, rows

router = APIRouter(tags=["settings"])

RUN_COLS = "id, kind, started, finished, ok, error, detail"


def _overview(c, cfg: dict) -> dict:
    """Read-only numbers for the Settings dashboard: library, queue, channels, history, AI spend, activity."""
    one = lambda sql, *a: c.execute(sql, a).fetchone()[0]  # noqa: E731
    days = 30
    start = (datetime.now() - timedelta(days=days - 1)).date().isoformat()
    # watches per local day: watch history (yt-dlp entries have no timestamp, so their import time stands in) plus
    # videos you marked watched here that aren't in the history (yet); seconds = length x watched % (or the assumed %)
    secs = core.watch_secs_sql(cfg)
    per_day = c.execute(
        f"""SELECT d, count(*), sum(s), sum(known) FROM (
              SELECT date(coalesce(nullif(h.watched_at, ''), h.imported_at), 'localtime') d, {secs} s,
                     v.watched_pct IS NOT NULL known
              FROM watch_history h LEFT JOIN history_meta hm ON hm.video_id=h.video_id
                   LEFT JOIN videos v ON v.id=h.video_id
              UNION ALL
              SELECT date(v.watched_at, 'localtime') d, {secs} s, v.watched_pct IS NOT NULL known
              FROM videos v LEFT JOIN history_meta hm ON hm.video_id=v.id
              WHERE v.watched_at IS NOT NULL AND NOT EXISTS (SELECT 1 FROM watch_history w WHERE w.video_id=v.id))
            WHERE d >= ? GROUP BY d""", (start,)).fetchall()
    viewed = {r[0]: r[1] for r in per_day}
    watch_s = {r[0]: r[2] or 0 for r in per_day}
    known = sum(r[3] or 0 for r in per_day)
    triaged = {r[0]: r[1] for r in c.execute(
        "SELECT date(triaged_at, 'localtime') d, count(*) FROM videos WHERE d >= ? GROUP BY d", (start,))}
    u = usage.stats(c, cfg, days)
    spend = {d["day"]: d["cost"] for d in u["daily"]}
    day_list = [(datetime.now() - timedelta(days=i)).date().isoformat() for i in range(days - 1, -1, -1)]
    last_by_kind = rows(c.execute(
        f"SELECT {RUN_COLS} FROM runs WHERE id IN (SELECT max(id) FROM runs GROUP BY kind) ORDER BY started DESC"))
    return {
        "videos": one("SELECT count(*) FROM videos"),
        "open": nav_counts(c)["verdicts"],
        "triaged_by": {r[0] or "none": r[1] for r in c.execute(
            "SELECT CASE WHEN triaged_by IN ('rule', 'user', 'mcp') THEN triaged_by WHEN triaged_by IS NULL THEN NULL "
            "ELSE 'model' END k, count(*) FROM videos WHERE verdict IS NOT NULL GROUP BY k")},
        "channels": one("SELECT count(*) FROM channels"),
        "rated_channels": one("SELECT count(*) FROM channel_ratings"),
        "playlists": one("SELECT count(*) FROM playlists"),
        "summaries": one("SELECT count(*) FROM summaries"),
        "transcripts": one("SELECT count(*) FROM transcripts WHERE error IS NULL"),
        "history": one("SELECT count(*) FROM watch_history"),
        "history_7d": sum(viewed.get(d, 0) for d in day_list[-7:]),
        "watch": {"h7": sum(watch_s.get(d, 0) for d in day_list[-7:]) / 3600,
                  "h30": sum(watch_s.values()) / 3600, "known_30d": known, "entries_30d": sum(viewed.values()),
                  "assumed_pct": core.assumed_pct(cfg)},
        "changes_done": one("SELECT count(*) FROM pending_changes WHERE status='done'"),
        "changes_open": one("SELECT count(*) FROM pending_changes WHERE status IN ('proposed', 'approved')"),
        "ai": {"d30": u["totals"]["d30"], "today": u["totals"]["today"], "all": u["totals"]["all"]},
        "daily": [{"day": d, "viewed": viewed.get(d, 0), "hours": round(watch_s.get(d, 0) / 3600, 2),
                   "triaged": triaged.get(d, 0), "cost": spend.get(d, 0.0)}
                  for d in day_list],
        "last_runs": last_by_kind,
        "failed_24h": one("SELECT count(*) FROM runs WHERE ok=0 AND started >= ?",
                          (datetime.now(timezone.utc) - timedelta(days=1)).isoformat(timespec="seconds")),
    }


@router.get("/settings")
def get_settings():
    cfg = load_config()
    with conn() as c:
        profile = db.profile(c)
        suggestions = len(profile_suggest.load(c)["items"])
        runs = rows(c.execute(f"SELECT {RUN_COLS} FROM runs ORDER BY id DESC LIMIT 15"))
        overview = _overview(c, cfg)
    return {"profile": profile, "profile_suggestions": suggestions, "has_api_key": bool(youtube_api_key()),
            "has_cookies": cookies_path(cfg) is not None, "cookies_file": cfg["youtube"]["cookies_file"],
            "llm": {k: cfg["llm"].get(k) for k in ("provider", "triage_model", "triage_effort", "summary_model")},
            "poll_interval_minutes": cfg["general"]["poll_interval_minutes"], "auto_triage": bool(cfg["triage"]["auto"]),
            "runs": runs, "overview": overview}


@router.get("/settings/runs")
def get_runs(kind: str = "", limit: int = 200):
    where, args = ("WHERE kind=?", (kind,)) if kind else ("", ())
    with conn() as c:
        return {"runs": rows(c.execute(f"SELECT {RUN_COLS} FROM runs {where} ORDER BY id DESC LIMIT ?",
                                       (*args, min(max(limit, 1), 1000)))),
                "kinds": [r[0] for r in c.execute("SELECT DISTINCT kind FROM runs ORDER BY 1")]}


@router.post("/settings/profile")
def save_profile(body: dict = Body(...)):
    with conn() as c:
        db.set_setting(c, "profile", body["profile"])
    return {"ok": True}


@router.get("/settings/profile/suggestions")
def get_suggestions():
    with conn() as c:
        return profile_suggest.load(c)


@router.post("/settings/profile/suggestions")
def make_suggestions():
    if not llm.ai_enabled(load_config()):
        raise HTTPException(409, "AI is switched off (kill switch)")
    return {"started": runner.start("profile_suggest", "Profile suggestions", runner.profile_suggest_job)}


@router.post("/settings/profile/suggestions/{sid}/resolve")
def resolve_suggestion(sid: str):
    with conn() as c:
        return {"left": profile_suggest.resolve(c, sid)}
