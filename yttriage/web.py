"""The FastAPI app: JSON API (yttriage/api/), the few server-side routes (Google sign-in, Markdown downloads, the
open-on-YouTube redirect) and the React frontend's built files (frontend/dist), served for every other path."""
import os
import threading
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
from urllib.parse import quote

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, HTMLResponse, PlainTextResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles

from . import db, runner
from .api import router as api_router
from .api.deps import conn
from .config import load_config
from .youtube import oauth, portability

ROOT = Path(__file__).resolve().parent
DIST = Path(os.environ.get("YTTRIAGE_FRONTEND_DIST") or ROOT.parent / "frontend" / "dist")


@asynccontextmanager
async def lifespan(app: FastAPI):
    stop = threading.Event()
    if getattr(app.state, "scheduler", True):
        threading.Thread(target=runner.scheduler, args=(stop,), daemon=True, name="scheduler").start()
    yield
    stop.set()


app = FastAPI(lifespan=lifespan, title="yt-triage")
app.include_router(api_router)


# ── Google sign-in: subscription sync (Channels) and the daily history export (History, ?for=history) ──
_PENDING: dict[str, tuple[str, float, str]] = {}  # state -> (PKCE verifier, created, "subs" | "history")


@app.get("/oauth/start", include_in_schema=False)
def oauth_start(for_: str = Query("", alias="for")):
    kind = "history" if for_ == "history" else "subs"
    if kind == "history":
        portability.reset_if_active(load_config())  # Google refuses to grant an export scope that is still granted
    url, state, verifier = (portability if kind == "history" else oauth).start(load_config())
    now = datetime.now().timestamp()
    for s, (_, t, _k) in list(_PENDING.items()):
        if now - t > 600:
            _PENDING.pop(s, None)
    _PENDING[state] = (verifier, now, kind)
    return RedirectResponse(url, status_code=303)


@app.get("/oauth/callback", include_in_schema=False)
def oauth_callback(state: str = "", code: str = "", error: str = ""):
    pending = _PENDING.pop(state, None)
    page = "/history" if pending and pending[2] == "history" else "/channels"
    if error:
        return RedirectResponse(f"{page}?google_error={quote(error)}", status_code=303)
    if not pending or not code or datetime.now().timestamp() - pending[1] > 600:
        return RedirectResponse(f"{page}?google_error=" + quote("sign-in expired or invalid; try again"),
                                status_code=303)
    try:
        (portability if pending[2] == "history" else oauth).finish(load_config(), code, pending[0])
    except oauth.OAuthError as e:
        return RedirectResponse(f"{page}?google_error={quote(str(e))}", status_code=303)
    # both sign-ins share the Google app: re-check both, so a side effect on the other one shows at once
    threading.Thread(target=runner.check_google, args=(load_config(),), daemon=True, name="google-check").start()
    if pending[2] == "history":
        runner.start("history_export", "Google history export", runner.history_export_job)
    else:
        runner.start("subsync", "Sync subscriptions", runner.subsync_job)
    return RedirectResponse(f"{page}?google_connected=1", status_code=303)


# ── plain server routes ──

@app.get("/outputs/{oid}.md", response_class=PlainTextResponse, include_in_schema=False)
def output_md(oid: int):
    with conn() as c:
        o = c.execute("SELECT title, markdown FROM outputs WHERE id=?", (oid,)).fetchone()
    if o is None:
        raise HTTPException(404)
    return PlainTextResponse(f"# {o['title']}\n\n{o['markdown']}", headers={
        "Content-Disposition": f'attachment; filename="output-{oid}.md"'})


@app.get("/out/{vid}", include_in_schema=False)
def open_on_youtube(vid: str):
    """Marks the video as watched when you open it on YouTube."""
    with conn() as c:
        c.execute("UPDATE videos SET watched_at=? WHERE id=? AND watched_at IS NULL", (db.now(), vid))
        c.commit()
    return RedirectResponse(f"https://www.youtube.com/watch?v={quote(vid)}")


_FAVICON = (ROOT / "static" / "favicon.svg").read_bytes()


@app.get("/favicon.svg", include_in_schema=False)
@app.get("/favicon.ico", include_in_schema=False)
def favicon():
    return Response(_FAVICON, media_type="image/svg+xml", headers={"Cache-Control": "max-age=86400"})


# ── React frontend ──
if (DIST / "assets").is_dir():  # content-hashed file names: safe to cache
    app.mount("/assets", StaticFiles(directory=DIST / "assets"), name="assets")

_NOT_BUILT = """<!doctype html><meta charset="utf-8"><title>yt-triage</title>
<body style="font:15px system-ui;max-width:640px;margin:60px auto;line-height:1.5">
<h2>The web UI is not built yet</h2><p>Run <code>make frontend</code> (or <code>cd frontend &amp;&amp; npm ci &amp;&amp;
npm run build</code>) and reload. The API is up: <a href="/docs">/docs</a>.</p>"""


@app.get("/{path:path}", include_in_schema=False)
def spa(path: str):
    """Every other path is a page of the single-page app: serve index.html and let the client router render it."""
    if path.startswith("api/"):
        raise HTTPException(404, "No such API endpoint")
    index = DIST / "index.html"
    if not index.is_file():
        return HTMLResponse(_NOT_BUILT, status_code=503)
    return FileResponse(index, headers={"Cache-Control": "no-cache"})
