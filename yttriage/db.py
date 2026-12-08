import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS channels (
    id TEXT PRIMARY KEY,                 -- UC... channel id
    title TEXT NOT NULL DEFAULT '',
    priority TEXT NOT NULL DEFAULT 'normal',   -- always | normal | mute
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
    user_verdict TEXT,                    -- up | down (feedback for triage)
    status TEXT NOT NULL DEFAULT 'new',   -- new | saved | done | hidden
    notes TEXT DEFAULT ''
);
CREATE INDEX IF NOT EXISTS videos_verdict ON videos (verdict, status);
CREATE INDEX IF NOT EXISTS videos_channel ON videos (channel_id);
CREATE TABLE IF NOT EXISTS channel_avatars (  -- avatar URL cache for channels you don't follow (URLs only, no files)
    channel_id TEXT PRIMARY KEY,
    thumb TEXT NOT NULL DEFAULT '',       -- '' = looked up, none found
    fetched_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS video_sources (
    video_id TEXT NOT NULL,
    source TEXT NOT NULL,                 -- sub | playlist id (WL = Watch Later)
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
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""

VERDICTS = ["watch", "summary", "skip"]
STATUSES = ["new", "saved", "done", "hidden"]
PRIORITIES = ["always", "normal", "mute"]
WATCH_LATER = "WL"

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
    vcols = {r["name"] for r in conn.execute("PRAGMA table_info(videos)")}
    if "watched_at" not in vcols:  # your own "I watched this" flag; informational only, changes nothing else
        conn.execute("ALTER TABLE videos ADD COLUMN watched_at TEXT")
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


# ── videos ──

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
