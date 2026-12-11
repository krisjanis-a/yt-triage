"""The complete list of things an LLM may do in this app (shared by the MCP server and the built-in chat).

Boundary: every function here reads or writes the LOCAL database only, except get_transcript, which asks the core
to fetch public captions for one video, and semantic_search / search_transcripts, which embed the query text (locally by default, or via
the configured embeddings endpoint). No function exposes cookies, tokens or API keys, opens a browser, or changes
anything on YouTube: propose_changes only records a proposal in the local DB, which the user approves or discards
in the app. Changing what an LLM can do means changing this file and nothing else."""
import json
from typing import Any

from . import core, db, llm
from .youtube import links as linkmod
from .youtube.transcript import as_text

TRANSCRIPT_LIMIT = 60000  # characters returned per call


def _row(r) -> dict[str, Any]:
    d = {"id": r["id"], "title": r["title"], "channel": r["channel_title"], "channel_id": r["channel_id"],
         "published": (r["published_at"] or "")[:10], "url": f"https://youtu.be/{r['id']}"}
    if r["duration_s"]:
        d["minutes"] = round(r["duration_s"] / 60, 1)
    if r["verdict"]:
        d.update(verdict=r["verdict"], score=r["score"], reason=r["reason"], topics=json.loads(r["topics"] or "[]"))
    if r["status"] != "new":
        d["status"] = r["status"]
    if r["watched_at"]:
        d["watched"] = r["watched_at"][:10]
        if "watched_pct" in r.keys() and r["watched_pct"] is not None:
            d["watched_pct"] = r["watched_pct"]
    if r["user_rating"] is not None:
        d["user_rating"] = r["user_rating"]
    if "notes" in r.keys() and (r["notes"] or "").strip():
        d["user_comment"] = r["notes"][:300]
    return d


def _filters(verdict="", source="", status="open", channel="", untriaged_only=False, min_score=None,
             has_summary=None) -> tuple[list[str], list]:
    where, args = [], []
    if status == "open":  # default: what's still in the Feed (not watched, not hidden)
        where.append(db.OPEN_SQL)
    elif status == "watched":
        where.append("v.watched_at IS NOT NULL")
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
    return where, args


def search_videos(conn, query: str = "", verdict: str = "", source: str = "", status: str = "open",
                  channel: str = "", untriaged_only: bool = False, min_score: int | None = None,
                  has_summary: bool | None = None, limit: int = 50) -> dict:
    where, args = _filters(verdict, source, status, channel, untriaged_only, min_score, has_summary)
    for word in query.split():
        where.append("(v.title LIKE ? OR v.description LIKE ? OR v.channel_title LIKE ? OR v.topics LIKE ?)")
        args += [f"%{word}%"] * 4
    sql = "SELECT v.* FROM videos v" + (" WHERE " + " AND ".join(where) if where else "")
    total = conn.execute(sql.replace("SELECT v.*", "SELECT count(*)", 1), args).fetchone()[0]
    rows = conn.execute(sql + " ORDER BY v.score IS NULL, v.score DESC, v.published_at DESC LIMIT ?",
                        [*args, max(1, min(limit, 500))]).fetchall()
    return {"total": total, "videos": [_row(r) for r in rows]}


def _hit(h: dict) -> dict:
    """match: found by meaning (vector), exact words (keyword) or both; similarity only when the vector side found it;
    relevance = reranker score when reranking ran."""
    return {"match": h["match"], **({"similarity": round(h["similarity"], 3)} if "similarity" in h else {}),
            **({"relevance": round(h["relevance"], 2)} if "relevance" in h else {})}


def semantic_search(conn, cfg: dict, query: str, verdict: str = "", source: str = "", status: str = "open",
                    channel: str = "", min_score: int | None = None, limit: int = 20, mode: str = "hybrid",
                    rerank: bool | None = None) -> dict:
    """Videos by meaning and exact words (hybrid), best match first. Same filters as search_videos."""
    from . import hybrid
    if mode not in hybrid.MODES:
        return {"error": f"mode must be one of {', '.join(hybrid.MODES)}"}
    where, args = _filters(verdict, source, status, channel, False, min_score, None)
    allowed = None
    if where:
        allowed = {r[0] for r in conn.execute("SELECT v.id FROM videos v WHERE " + " AND ".join(where), args)}
    hits, note = hybrid.search(conn, cfg, query, allowed, max(1, min(limit, 100)), mode, rerank)
    if not hits:
        n = conn.execute("SELECT count(*) FROM embeddings").fetchone()[0]
        return {"videos": [], "note": note or ("no matches" if n or mode == "keyword"
                                               else "no videos embedded yet; run `yttriage embed`")}
    rows = {r["id"]: r for r in conn.execute(
        f"SELECT * FROM videos WHERE id IN ({','.join('?' * len(hits))})", [h["video_id"] for h in hits])}
    out = {"videos": [{**_row(rows[h["video_id"]]), **_hit(h)} for h in hits if h["video_id"] in rows]}
    return {**out, "note": note} if note else out


def search_transcripts(conn, cfg: dict, query: str, video_id: str = "", verdict: str = "", source: str = "",
                       status: str = "all", limit: int = 8, mode: str = "hybrid", rerank: bool | None = None) -> dict:
    """Transcript passages by meaning and exact words, each with a timestamped link. Only covers videos whose
    transcript is stored."""
    from . import hybrid
    if mode not in hybrid.MODES:
        return {"error": f"mode must be one of {', '.join(hybrid.MODES)}"}
    from .youtube.transcript import fmt_ts
    where, args = _filters(verdict, source, status)
    if video_id:
        where.append("v.id = ?")
        args.append(video_id)
    allowed = ({r[0] for r in conn.execute("SELECT v.id FROM videos v WHERE " + " AND ".join(where), args)}
               if where else None)
    hits, note = hybrid.search_chunks(conn, cfg, query, allowed, max(1, min(limit, 30)),
                                      per_video=10 if video_id else 2, video_id=video_id, mode=mode,
                                      use_rerank=rerank)
    n_videos = conn.execute("SELECT count(DISTINCT video_id) FROM chunks").fetchone()[0]
    if not hits:
        return {"passages": [], "videos_with_transcripts": n_videos,
                "note": note or ("no matches" if n_videos else "no transcripts indexed yet")}
    rows = {r["id"]: r for r in conn.execute(
        f"""SELECT c.id, c.video_id, c.start_s, c.text, v.title, v.channel_title FROM chunks c
            JOIN videos v ON v.id=c.video_id WHERE c.id IN ({','.join('?' * len(hits))})""", [h["chunk_id"] for h in hits])}
    out = {"videos_with_transcripts": n_videos, "passages": [
        {"video_id": r["video_id"], "title": r["title"], "channel": r["channel_title"], "at": fmt_ts(r["start_s"]),
         "url": f"https://youtu.be/{r['video_id']}?t={int(r['start_s'])}", **_hit(h), "text": r["text"]}
        for h in hits if (r := rows.get(h["chunk_id"]))]}
    return {**out, "note": note} if note else out


def get_video(conn, video_id: str) -> dict:
    v = db.video(conn, video_id)
    if v is None:
        return {"error": f"unknown video {video_id}"}
    d = _row(v)
    d["description"] = v["description"]
    d["sources"] = db.sources_of(conn, video_id)
    if v["channel_id"] and (rating := db.channel_rating(conn, v["channel_id"])) is not None:
        d["channel_rating"] = rating
    if v["channel_id"] and (cnote := db.channel_note(conn, v["channel_id"])):
        d["user_channel_comment"] = cnote
    d.update(linkmod.extract(v["description"] or ""))
    d["top_comments"] = [{"likes": c["likes"], "text": c["text"]} for c in db.comments_of(conn, video_id, 15)]
    s = db.summary_of(conn, video_id)
    if s:
        d["summary"] = s["markdown"]
    if v["notes"]:
        d["user_comment"] = v["notes"]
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
    """Their own profile, plus what the app learned from their ratings, comments, playlists and history."""
    from . import taste
    from .config import load_config
    out = {"profile": db.profile(conn)}
    if learned := taste.prompt_text(conn, load_config()):
        out["learned"] = learned
        out["note"] = "learned is AI-written from their own data; where it disagrees with profile, profile wins."
    return out


RATINGS_NOTE = ("The user's own 0-10 channel ratings and comments. 0 = auto-skip and 10 = auto-watch (decided by rule); "
                "1-9 = their trust in the channel's quality, to weigh when triaging (the video itself still decides). "
                "rating null = unrated; channels not listed are unrated with no comment. Read-only: only the user "
                "changes ratings and comments, in the app.")


def get_channel_ratings(conn) -> dict:
    rows = conn.execute("""SELECT k.channel_id, cr.rating, cn.note AS comment,
                                  coalesce(nullif(ch.title, ''), (SELECT v.channel_title FROM videos v
                                           WHERE v.channel_id=k.channel_id AND v.channel_title<>'' LIMIT 1), '') AS channel
                           FROM (SELECT channel_id FROM channel_ratings UNION SELECT channel_id FROM channel_notes) k
                           LEFT JOIN channel_ratings cr ON cr.channel_id=k.channel_id
                           LEFT JOIN channel_notes cn ON cn.channel_id=k.channel_id
                           LEFT JOIN channels ch ON ch.id=k.channel_id
                           ORDER BY cr.rating IS NULL, cr.rating DESC, channel COLLATE NOCASE""").fetchall()
    return {"ratings": [{k: v for k, v in dict(r).items() if v is not None} for r in rows], "note": RATINGS_NOTE}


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


def propose_changes(conn, video_ids: list[str], action: str, target_playlist: str = "", reason: str = "",
                    by: str = "chat") -> dict:
    """Propose Watch Later changes for the user to review (local only; YouTube is untouched until they approve)."""
    from . import curate
    try:
        out = curate.propose(conn, list(video_ids)[:1000], action, target_playlist,
                             {v: reason for v in video_ids}, by)
    except ValueError as e:
        return {"error": str(e)}
    return {**out, "note": "Proposals wait on the Watch Later curator page (Apps → Watch Later curator → Pending); "
                           "nothing changes on YouTube until the user approves."}


def list_pending_changes(conn) -> dict:
    from . import curate
    rows = curate.pending(conn)
    return {"pending": [{"video_id": r["video_id"], "title": r["title"], "action": r["action"],
                         "target_playlist": r["target_title"], "status": r["status"], "reason": r["reason"]}
                        for r in rows[:500]], "total": len(rows)}


# ── how the app itself works: help pages and a secret-free status snapshot (help assistant, library chat) ──

def search_help(query: str, limit: int = 5) -> dict:
    """Help entries (yttriage/help/*.md) matching the query, with the in-app link to each."""
    from . import helpdocs
    return {"entries": [{"question": e.question, "link": f"/help#{e.id}", "answer": e.markdown}
                        for e in helpdocs.search(query, max(1, min(int(limit or 5), 10)))]}


def get_app_state(conn, cfg: dict) -> dict:
    """What is set up and what last happened. Booleans only for credentials: never keys, tokens or file contents."""
    from .config import cookies_path, youtube_api_key
    from .youtube import oauth
    one = lambda sql: conn.execute(sql).fetchone()[0]  # noqa: E731
    acct = oauth.status(cfg)
    runs = [dict(r) for r in conn.execute(
        "SELECT kind, started, finished, ok, error FROM runs WHERE id IN (SELECT max(id) FROM runs GROUP BY kind) "
        "ORDER BY started DESC")]
    return {
        "ai_on": llm.ai_enabled(cfg), "ai_forced_off": llm.ai_forced_off(),
        "youtube_api_key_set": bool(youtube_api_key()), "cookies_file_found": cookies_path(cfg) is not None,
        "youtube_account": {"configured": acct["configured"], "connected": acct["connected"]},
        "llm": {k: cfg["llm"].get(k) for k in ("provider", "triage_model", "summary_model", "chat_model",
                                               "triage_effort", "summary_effort", "chat_effort", "daily_limit_usd")},
        "daily_limit_reached": llm.over_daily_limit(cfg) is not None,
        "triage": {k: cfg["triage"].get(k) for k in ("auto", "batch_size", "skip_shorts", "min_duration_s",
                                                     "max_duration_s", "use_comments")},
        "poll_interval_minutes": cfg["general"]["poll_interval_minutes"],
        "max_age_days": cfg["general"]["max_age_days"],
        "counts": {
            "videos": one("SELECT count(*) FROM videos"),
            "open_by_verdict": {r[0] or "untriaged": r[1] for r in conn.execute(
                f"SELECT verdict, count(*) FROM videos v WHERE {db.OPEN_SQL} GROUP BY verdict")},
            "channels": one("SELECT count(*) FROM channels"),
            "rated_channels": one("SELECT count(*) FROM channel_ratings"),
            "playlists": one("SELECT count(*) FROM playlists"),
            "watch_history": one("SELECT count(*) FROM watch_history"),
            "pending_changes": one("SELECT count(*) FROM pending_changes WHERE status IN ('proposed', 'approved')"),
        },
        "last_run_per_job": runs,
    }


SEARCH_HELP_TOOL = {
    "name": "search_help", "description": "Search yt-triage's own help pages: how the app works (verdicts, ratings, "
    "Watch Later changes, cookies, costs, the AI switch…). Use for questions about the app rather than the videos; "
    "link answers to the returned /help#… pages.",
    "input_schema": {"type": "object", "properties": {"query": {"type": "string"}, "limit": {"type": "integer"}},
                     "required": ["query"], "additionalProperties": False}}

APP_STATE_TOOL = {
    "name": "get_app_state", "description": "Current setup and status of this yt-triage install: AI switch, which "
    "credentials are present (yes/no only), models, triage settings, polling interval, library counts and the last "
    "run of every background job with its error. Use it to explain why something did or did not happen.",
    "input_schema": {"type": "object", "properties": {}, "additionalProperties": False}}

# The help assistant answers from the help pages (in its system prompt) and this one read-only status tool.
HELP_TOOLS = [APP_STATE_TOOL]


def call_help_tool(conn, cfg: dict, name: str, args: dict) -> dict:
    if name == "get_app_state":
        return get_app_state(conn, cfg)
    return {"error": f"unknown tool {name}"}


# ── Anthropic tool definitions for the built-in chat (same functions, same boundary) ──

CHAT_TOOLS = [
    {"name": "search_videos", "description": "Search the local video library (compact rows, no descriptions). "
     "source: 'sub' (subscriptions), 'WL' (Watch Later) or a playlist id. status: open (default: not watched, not hidden)|watched|hidden|all.",
     "input_schema": {"type": "object", "properties": {
         "query": {"type": "string"}, "verdict": {"type": "string", "enum": ["", *db.VERDICTS]},
         "source": {"type": "string"}, "status": {"type": "string"}, "channel": {"type": "string"},
         "untriaged_only": {"type": "boolean"}, "min_score": {"type": "integer"},
         "has_summary": {"type": "boolean"}, "limit": {"type": "integer"}}, "additionalProperties": False}},
    {"name": "semantic_search", "description": "Find videos by meaning and exact words (hybrid: embeddings + keyword "
     "index, fused by rank), e.g. 'beginner woodworking' also finds 'my first workbench', and 'RP2040' finds that exact "
     "chip. Use for topic questions; search_videos for pure filtering. Each result says match: both | vector | "
     "keyword; similarity (vector side only) is relative. relevance (reranker score) is more absolute: > 0 usually "
     "relevant, below about -5 usually unrelated; a note says when nothing fits. Same filters as search_videos.",
     "input_schema": {"type": "object", "properties": {
         "query": {"type": "string"}, "verdict": {"type": "string", "enum": ["", *db.VERDICTS]},
         "source": {"type": "string"}, "status": {"type": "string"}, "channel": {"type": "string"},
         "min_score": {"type": "integer"}, "limit": {"type": "integer"}, "mode": {"type": "string", "enum": ["hybrid", "vector", "keyword"], "description": "hybrid (default) = meaning + exact words; keyword for exact names/codes only"}},
         "required": ["query"], "additionalProperties": False}},
    {"name": "search_transcripts", "description": "Find what was actually said in videos: transcript passages by "
     "meaning and exact words (hybrid), each with a timestamped link. Only covers videos whose transcript is stored "
     "(see videos_with_transcripts). Use video_id to search inside one video. Cite passages with their timestamp "
     "link. relevance > 0 usually relevant, below about -5 usually unrelated.",
     "input_schema": {"type": "object", "properties": {
         "query": {"type": "string"}, "video_id": {"type": "string"},
         "verdict": {"type": "string", "enum": ["", *db.VERDICTS]}, "source": {"type": "string"},
         "status": {"type": "string"}, "limit": {"type": "integer"}, "mode": {"type": "string", "enum": ["hybrid", "vector", "keyword"], "description": "hybrid (default) = meaning + exact words; keyword for exact names/codes only"}},
         "required": ["query"], "additionalProperties": False}},
    {"name": "get_video", "description": "Details for one video: description, links, chapters, top comments, "
     "stored summary.", "input_schema": {"type": "object", "properties": {"video_id": {"type": "string"}},
                                         "required": ["video_id"], "additionalProperties": False}},
    {"name": "get_transcript", "description": "Transcript of one video with [mm:ss] markers (fetched and cached).",
     "input_schema": {"type": "object", "properties": {"video_id": {"type": "string"}},
                      "required": ["video_id"], "additionalProperties": False}},
    {"name": "list_playlists", "description": "Imported playlists with their ids.",
     "input_schema": {"type": "object", "properties": {}, "additionalProperties": False}},
    {"name": "get_profile", "description": "The user's interest profile used for triage, and what the app learned "
     "about their taste from their ratings, comments, playlists and watch history. Call it before recommending.",
     "input_schema": {"type": "object", "properties": {}, "additionalProperties": False}},
    {"name": "get_channel_ratings", "description": "The user's own 0-10 channel ratings and channel comments (read-only; unlisted = unrated).",
     "input_schema": {"type": "object", "properties": {}, "additionalProperties": False}},
    {"name": "propose_changes", "description": "Propose changes to the user's Watch Later for them to review "
     "and approve in the app: remove (from Watch Later), move (to target_playlist, then out of Watch Later) or copy "
     "(to target_playlist). Only videos in Watch Later; a missing playlist is created when applied (e.g. "
     "'yt-purgatory'). Nothing changes on YouTube until the user approves. Confirm the list with the user first.",
     "input_schema": {"type": "object", "properties": {
         "video_ids": {"type": "array", "items": {"type": "string"}},
         "action": {"type": "string", "enum": ["remove", "move", "copy"]},
         "target_playlist": {"type": "string", "description": "playlist title for move/copy"},
         "reason": {"type": "string", "description": "why, shown next to each proposal"}},
         "required": ["video_ids", "action"], "additionalProperties": False}},
    {"name": "list_pending_changes", "description": "Watch Later changes proposed and not yet applied or discarded.",
     "input_schema": {"type": "object", "properties": {}, "additionalProperties": False}},
    {"name": "save_output", "description": "Save a Markdown document (plan, notes, list) to the user's Outputs.",
     "input_schema": {"type": "object", "properties": {"title": {"type": "string"}, "markdown": {"type": "string"}},
                      "required": ["title", "markdown"], "additionalProperties": False}},
    SEARCH_HELP_TOOL,
]


def call_chat_tool(conn, cfg: dict, name: str, args: dict) -> dict:
    match name:
        case "search_videos":
            return search_videos(conn, **args)
        case "semantic_search":
            return semantic_search(conn, cfg, **args)
        case "search_transcripts":
            return search_transcripts(conn, cfg, **args)
        case "get_video":
            return get_video(conn, args["video_id"])
        case "get_transcript":
            return get_transcript(conn, cfg, args["video_id"])
        case "list_playlists":
            return list_playlists(conn)
        case "get_profile":
            return get_profile(conn)
        case "get_channel_ratings":
            return get_channel_ratings(conn)
        case "propose_changes":
            return propose_changes(conn, args["video_ids"], args["action"], args.get("target_playlist", ""),
                                   args.get("reason", ""), "chat")
        case "list_pending_changes":
            return list_pending_changes(conn)
        case "save_output":
            return save_output(conn, args["title"], args["markdown"], "chat")
        case "search_help":
            return search_help(args["query"], args.get("limit", 5))
    return {"error": f"unknown tool {name}"}
