"""yt-dlp wrappers. Only metadata is extracted, nothing is downloaded.
Cookies (Netscape cookies.txt) are needed for Watch Later and private playlists. Note that yt-dlp writes refreshed
cookies back to the same file when it closes."""
import contextvars
import logging
from pathlib import Path

import yt_dlp
from yt_dlp.extractor.youtube import _tab

log = logging.getLogger(__name__)

WATCH_LATER_URL = "https://www.youtube.com/playlist?list=WL"
HISTORY_URL = ":ythistory"  # yt-dlp feed extractor for the signed-in account's watch history (cookies required)


class _Quiet:
    def debug(self, msg): pass
    def info(self, msg): pass
    def warning(self, msg): log.debug("yt-dlp: %s", msg)
    def error(self, msg): log.warning("yt-dlp: %s", msg)


def _opts(cookies: Path | None, **extra) -> dict:
    o = {"quiet": True, "no_warnings": True, "skip_download": True, "logger": _Quiet(), **extra}
    if cookies:
        o["cookiefile"] = str(cookies)
    return o


def playlist(url: str, cookies: Path | None, limit: int | None = None) -> dict:
    """Flat playlist listing: {'id', 'title', 'entries': [{id, title, duration_s, channel_id, channel_title}]}.
    limit: read at most this many entries (newest first for feeds such as history)."""
    extra = {"playlistend": limit} if limit else {}
    with yt_dlp.YoutubeDL(_opts(cookies, extract_flat="in_playlist", **extra)) as ydl:
        info = ydl.extract_info(url, download=False)
    entries = []
    for e in info.get("entries") or []:
        if not e or not e.get("id"):
            continue
        entries.append({
            "id": e["id"],
            "title": e.get("title") or "",
            "duration_s": int(e["duration"]) if e.get("duration") else None,
            "channel_id": e.get("channel_id") or "",
            "channel_title": e.get("channel") or e.get("uploader") or "",
            "view_count": e.get("view_count"),
        })
    return {"id": info.get("id") or "", "title": info.get("title") or "", "entries": entries}


# YouTube's red progress bar (how far you got) on feed items. yt-dlp parses each item's lockup view model but drops
# the bar, so its parser is wrapped once to note {video id: percent} while a progress-collecting call is running in
# this thread. If YouTube or yt-dlp change the structure, nothing is noted and the sync works as before.
_progress: contextvars.ContextVar[dict | None] = contextvars.ContextVar("yt_progress", default=None)


def _find_start_percent(o, depth: int = 0):
    if depth > 12:
        return None
    if isinstance(o, dict):
        bar = o.get("thumbnailOverlayProgressBarViewModel")
        if isinstance(bar, dict) and isinstance(bar.get("startPercent"), (int, float)):
            return int(bar["startPercent"])
        items = o.values()
    elif isinstance(o, list):
        items = o
    else:
        return None
    for v in items:
        if (p := _find_start_percent(v, depth + 1)) is not None:
            return p
    return None


def lockup_progress(view_model: dict) -> int | None:
    """The progress bar percent (0-100) of one lockupViewModel, None without a bar."""
    p = _find_start_percent(view_model.get("contentImage") or {})
    return None if p is None else min(100, max(0, p))


_orig_lockup = getattr(getattr(_tab, "YoutubeTabBaseInfoExtractor", None), "_extract_lockup_view_model", None)
if _orig_lockup is not None:
    def _lockup_with_progress(self, view_model):
        found = _progress.get()
        if found is not None and isinstance(view_model, dict) and view_model.get("contentId"):
            try:
                if (p := lockup_progress(view_model)) is not None:
                    found[view_model["contentId"]] = p
            except Exception:  # never break the listing over the bar
                log.debug("progress bar not readable", exc_info=True)
        return _orig_lockup(self, view_model)

    _tab.YoutubeTabBaseInfoExtractor._extract_lockup_view_model = _lockup_with_progress


def playlist_with_progress(url: str, cookies: Path | None, limit: int | None = None) -> dict:
    """playlist() plus 'progress': {video id: percent watched per YouTube's progress bar} for the listed entries."""
    found: dict = {}
    token = _progress.set(found)
    try:
        out = playlist(url, cookies, limit)
    finally:
        _progress.reset(token)
    ids = {e["id"] for e in out["entries"]}
    out["progress"] = {k: v for k, v in found.items() if k in ids}
    return out


def video(video_id: str, cookies: Path | None = None) -> dict:
    """Full metadata for one video (no API key needed; slower, a few seconds per video)."""
    with yt_dlp.YoutubeDL(_opts(cookies)) as ydl:
        info = ydl.extract_info(f"https://www.youtube.com/watch?v={video_id}", download=False, process=False)
    up = info.get("upload_date") or ""
    return {
        "id": video_id,
        "channel_id": info.get("channel_id") or "",
        "channel_title": info.get("channel") or info.get("uploader") or "",
        "title": info.get("title") or "",
        "description": info.get("description") or "",
        "published_at": f"{up[:4]}-{up[4:6]}-{up[6:8]}" if len(up) == 8 else "",
        "duration_s": int(info["duration"]) if info.get("duration") else None,
        "is_live": int(bool(info.get("is_live"))),
        "view_count": info.get("view_count"),
        "like_count": info.get("like_count"),
        "comment_count": info.get("comment_count"),
        "tags": info.get("tags") or [],
    }
