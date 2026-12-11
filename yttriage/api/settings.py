"""Settings: overview stats, the interest profile, configuration (status and app overrides) and recent runs."""
import copy
import json
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Body, HTTPException

from .. import config, core, db, llm, llm_models, profile_suggest, runner, taste, usage
from ..config import cookies_path, load_config, youtube_api_key
from .deps import conn, nav_counts, render_md, rows

router = APIRouter(tags=["settings"])

RUN_COLS = "id, kind, started, finished, ok, error, detail"


def _overview(c, cfg: dict) -> dict:
    """Read-only numbers for the Settings dashboard: library, queue, channels, history, AI spend, activity."""
    one = lambda sql, *a: c.execute(sql, a).fetchone()[0]  # noqa: E731
    days = 30
    start = (datetime.now() - timedelta(days=days - 1)).date().isoformat()
    # watches per local day: watch history (yt-dlp entries have no timestamp, so their import time stands in) plus
    # videos you marked watched here that aren't in the history (yet); seconds = length x watched % (yours, else
    # YouTube's progress bar, else the assumed %)
    assume = core.assume_info(c, cfg)
    secs, known_sql = core.watch_secs_sql(cfg, assume["pct"]), f"{core.WATCHED_PCT_SQL} IS NOT NULL"
    per_day = c.execute(
        f"""SELECT d, count(*), sum(s), sum(known) FROM (
              SELECT date(coalesce(nullif(h.watched_at, ''), h.imported_at), 'localtime') d, {secs} s, {known_sql} known
              FROM watch_history h LEFT JOIN history_meta hm ON hm.video_id=h.video_id
                   LEFT JOIN videos v ON v.id=h.video_id LEFT JOIN history_progress hp ON hp.video_id=h.video_id
              UNION ALL
              SELECT date(v.watched_at, 'localtime') d, {secs} s, {known_sql} known
              FROM videos v LEFT JOIN history_meta hm ON hm.video_id=v.id
                   LEFT JOIN history_progress hp ON hp.video_id=v.id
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
                  "assumed_pct": assume["pct"], "assume": assume},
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
        overrides = len(config.parse_overrides(db.get_setting(c, config.OVERRIDE_KEY)))
    return {"profile": profile, "profile_suggestions": suggestions, "has_api_key": bool(youtube_api_key()),
            "has_cookies": cookies_path(cfg) is not None, "cookies_file": cfg["youtube"]["cookies_file"],
            "llm": {k: cfg["llm"].get(k) for k in ("provider", "triage_model", "triage_effort", "summary_model",
                                                        "chat_model", "chat_effort", "daily_limit_usd")},
            "poll_interval_minutes": cfg["general"]["poll_interval_minutes"], "auto_triage": bool(cfg["triage"]["auto"]),
            "runs": runs, "overview": overview, "config_overrides": overrides}


@router.get("/settings/runs")
def get_runs(kind: str = "", limit: int = 200):
    where, args = ("WHERE kind=?", (kind,)) if kind else ("", ())
    with conn() as c:
        return {"runs": rows(c.execute(f"SELECT {RUN_COLS} FROM runs {where} ORDER BY id DESC LIMIT ?",
                                       (*args, min(max(limit, 1), 1000)))),
                "kinds": [r[0] for r in c.execute("SELECT DISTINCT kind FROM runs ORDER BY 1")]}


@router.post("/settings/watch-assume")
def set_watch_assume(body: dict = Body(...)):
    """How watches without a known percent count: full (100 %), config (config.toml), average or median."""
    mode = body.get("mode")
    if mode not in core.ASSUME_MODES:
        raise HTTPException(400, f"mode must be one of {', '.join(core.ASSUME_MODES)}")
    with conn() as c:
        db.set_setting(c, "assume_mode", mode)
        return core.assume_info(c, load_config())


def _config_view(c) -> dict:
    """Every key the app can change: its value in effect, config.toml's value and whether the app overrides it."""
    file_cfg = load_config(overrides=False)
    stored = config.parse_overrides(db.get_setting(c, config.OVERRIDE_KEY))
    effective = config.apply_overrides(copy.deepcopy(file_cfg), stored)
    groups: dict[str, list] = {}
    for key, spec in config.EDITABLE.items():
        file_value, value = config.file_value(key, file_cfg), config.file_value(key, effective)
        groups.setdefault(config.SECTION_TITLES[key.split(".", 1)[0]], []).append({
            "key": key, **spec, "value": value, "file_value": file_value,
            "overridden": key in stored and value != file_value})
    return {"groups": [{"title": t, "fields": f} for t, f in groups.items()], "file": str(config.CONFIG_PATH)}


@router.get("/settings/config")
def get_config():
    with conn() as c:
        return _config_view(c)


@router.get("/settings/llm")
def get_llm(refresh: bool = False):
    """The AI provider choices: which can be used here (and why not), their models with a cost hint, and defaults."""
    return llm_models.overview(load_config(overrides=False), load_config(), refresh)


@router.post("/settings/config")
def save_config(body: dict = Body(...)):
    """{"values": {"section.key": value | null}}: null, or config.toml's own value, removes the override."""
    values = body.get("values")
    if not isinstance(values, dict):
        raise HTTPException(400, "values must be an object")
    file_cfg = load_config(overrides=False)
    with conn() as c:
        stored = config.parse_overrides(db.get_setting(c, config.OVERRIDE_KEY))
        for key, value in values.items():
            if value is None or (key in config.EDITABLE and value == config.file_value(key, file_cfg)):
                stored.pop(key, None)  # back to config.toml (also its "custom" provider, which isn't a choice)
                continue
            try:
                v = config.validate(key, value)
            except ValueError as e:
                raise HTTPException(400, str(e)) from None
            if v == config.file_value(key, file_cfg):
                stored.pop(key, None)
                continue
            if key == "llm.provider":
                s = llm_models.status(file_cfg, v)
                if not s["available"]:
                    raise HTTPException(400, f"{llm_models.LABELS[v]} can't be used: {s['reason']}")
            stored[key] = v
        stored = {k: v for k, v in stored.items() if k in config.EDITABLE}  # drop keys no longer editable
        db.set_setting(c, config.OVERRIDE_KEY, json.dumps(stored))
        return _config_view(c)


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


@router.get("/settings/profile/learned")
def get_learned():
    """What the AI learned about you, whether your data changed since, and how often triage agrees with your ratings."""
    with conn() as c:
        st = taste.status(c, load_config())
    return {**st, "html": render_md(st["text"]) if st["text"] else ""}


@router.post("/settings/profile/learned")
def make_learned():
    if not llm.ai_enabled(load_config()):
        raise HTTPException(409, "AI is switched off (kill switch)")
    return {"started": runner.start("taste", "Learn from your ratings", runner.taste_job)}


@router.post("/settings/profile/suggestions/{sid}/resolve")
def resolve_suggestion(sid: str):
    with conn() as c:
        return {"left": profile_suggest.resolve(c, sid)}
