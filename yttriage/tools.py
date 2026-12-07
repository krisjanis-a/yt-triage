"""The complete list of things an LLM may do in this app (shared by the MCP server and the built-in chat).

Boundary: every function here reads or writes the LOCAL database only, except get_transcript, which asks the core
to fetch public captions for one video. No function exposes cookies, tokens or API keys, opens a browser, or changes
anything on YouTube. Changing what an LLM can do means changing this file and nothing else."""
import json
from typing import Any

from . import core, db
from .youtube import links as linkmod
from .youtube.transcript import as_text

TRANSCRIPT_LIMIT = 60000  # characters returned per call


def _row(r) -> dict[str, Any]:
    d = {"id": r["id"], "title": r["title"], "channel": r["channel_title"],
         "published": (r["published_at"] or "")[:10], "url": f"https://youtu.be/{r['id']}"}
    if r["duration_s"]:
        d["minutes"] = round(r["duration_s"] / 60, 1)
    if r["verdict"]:
        d.update(verdict=r["verdict"], score=r["score"], reason=r["reason"], topics=json.loads(r["topics"] or "[]"))
    if r["status"] != "new":
        d["status"] = r["status"]
    if r["user_verdict"]:
        d["user_feedback"] = r["user_verdict"]
    return d


def search_videos(conn, query: str = "", verdict: str = "", source: str = "", status: str = "open",
                  channel: str = "", untriaged_only: bool = False, min_score: int | None = None,
                  has_summary: bool | None = None, limit: int = 50) -> dict:
    where, args = [], []
    if status == "open":  # default: what's still in the inbox (new + saved)
        where.append("v.status IN ('new','saved')")
    elif status and status != "all":
        where.append("v.status = ?")
        args.append(status)
    if verdict:
        where.append("v.verdict = ?")
        args.append(verdict)
    if untriaged_only:
        where.append("v.verdict IS NULL")
    if min_score is not None:
        where.append("v.score >= ?")
        args.append(min_score)
    if channel:
        where.append("v.channel_title LIKE ?")
        args.append(f"%{channel}%")
    if source:
        where.append("EXISTS (SELECT 1 FROM video_sources s WHERE s.video_id=v.id AND s.source=?)")
        args.append(source)
    if has_summary is not None:
        where.append(("" if has_summary else "NOT ") + "EXISTS (SELECT 1 FROM summaries m WHERE m.video_id=v.id)")
    for word in query.split():
        where.append("(v.title LIKE ? OR v.description LIKE ? OR v.channel_title LIKE ? OR v.topics LIKE ?)")
        args += [f"%{word}%"] * 4
    sql = "SELECT v.* FROM videos v" + (" WHERE " + " AND ".join(where) if where else "")
    total = conn.execute(sql.replace("SELECT v.*", "SELECT count(*)", 1), args).fetchone()[0]
    rows = conn.execute(sql + " ORDER BY v.score IS NULL, v.score DESC, v.published_at DESC LIMIT ?",
                        [*args, max(1, min(limit, 500))]).fetchall()
    return {"total": total, "videos": [_row(r) for r in rows]}


def get_video(conn, video_id: str) -> dict:
    v = db.video(conn, video_id)
    if v is None:
        return {"error": f"unknown video {video_id}"}
    d = _row(v)
    d["description"] = v["description"]
    d["sources"] = db.sources_of(conn, video_id)
    d.update(linkmod.extract(v["description"] or ""))
    d["top_comments"] = [{"likes": c["likes"], "text": c["text"]} for c in db.comments_of(conn, video_id, 15)]
    s = db.summary_of(conn, video_id)
    if s:
        d["summary"] = s["markdown"]
    if v["notes"]:
        d["notes"] = v["notes"]
    return d


def get_transcript(conn, cfg: dict, video_id: str) -> dict:
    if db.video(conn, video_id) is None:
        return {"error": f"unknown video {video_id}"}
    t = core.get_transcript(conn, cfg, video_id)
    if "error" in t:
        return t
    text = as_text(t["snippets"])
    return {"language": t["language"], "auto_generated": t["is_generated"], "truncated": len(text) > TRANSCRIPT_LIMIT,
            "transcript": text[:TRANSCRIPT_LIMIT]}


def list_playlists(conn) -> dict:
    rows = conn.execute("SELECT id, title, item_count, imported_at FROM playlists ORDER BY title").fetchall()
    return {"playlists": [dict(r) for r in rows],
            "note": "pass a playlist id as `source` to search_videos; 'sub' = subscriptions, 'WL' = Watch Later"}


def get_profile(conn) -> dict:
    return {"profile": db.profile(conn)}


def set_triage(conn, items: list[dict]) -> dict:
    done = []
    for it in items:
        if db.video(conn, it["id"]) is None:
            continue
        db.set_triage(conn, it["id"], it["verdict"], it.get("score"), it.get("reason", ""), it.get("topics"), "mcp")
        done.append(it["id"])
    conn.commit()
    return {"updated": done}


def set_status(conn, video_ids: list[str], status: str) -> dict:
    if status not in db.STATUSES:
        return {"error": f"status must be one of {db.STATUSES}"}
    conn.executemany("UPDATE videos SET status=? WHERE id=?", [(status, v) for v in video_ids])
    conn.commit()
    return {"updated": len(video_ids)}


def save_summary(conn, video_id: str, markdown: str, model: str = "mcp") -> dict:
    if db.video(conn, video_id) is None:
        return {"error": f"unknown video {video_id}"}
    db.save_summary(conn, video_id, markdown, model)
    return {"saved": video_id}


def save_output(conn, title: str, markdown: str, app: str = "chat") -> dict:
    oid = db.save_output(conn, app, title, markdown)
    return {"saved": oid, "path": f"/outputs/{oid}"}


# ── Anthropic tool definitions for the built-in chat (same functions, same boundary) ──

CHAT_TOOLS = [
    {"name": "search_videos", "description": "Search the local video library (compact rows, no descriptions). "
     "source: 'sub' (subscriptions), 'WL' (Watch Later) or a playlist id. status: open (default: new + saved)|new|saved|done|hidden|all.",
     "input_schema": {"type": "object", "properties": {
         "query": {"type": "string"}, "verdict": {"type": "string", "enum": ["", *db.VERDICTS]},
         "source": {"type": "string"}, "status": {"type": "string"}, "channel": {"type": "string"},
         "untriaged_only": {"type": "boolean"}, "min_score": {"type": "integer"},
         "has_summary": {"type": "boolean"}, "limit": {"type": "integer"}}, "additionalProperties": False}},
    {"name": "get_video", "description": "Details for one video: description, links, chapters, top comments, "
     "stored summary.", "input_schema": {"type": "object", "properties": {"video_id": {"type": "string"}},
                                         "required": ["video_id"], "additionalProperties": False}},
    {"name": "get_transcript", "description": "Transcript of one video with [mm:ss] markers (fetched and cached).",
     "input_schema": {"type": "object", "properties": {"video_id": {"type": "string"}},
                      "required": ["video_id"], "additionalProperties": False}},
    {"name": "list_playlists", "description": "Imported playlists with their ids.",
     "input_schema": {"type": "object", "properties": {}, "additionalProperties": False}},
    {"name": "get_profile", "description": "The user's interest profile used for triage.",
     "input_schema": {"type": "object", "properties": {}, "additionalProperties": False}},
    {"name": "save_output", "description": "Save a Markdown document (plan, notes, list) to the user's Outputs.",
     "input_schema": {"type": "object", "properties": {"title": {"type": "string"}, "markdown": {"type": "string"}},
                      "required": ["title", "markdown"], "additionalProperties": False}},
]


def call_chat_tool(conn, cfg: dict, name: str, args: dict) -> dict:
    match name:
        case "search_videos":
            return search_videos(conn, **args)
        case "get_video":
            return get_video(conn, args["video_id"])
        case "get_transcript":
            return get_transcript(conn, cfg, args["video_id"])
        case "list_playlists":
            return list_playlists(conn)
        case "get_profile":
            return get_profile(conn)
        case "save_output":
            return save_output(conn, args["title"], args["markdown"], "chat")
    return {"error": f"unknown tool {name}"}
