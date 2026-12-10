"""JSON API for the React frontend (frontend/). One router per area; web.py mounts `router` under /api."""
from fastapi import APIRouter

from . import apps, channels, chat, curate, help, history, home, playlists, settings, system, usage, videos

router = APIRouter(prefix="/api")
for _m in (system, home, videos, channels, playlists, history, apps, curate, settings, chat, usage, help):
    router.include_router(_m.router)
