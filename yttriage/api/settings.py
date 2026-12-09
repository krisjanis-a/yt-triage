"""Settings: the interest profile, configuration status and recent runs."""
from fastapi import APIRouter, Body

from .. import db
from ..config import cookies_path, load_config, youtube_api_key
from .deps import conn, rows

router = APIRouter(tags=["settings"])


@router.get("/settings")
def get_settings():
    cfg = load_config()
    with conn() as c:
        profile = db.profile(c)
        runs = rows(c.execute("SELECT kind, started, ok, error, detail FROM runs ORDER BY id DESC LIMIT 15"))
    return {"profile": profile, "has_api_key": bool(youtube_api_key()), "has_cookies": cookies_path(cfg) is not None,
            "cookies_file": cfg["youtube"]["cookies_file"],
            "llm": {k: cfg["llm"].get(k) for k in ("provider", "triage_model", "triage_effort", "summary_model")},
            "poll_interval_minutes": cfg["general"]["poll_interval_minutes"], "auto_triage": bool(cfg["triage"]["auto"]),
            "runs": runs}


@router.post("/settings/profile")
def save_profile(body: dict = Body(...)):
    with conn() as c:
        db.set_setting(c, "profile", body["profile"])
    return {"ok": True}

