import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS channels (
    id TEXT PRIMARY KEY,                 -- UC... channel id
    title TEXT NOT NULL DEFAULT '',
    priority TEXT NOT NULL DEFAULT 'normal',   -- legacy, unused: migrated to channel_ratings on start
    added_at TEXT NOT NULL,
    last_polled TEXT,
    last_error TEXT
);
CREATE TABLE IF NOT EXISTS videos (
    id TEXT PRIMARY KEY,
    channel_id TEXT DEFAULT '',
    channel_title TEXT DEFAULT '',
    title TEXT NOT NULL DEFAULT '',
    description TEXT DEFAULT '',
    published_at TEXT DEFAULT '',
    duration_s INTEGER,
    is_short INTEGER NOT NULL DEFAULT 0,
    is_live INTEGER NOT NULL DEFAULT 0,
    view_count INTEGER,
    like_count INTEGER,
    comment_count INTEGER,
    tags TEXT DEFAULT '[]',
    meta_source TEXT DEFAULT '',          -- rss | api | ytdlp | playlist
    meta_at TEXT,
    comments_at TEXT,
    first_seen TEXT NOT NULL,
    verdict TEXT,                         -- watch | summary | skip (NULL = not triaged)
    score INTEGER,
    reason TEXT,
    topics TEXT DEFAULT '[]',
    triaged_at TEXT,
    triaged_by TEXT,                      -- rule | model id | mcp
    user_verdict TEXT,                    -- legacy, unused (thumbs up/down, cleared on start)
    status TEXT NOT NULL DEFAULT 'new',   -- new | hidden (legacy saved/done are migrated on start)
    notes TEXT DEFAULT ''                 -- your comment on the video
);
CREATE INDEX IF NOT EXISTS videos_verdict ON videos (verdict, status);
CREATE INDEX IF NOT EXISTS videos_channel ON videos (channel_id);
CREATE TABLE IF NOT EXISTS channel_ratings (  -- your 0-10 rating of a channel, followed or not; no row = unrated
    channel_id TEXT PRIMARY KEY,
    rating INTEGER NOT NULL CHECK (rating BETWEEN 0 AND 10),  -- 0 = auto-skip, 10 = auto-watch, 1-9 = hint to the AI
    rated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS channel_notes (  -- your comment on a channel, followed or not
    channel_id TEXT PRIMARY KEY,
    note TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS channel_listen (  -- your "listenable" default for a channel's videos, followed or not
    channel_id TEXT PRIMARY KEY,
    listenable INTEGER NOT NULL CHECK (listenable IN (0, 1)),  -- 1 = mostly fine as audio, 0 = needs the screen
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS channel_avatars (  -- avatar URL cache for channels you don't follow (URLs only, no files)
    channel_id TEXT PRIMARY KEY,
    thumb TEXT NOT NULL DEFAULT '',       -- '' = looked up, none found
    fetched_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS video_sources (
    video_id TEXT NOT NULL,
    source TEXT NOT NULL,                 -- sub | history | playlist id (WL = Watch Later)
    position INTEGER,
    added_at TEXT NOT NULL,
    PRIMARY KEY (video_id, source)
);
CREATE INDEX IF NOT EXISTS sources_source ON video_sources (source);
CREATE TABLE IF NOT EXISTS playlists (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL DEFAULT '',
    url TEXT NOT NULL,
    item_count INTEGER DEFAULT 0,
    imported_at TEXT
);
CREATE TABLE IF NOT EXISTS comments (
    video_id TEXT NOT NULL,
    comment_id TEXT NOT NULL,
    author TEXT DEFAULT '',
    text TEXT DEFAULT '',
    likes INTEGER DEFAULT 0,
    replies INTEGER DEFAULT 0,
    published_at TEXT DEFAULT '',
    rank INTEGER DEFAULT 0,
    PRIMARY KEY (video_id, comment_id)
);
CREATE TABLE IF NOT EXISTS transcripts (
    video_id TEXT PRIMARY KEY,
    language TEXT DEFAULT '',
    is_generated INTEGER DEFAULT 0,
    snippets TEXT,                        -- JSON [[start_s, text], ...]
    error TEXT,
    fetched_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS summaries (
    video_id TEXT PRIMARY KEY,
    markdown TEXT NOT NULL,
    model TEXT DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS outputs (
    id INTEGER PRIMARY KEY,
    app TEXT NOT NULL,
    title TEXT NOT NULL,
    params TEXT DEFAULT '{}',
    markdown TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY,
    kind TEXT NOT NULL,
    started TEXT NOT NULL,
    finished TEXT,
    ok INTEGER,
    detail TEXT DEFAULT '',
    error TEXT
);
CREATE TABLE IF NOT EXISTS embeddings (    -- one vector per video for semantic search (see embed.py)
    video_id TEXT PRIMARY KEY,
    model TEXT NOT NULL,                  -- re-embedded when the configured model changes
    dim INTEGER NOT NULL,
    text_hash TEXT NOT NULL,              -- hash of the embedded text; re-embedded when it changes
    vec BLOB NOT NULL,                    -- float32, L2-normalised
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS chunks (        -- transcript passages with their own vectors (see embed.py, step 2)
    id INTEGER PRIMARY KEY,
    video_id TEXT NOT NULL,
    seq INTEGER NOT NULL,                 -- order within the video
    start_s REAL NOT NULL,
    end_s REAL NOT NULL,
    text TEXT NOT NULL,                   -- the passage as spoken (the embedded text also has the title in front)
    model TEXT NOT NULL,
    source_at TEXT NOT NULL,              -- transcripts.fetched_at it was cut from; re-chunked when that changes
    vec BLOB NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS chunks_video ON chunks (video_id);
CREATE TABLE IF NOT EXISTS watch_history (  -- your YouTube watch history (Takeout import, yt-dlp sync)
    video_id TEXT NOT NULL,
    watched_at TEXT NOT NULL DEFAULT '',  -- exact time from Takeout (UTC ISO); '' = yt-dlp entry (no timestamp)
    title TEXT NOT NULL DEFAULT '',
    channel_id TEXT NOT NULL DEFAULT '',
    channel_title TEXT NOT NULL DEFAULT '',
    origin TEXT NOT NULL,                 -- takeout | ytdlp
    imported_at TEXT NOT NULL,            -- for yt-dlp entries: when the sync first saw it (approximate watch time)
    PRIMARY KEY (video_id, watched_at)
);
CREATE INDEX IF NOT EXISTS history_time ON watch_history (watched_at);
CREATE INDEX IF NOT EXISTS history_video ON watch_history (video_id);
CREATE INDEX IF NOT EXISTS history_channel ON watch_history (channel_id);
CREATE VIRTUAL TABLE IF NOT EXISTS history_fts USING fts5(  -- full-text search over history, one row per video
    video_id UNINDEXED, title, channel_title, description, tokenize='unicode61 remove_diacritics 2'
);
CREATE TABLE IF NOT EXISTS history_meta (  -- Data API details for history videos (kept apart from `videos`: no triage)
    video_id TEXT PRIMARY KEY,
    available INTEGER NOT NULL,          -- 0 = API returned nothing (removed/private)
    duration_s INTEGER,
    published_at TEXT DEFAULT '',
    category_id TEXT DEFAULT '',
    tags TEXT DEFAULT '[]',
    description TEXT DEFAULT '',
    view_count INTEGER,
    fetched_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS history_progress (  -- YouTube's own progress bar per history video, read by the history sync
    video_id TEXT PRIMARY KEY,
    pct INTEGER NOT NULL CHECK (pct BETWEEN 0 AND 100),  -- how far you got the last time (YouTube's resume point)
    seen_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS history_embeddings (  -- one vector per history video for meaning search (embed.py)
    video_id TEXT PRIMARY KEY,
    model TEXT NOT NULL,
    dim INTEGER NOT NULL,
    text_hash TEXT NOT NULL,
    vec BLOB NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS pending_changes (  -- proposed YouTube playlist changes; nothing runs until you approve
    id INTEGER PRIMARY KEY,
    video_id TEXT NOT NULL,
    action TEXT NOT NULL,                 -- remove (from Watch Later) | move (to target, then out of WL) | copy (to target)
    target_title TEXT NOT NULL DEFAULT '',-- playlist for move/copy; created on YouTube when it does not exist yet
    target_id TEXT NOT NULL DEFAULT '',   -- playlist id once known ('' = look up / create by title when applied)
    reason TEXT NOT NULL DEFAULT '',      -- why it was proposed (filter match, LLM reason)
    proposed_by TEXT NOT NULL,            -- user | chat | mcp
    status TEXT NOT NULL DEFAULT 'proposed',  -- proposed | approved | done | failed | discarded
    step TEXT NOT NULL DEFAULT '',        -- 'added' = a move already added to its target (retry skips the add)
    error TEXT,
    created_at TEXT NOT NULL,
    decided_at TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS pending_open ON pending_changes (video_id, action, target_title)
    WHERE status IN ('proposed', 'approved');
CREATE INDEX IF NOT EXISTS pending_status ON pending_changes (status);
CREATE TABLE IF NOT EXISTS curate_runs (  -- results of the LLM prompt filter on the Watch Later curator page
    id INTEGER PRIMARY KEY,
    prompt TEXT NOT NULL,
    model TEXT NOT NULL DEFAULT '',
    candidates INTEGER NOT NULL DEFAULT 0,
    result TEXT NOT NULL DEFAULT '[]',    -- [{"id", "reason"}] for the videos the model said match
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS not_duplicates (  -- same-title pairs you marked as different videos (a < b)
    a TEXT NOT NULL,
    b TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (a, b)
);
CREATE TABLE IF NOT EXISTS chat_sessions (  -- chat conversations: Chat page (library) and the help assistant (help)
    id INTEGER PRIMARY KEY,
    title TEXT NOT NULL,
    kind TEXT NOT NULL DEFAULT 'library', -- library | help
    model TEXT NOT NULL DEFAULT '',       -- chosen in the chat window; '' = [llm] chat_model
    effort TEXT NOT NULL DEFAULT '',      -- chosen in the chat window; '' = [llm] chat_effort
    provider TEXT NOT NULL DEFAULT '',    -- the provider preset model was picked for; another one ignores it
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS chat_messages (
    id INTEGER PRIMARY KEY,
    session_id INTEGER NOT NULL REFERENCES chat_sessions(id) ON DELETE CASCADE,
    role TEXT NOT NULL,                   -- user | assistant
    content TEXT NOT NULL,
    tools TEXT NOT NULL DEFAULT '[]',     -- [{"name", "input"}] the assistant called for this reply
    model TEXT NOT NULL DEFAULT '',       -- assistant: the model (and effort) that answered, e.g. "claude-opus-5-5 · high"
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS chat_messages_session ON chat_messages (session_id, id);
CREATE TABLE IF NOT EXISTS llm_calls (  -- one row per model request (usage.py); kept when its text is pruned
    id INTEGER PRIMARY KEY,
    created_at TEXT NOT NULL,
    duration_ms INTEGER NOT NULL DEFAULT 0,
    feature TEXT NOT NULL,                -- triage | curate | summary | chat | app:<name> | eval | other
    ref TEXT NOT NULL DEFAULT '',         -- what it was about: video id(s), chat session, playlist
    trigger TEXT NOT NULL DEFAULT 'ui',   -- ui | scheduled | cli
    job TEXT NOT NULL DEFAULT '',         -- background job key or CLI command
    provider TEXT NOT NULL,
    model TEXT NOT NULL,                  -- the model that answered (may differ from config after a fallback)
    input_tokens INTEGER NOT NULL DEFAULT 0,        -- uncached input
    output_tokens INTEGER NOT NULL DEFAULT 0,       -- includes reasoning tokens
    cache_read_tokens INTEGER NOT NULL DEFAULT 0,
    cache_write_tokens INTEGER NOT NULL DEFAULT 0,
    reasoning_tokens INTEGER NOT NULL DEFAULT 0,    -- informational, already counted in output_tokens
    status TEXT NOT NULL,                 -- ok | error
    error TEXT,
    params TEXT NOT NULL DEFAULT '{}'     -- request settings other than the texts (max_tokens, effort, format...)
);
CREATE INDEX IF NOT EXISTS llm_calls_created ON llm_calls (created_at);
CREATE TABLE IF NOT EXISTS llm_texts (  -- prompt/response pieces, zlib-compressed, stored once per content
    hash TEXT PRIMARY KEY,
    data BLOB NOT NULL,
    size INTEGER NOT NULL                 -- uncompressed bytes
);
CREATE TABLE IF NOT EXISTS llm_call_parts (  -- what a call sent (system, tools, messages) and got back (response)
    call_id INTEGER NOT NULL REFERENCES llm_calls(id) ON DELETE CASCADE,
    seq INTEGER NOT NULL,
    role TEXT NOT NULL,
    hash TEXT NOT NULL,
    PRIMARY KEY (call_id, seq)
);
CREATE INDEX IF NOT EXISTS llm_call_parts_hash ON llm_call_parts (hash);
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""

VERDICTS = ["watch", "summary", "skip"]
STATUSES = ["new", "hidden"]
RATING_MUTE, RATING_ALWAYS = 0, 10  # the two channel ratings triage decides by rule, without the AI
WATCH_LATER = "WL"
HISTORY = "history"  # source of videos added from the History page (by rating them or "Add to yt-triage")

DEFAULT_PROFILE = """\
# What I want from YouTube
(Edit this in Settings. The triage model reads it for every batch.)

## Watch (worth my time as a video)
- Great artistic / cinematic value, music performances
- Hands-on skill tutorials I am actively learning (where seeing it matters)

## Summary is enough
- News, announcements, opinion pieces, "X things you didn't know"
- Talks where the ideas matter more than the visuals

## Skip
- Reaction videos, drama, clickbait with little substance
- Topics I don't care about: ...
"""


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def connect(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=30, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.executescript(SCHEMA)
    _migrate(conn)
    return conn


def _migrate(conn):
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(channels)")}
    if "origin" not in cols:  # manual = added here or via CSV; youtube = came from the account sync
        conn.execute("ALTER TABLE channels ADD COLUMN origin TEXT NOT NULL DEFAULT 'manual'")
        conn.commit()
    if "thumb" not in cols:  # channel avatar URL (YouTube CDN)
        conn.execute("ALTER TABLE channels ADD COLUMN thumb TEXT NOT NULL DEFAULT ''")
        conn.commit()
    fcols = {r["name"] for r in conn.execute("PRAGMA table_info(history_fts)")}
    if "description" not in fcols:  # derived index: drop and rebuild with the new column on next use
        conn.execute("DROP TABLE history_fts")
        conn.executescript(SCHEMA)
        conn.commit()
    vcols = {r["name"] for r in conn.execute("PRAGMA table_info(videos)")}
    if "watched_at" not in vcols:  # your own "I watched this" flag; informational only, changes nothing else
        conn.execute("ALTER TABLE videos ADD COLUMN watched_at TEXT")
        conn.commit()
    if "watched_pct" not in vcols:  # how much of it you watched, 1-100 %; NULL = unknown (watch time assumes a default)
        conn.execute("ALTER TABLE videos ADD COLUMN watched_pct INTEGER CHECK (watched_pct BETWEEN 1 AND 100)")
        conn.commit()
    if "user_rating" not in vcols:  # your 0-10 rating of the video; the AI learns from it (taste.py, triage examples)
        conn.execute("ALTER TABLE videos ADD COLUMN user_rating INTEGER CHECK (user_rating BETWEEN 0 AND 10)")
        conn.commit()
    if "user_rated_at" not in vcols:  # when you last set user_rating (NULL for ratings made before this column)
        conn.execute("ALTER TABLE videos ADD COLUMN user_rated_at TEXT")
        conn.commit()
    if "listenable" not in vcols:  # AI guess: fine as audio only (podcast-style) = 1, needs the screen = 0
        conn.execute("ALTER TABLE videos ADD COLUMN listenable INTEGER CHECK (listenable IN (0, 1))")
        conn.commit()
    if "user_listenable" not in vcols:  # your own override of it; NULL = not set (channel default, then AI guess)
        conn.execute("ALTER TABLE videos ADD COLUMN user_listenable INTEGER CHECK (user_listenable IN (0, 1))")
        conn.commit()
    # Saved and Done are gone: Done meant "opened on YouTube" -> watched; Saved -> back to normal. Thumbs are dropped.
    if conn.execute("SELECT 1 FROM videos WHERE status IN ('saved','done') OR user_verdict IS NOT NULL LIMIT 1").fetchone():
        conn.execute("UPDATE videos SET watched_at=coalesce(watched_at, ?) WHERE status='done'", (now(),))
        conn.execute("UPDATE videos SET status='new' WHERE status IN ('saved','done')")
        conn.execute("UPDATE videos SET user_verdict=NULL WHERE user_verdict IS NOT NULL")
        conn.commit()
    if "kind" not in {r["name"] for r in conn.execute("PRAGMA table_info(chat_sessions)")}:
        conn.execute("ALTER TABLE chat_sessions ADD COLUMN kind TEXT NOT NULL DEFAULT 'library'")
        conn.commit()
    if "model" not in {r["name"] for r in conn.execute("PRAGMA table_info(chat_sessions)")}:
        for col in ("model", "effort", "provider"):
            conn.execute(f"ALTER TABLE chat_sessions ADD COLUMN {col} TEXT NOT NULL DEFAULT ''")
        conn.commit()
    if "model" not in {r["name"] for r in conn.execute("PRAGMA table_info(chat_messages)")}:
        conn.execute("ALTER TABLE chat_messages ADD COLUMN model TEXT NOT NULL DEFAULT ''")
        conn.commit()
    pcols = {r["name"] for r in conn.execute("PRAGMA table_info(pending_changes)")}
    if "step" not in pcols:
        conn.execute("ALTER TABLE pending_changes ADD COLUMN step TEXT NOT NULL DEFAULT ''")
        conn.commit()
    # channel priority -> rating: mute = 0, always = 10, normal = unrated. Resetting priority makes this run once.
    if conn.execute("SELECT 1 FROM channels WHERE priority <> 'normal' LIMIT 1").fetchone():
        conn.execute("""INSERT OR IGNORE INTO channel_ratings(channel_id, rating, rated_at)
                        SELECT id, CASE priority WHEN 'mute' THEN 0 ELSE 10 END, ? FROM channels
                        WHERE priority IN ('mute', 'always')""", (now(),))
        conn.execute("UPDATE channels SET priority='normal'")
        conn.commit()


# ── settings ──

def get_setting(conn, key: str, default: str = "") -> str:
    r = conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return r["value"] if r else default


def set_setting(conn, key: str, value: str):
    conn.execute("INSERT INTO settings(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                 (key, value))
    conn.commit()


def profile(conn) -> str:
    return get_setting(conn, "profile", DEFAULT_PROFILE)


# ── channel ratings ──

def channel_rating(conn, channel_id: str) -> int | None:
    r = conn.execute("SELECT rating FROM channel_ratings WHERE channel_id=?", (channel_id,)).fetchone()
    return r["rating"] if r else None


def channel_ratings(conn) -> dict[str, int]:
    return {r["channel_id"]: r["rating"] for r in conn.execute("SELECT channel_id, rating FROM channel_ratings")}


def set_channel_rating(conn, channel_id: str, rating: int | None):
    """rating 0-10, or None to clear it (unrated)."""
    if rating is None:
        conn.execute("DELETE FROM channel_ratings WHERE channel_id=?", (channel_id,))
    else:
        rating = int(rating)
        if not RATING_MUTE <= rating <= RATING_ALWAYS:
            raise ValueError("rating must be 0-10")
        conn.execute("""INSERT INTO channel_ratings(channel_id, rating, rated_at) VALUES(?,?,?)
                        ON CONFLICT(channel_id) DO UPDATE SET rating=excluded.rating, rated_at=excluded.rated_at""",
                     (channel_id, rating, now()))
    conn.commit()


def channel_note(conn, channel_id: str) -> str:
    r = conn.execute("SELECT note FROM channel_notes WHERE channel_id=?", (channel_id,)).fetchone()
    return r["note"] if r else ""


def set_channel_note(conn, channel_id: str, note: str):
    note = (note or "").strip()[:5000]
    if not note:
        conn.execute("DELETE FROM channel_notes WHERE channel_id=?", (channel_id,))
    else:
        conn.execute("""INSERT INTO channel_notes(channel_id, note, updated_at) VALUES(?,?,?)
                        ON CONFLICT(channel_id) DO UPDATE SET note=excluded.note, updated_at=excluded.updated_at""",
                     (channel_id, note, now()))
    conn.commit()


def set_video_rating(conn, vid: str, rating: int | None):
    """Your 0-10 rating of a video (None clears it). The AI learns from it (taste.py, triage examples)."""
    conn.execute("UPDATE videos SET user_rating=?, user_rated_at=? WHERE id=?",
                 (rating, None if rating is None else now(), vid))


# ── listenable ──

_CHANNEL_LISTEN = "(SELECT cl.listenable FROM channel_listen cl WHERE cl.channel_id=v.channel_id)"
# whether a video works as audio only: your own toggle, else the channel default, else the AI guess (NULL = unknown)
LISTEN_SQL = f"coalesce(v.user_listenable, {_CHANNEL_LISTEN}, v.listenable)"
LISTEN_BY_SQL = (f"CASE WHEN v.user_listenable IS NOT NULL THEN 'you' WHEN {_CHANNEL_LISTEN} IS NOT NULL THEN 'channel' "
                 "WHEN v.listenable IS NOT NULL THEN 'ai' END")


def channel_listen(conn, channel_id: str) -> bool | None:
    r = conn.execute("SELECT listenable FROM channel_listen WHERE channel_id=?", (channel_id,)).fetchone()
    return None if r is None else bool(r["listenable"])


def set_channel_listen(conn, channel_id: str, listenable: bool | None):
    """True/False = default for this channel's videos; None = no default (each video's AI guess)."""
    if listenable is None:
        conn.execute("DELETE FROM channel_listen WHERE channel_id=?", (channel_id,))
    else:
        conn.execute("""INSERT INTO channel_listen(channel_id, listenable, updated_at) VALUES(?,?,?)
                        ON CONFLICT(channel_id) DO UPDATE SET listenable=excluded.listenable, updated_at=excluded.updated_at""",
                     (channel_id, int(bool(listenable)), now()))
    conn.commit()


def set_listenable(conn, vid: str, listenable: bool | None):
    """The AI's guess (triage); a no-op for None."""
    if listenable is not None:
        conn.execute("UPDATE videos SET listenable=? WHERE id=?", (int(bool(listenable)), vid))


# ── videos ──

# what the Feed shows by default: not hidden and not watched yet
OPEN_SQL = "v.status='new' AND v.watched_at IS NULL"

VIDEO_FIELDS = ["channel_id", "channel_title", "title", "description", "published_at", "duration_s", "is_short",
                "is_live", "view_count", "like_count", "comment_count", "tags", "meta_source", "meta_at"]


def upsert_video(conn, vid: str, source: str | None = None, position: int | None = None, **fields) -> bool:
    """Insert or update a video; empty/None fields never overwrite stored values. Returns True if new."""
    fields = {k: (json.dumps(v) if k == "tags" and not isinstance(v, str) else v)
              for k, v in fields.items() if k in VIDEO_FIELDS and v not in (None, "")}
    new = conn.execute("SELECT 1 FROM videos WHERE id=?", (vid,)).fetchone() is None
    if new:
        cols = ["id", "first_seen", *fields]
        conn.execute(f"INSERT INTO videos ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})",
                     [vid, now(), *fields.values()])
    elif fields:
        conn.execute(f"UPDATE videos SET {', '.join(f'{k}=?' for k in fields)} WHERE id=?", [*fields.values(), vid])
    if source:
        conn.execute("""INSERT INTO video_sources(video_id, source, position, added_at) VALUES(?,?,?,?)
                        ON CONFLICT(video_id, source) DO UPDATE SET position=excluded.position""",
                     (vid, source, position, now()))
    return new


def set_triage(conn, vid: str, verdict: str, score: int | None, reason: str, topics: list[str] | None, by: str):
    if verdict not in VERDICTS:
        raise ValueError(f"verdict must be one of {VERDICTS}")
    conn.execute("""UPDATE videos SET verdict=?, score=?, reason=?, topics=?, triaged_at=?, triaged_by=? WHERE id=?""",
                 (verdict, score, reason, json.dumps(topics or []), now(), by, vid))


def video(conn, vid: str):
    return conn.execute("SELECT * FROM videos WHERE id=?", (vid,)).fetchone()


def sources_of(conn, vid: str) -> list[str]:
    return [r["source"] for r in conn.execute("SELECT source FROM video_sources WHERE video_id=?", (vid,))]


def comments_of(conn, vid: str, limit: int = 20) -> list[sqlite3.Row]:
    return conn.execute("SELECT * FROM comments WHERE video_id=? ORDER BY rank LIMIT ?", (vid, limit)).fetchall()


def summary_of(conn, vid: str):
    return conn.execute("SELECT * FROM summaries WHERE video_id=?", (vid,)).fetchone()


def save_summary(conn, vid: str, markdown: str, model: str):
    conn.execute("""INSERT INTO summaries(video_id, markdown, model, created_at) VALUES(?,?,?,?)
                    ON CONFLICT(video_id) DO UPDATE SET markdown=excluded.markdown, model=excluded.model,
                    created_at=excluded.created_at""", (vid, markdown, model, now()))
    conn.commit()


def save_output(conn, app: str, title: str, markdown: str, params: dict | None = None) -> int:
    cur = conn.execute("INSERT INTO outputs(app, title, params, markdown, created_at) VALUES(?,?,?,?,?)",
                       (app, title, json.dumps(params or {}), markdown, now()))
    conn.commit()
    return cur.lastrowid


# ── runs ──

def start_run(conn, kind: str) -> int:
    cur = conn.execute("INSERT INTO runs(kind, started) VALUES(?, ?)", (kind, now()))
    conn.commit()
    return cur.lastrowid


def finish_run(conn, run_id: int, ok: bool, detail: str = "", error: str | None = None):
    conn.execute("UPDATE runs SET finished=?, ok=?, detail=?, error=? WHERE id=?",
                 (now(), int(ok), detail, error, run_id))
    conn.commit()


def last_run(conn, kind: str):
    return conn.execute("SELECT * FROM runs WHERE kind=? AND ok=1 ORDER BY id DESC LIMIT 1", (kind,)).fetchone()
