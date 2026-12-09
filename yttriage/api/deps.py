"""Shared helpers for the API routers: DB connections, row conversion, Markdown rendering."""
import json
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
