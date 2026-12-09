"""Settings: the interest profile, configuration status and recent runs; the library chat."""
import logging

from fastapi import APIRouter, Body

from .. import chat as chat_mod
from .. import db
from ..config import cookies_path, load_config, youtube_api_key
from .deps import conn, render_md, rows

router = APIRouter(tags=["settings"])
log = logging.getLogger(__name__)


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


@router.post("/chat")
def chat(body: dict = Body(...)):
    with conn() as c:
        try:
            out = chat_mod.run(c, load_config(), body.get("messages", []))
        except Exception as e:  # noqa: BLE001
            log.exception("chat failed")
            out = {"reply": f"Error: {e}", "tool_calls": []}
    out["html"] = render_md(out["reply"])
    return out
