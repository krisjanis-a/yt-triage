"""Shared helpers for the API routers: DB connections, row conversion, Markdown rendering."""
import html as html_lib
import json
import re
from collections.abc import Iterator
from contextlib import contextmanager

import markdown as md_lib
import nh3
from fastapi import HTTPException

from .. import db, runner


@contextmanager
def conn() -> Iterator:
    c = runner.conn()
    try:
        yield c
    finally:
        c.close()


def rows(cur) -> list[dict]:
    return [dict(r) for r in cur]


def row(r) -> dict | None:
    return dict(r) if r is not None else None


def json_list(s) -> list:
    try:
        v = json.loads(s or "[]")
    except (TypeError, ValueError):
        return []
    return v if isinstance(v, list) else []


def render_md(text: str) -> str:
    """LLM/third-party Markdown -> sanitized HTML."""
    html = md_lib.markdown(text or "", extensions=["tables", "fenced_code", "sane_lists"])
    return nh3.clean(html, link_rel="noopener noreferrer nofollow")


_A = re.compile(r'<a href="([^"]*)"([^>]*)>(.*?)</a>', re.S)
_VIDEO = re.compile(r"^(?:/video/|https?://(?:youtu\.be/|(?:www\.|m\.)?youtube\.com/(?:watch\?(?:.*&)?v=|shorts/)))"
                    r"([A-Za-z0-9_-]{11})(?:[?&#].*)?$")
_CHANNEL = re.compile(r"^(?:/channel/|https?://(?:www\.|m\.)?youtube\.com/channel/)(UC[A-Za-z0-9_-]{22})/?$")


def app_links(c, html: str) -> str:
    """Chat answers: a video or channel link (YouTube URL or in-app path) points to its page in the app, followed by
    a small YouTube link (a timestamped YouTube URL keeps its time). Only for videos/channels in the library."""
    found = []
    for m in _A.finditer(html):
        href = html_lib.unescape(m.group(1))
        if v := _VIDEO.match(href):
            found.append(("video", v.group(1), href))
        elif ch := _CHANNEL.match(href):
            found.append(("channel", ch.group(1), href))
        else:
            found.append(None)
    ids = {k: [f[1] for f in found if f and f[0] == k] for k in ("video", "channel")}
    known = {"video": set(), "channel": set()}
    if ids["video"]:
        known["video"] = {r[0] for r in c.execute(
            f"SELECT id FROM videos WHERE id IN ({','.join('?' * len(ids['video']))})", ids["video"])}
    if ids["channel"]:
        q = ",".join("?" * len(ids["channel"]))
        known["channel"] = {r[0] for r in c.execute(
            f"SELECT id FROM channels WHERE id IN ({q}) UNION SELECT channel_id FROM videos WHERE channel_id IN ({q})",
            ids["channel"] * 2)}
    it = iter(found)

    def sub(m: re.Match) -> str:
        f = next(it)
        if not f or f[1] not in known[f[0]]:
            return m.group(0)
        kind, id_, href = f
        yt = href if href.startswith("http") else (
            f"https://youtu.be/{id_}" if kind == "video" else f"https://www.youtube.com/channel/{id_}")
        return (f'<a href="/{kind}/{id_}" class="app-link" title="Open in yt-triage">{m.group(3)}</a>'
                f'<a href="{html_lib.escape(yt)}" class="yt-link" target="_blank" rel="noopener noreferrer" '
                f'title="Open on YouTube">\u2197</a>')
    return _A.sub(sub, html)


def nav_counts(c) -> dict:
    """Badges: open (unwatched, not hidden) videos per verdict."""
    counts = {r["verdict"] or "untriaged": r["n"] for r in c.execute(
        f"SELECT verdict, count(*) n FROM videos v WHERE {db.OPEN_SQL} GROUP BY verdict")}
    return {"verdicts": counts}


def parse_pct(v) -> int | None:
    """How much of a video you watched: '' / None = unknown; otherwise an integer 1-100."""
    if v in (None, ""):
        return None
    try:
        r = int(v)
    except (TypeError, ValueError):
        raise HTTPException(400, "watched % must be 1-100")
    if not 1 <= r <= 100:
        raise HTTPException(400, "watched % must be 1-100")
    return r


def parse_bool3(v) -> bool | None:
    """Yes / no / not set: true/false (or 1/0), '' / None = not set."""
    if v in (None, ""):
        return None
    if v in (True, 1, "1", "true", "yes"):
        return True
    if v in (False, 0, "0", "false", "no"):
        return False
    raise HTTPException(400, "expected true, false or empty")


def parse_rating(v) -> int | None:
    """'' / None = unrated; otherwise an integer 0-10."""
    if v in (None, ""):
        return None
    try:
        r = int(v)
    except (TypeError, ValueError):
        raise HTTPException(400, "rating must be 0-10")
    if not db.RATING_MUTE <= r <= db.RATING_ALWAYS:
        raise HTTPException(400, "rating must be 0-10")
    return r


# channel avatar URL for a videos row aliased v
AVATAR_SQL = ("coalesce(nullif((SELECT ch.thumb FROM channels ch WHERE ch.id=v.channel_id), ''), "
              "(SELECT ca.thumb FROM channel_avatars ca WHERE ca.channel_id=v.channel_id), '')")
