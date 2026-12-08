"""yt-dlp wrappers. Only metadata is extracted, nothing is downloaded.
Cookies (Netscape cookies.txt) are needed for Watch Later and private playlists. Note that yt-dlp writes refreshed
cookies back to the same file when it closes."""
import logging
from pathlib import Path

import yt_dlp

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


def channel(url: str, cookies: Path | None = None) -> tuple[str, str]:
    """Resolve any channel URL (@handle, /c/, /user/, /channel/) to (channel_id, title)."""
    with yt_dlp.YoutubeDL(_opts(cookies, extract_flat=True, playlist_items="1")) as ydl:
        info = ydl.extract_info(url, download=False)
    cid = info.get("channel_id") or (info.get("id") if str(info.get("id", "")).startswith("UC") else "")
    if not cid:
        raise ValueError(f"Could not find a channel id for {url}")
    return cid, info.get("channel") or info.get("title") or ""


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
