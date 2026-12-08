"""Semantic search, step 1 of RAG: one embedding per video, brute-force cosine similarity in numpy.

Pipeline:  video row -> doc_text() -> embedding vector (float32) -> embeddings table (BLOB)
           query     -> embedding vector -> dot product with every stored vector -> top k video ids

Vectors are L2-normalised before storing, so cosine similarity is a plain dot product. A few thousand vectors fit in
memory easily (3,400 x 384 floats = 5 MB); an index (sqlite-vec, step 3) only starts to matter well beyond that.

Providers ([embed] in config.toml):
  local   fastembed (ONNX, CPU). Downloads the model once into data/models; video text never leaves the machine.
  openai  any OpenAI-compatible /embeddings endpoint (OpenAI, Ollama, ...). Video text is sent to that service.
Both count as AI for the kill switch.

Step 2 adds transcript chunks: a whole transcript is far too long for one vector (the model reads ~512 tokens and a
single vector of a 40-minute talk is a blurry average), so it is cut into overlapping ~200-word windows, each with its
start time. A hit then points to the exact moment: youtu.be/ID?t=754.

Step 3 adds a second search backend, sqlite-vec ([embed] backend). The BLOB tables stay the source of truth; the vec0
tables are a derived index, rebuilt whenever they drift. See `yttriage bench-vectors` for when each one wins."""
import hashlib
import json
import logging
import os
import re
import threading

import httpx
import numpy as np

from . import db, llm
from .config import resolve

log = logging.getLogger(__name__)

DESC_CHARS = 1200      # description is noisy (links, sponsors); keep the top part
SUMMARY_CHARS = 1500
URL = re.compile(r"https?://\S+")


# ── 1. what gets embedded ──

def doc_text(r) -> str:
    """The text that represents one video. Order matters: models truncate long input (bge-small: 512 tokens),
    so the strongest signals (title, topics, triage reason) come first."""
    parts = [r["title"] or "", f"Channel: {r['channel_title']}" if r["channel_title"] else ""]
    topics = json.loads(r["topics"] or "[]")
    if topics:
        parts.append("Topics: " + ", ".join(topics))
    if r["reason"]:
        parts.append(r["reason"])
    if r["summary"]:
        parts.append(r["summary"][:SUMMARY_CHARS])
    desc = URL.sub("", r["description"] or "")
    desc = re.sub(r"\n\s*\n+", "\n", desc).strip()
    if desc:
        parts.append(desc[:DESC_CHARS])
    return "\n".join(p for p in parts if p)


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()[:16]


# ── 2. providers: text -> vectors ──

class LocalEmbedder:
    def __init__(self, model: str):
        from fastembed import TextEmbedding
        cache = resolve("data/models")
        cache.mkdir(parents=True, exist_ok=True)
        self.model_name = model
        self.m = TextEmbedding(model_name=model, cache_dir=str(cache))

    def docs(self, texts: list[str]) -> np.ndarray:
        return np.array(list(self.m.passage_embed(texts, batch_size=64)), dtype=np.float32)

    def query(self, text: str) -> np.ndarray:
        # some models (bge, e5) expect a different prefix for queries than for documents; fastembed adds it
        return np.array(next(iter(self.m.query_embed(text))), dtype=np.float32)


class OpenAIEmbedder:
    def __init__(self, model: str, base_url: str):
        self.model_name = model
        self.url = (base_url or "https://api.openai.com/v1").rstrip("/") + "/embeddings"
        key = os.environ.get("OPENAI_API_KEY", "")
        self.headers = {"Authorization": f"Bearer {key}"} if key else {}

    def _call(self, texts: list[str]) -> np.ndarray:
        out = []
        with httpx.Client(timeout=120) as c:
            for i in range(0, len(texts), 64):
                r = c.post(self.url, headers=self.headers, json={"model": self.model_name, "input": texts[i:i + 64]})
                r.raise_for_status()
                out += [d["embedding"] for d in sorted(r.json()["data"], key=lambda d: d["index"])]
        return np.array(out, dtype=np.float32)

    def docs(self, texts: list[str]) -> np.ndarray:
        return self._call(texts)

    def query(self, text: str) -> np.ndarray:
        return self._call([text])[0]


_embedder = None
_embedder_lock = threading.Lock()


def embedder(cfg: dict):
    """One model instance per process (loading it takes a second or two)."""
    global _embedder
    e = cfg["embed"]
    with _embedder_lock:
        if _embedder is None or _embedder.model_name != e["model"]:
            _embedder = (OpenAIEmbedder(e["model"], e["base_url"]) if e["provider"] == "openai"
                         else LocalEmbedder(e["model"]))
        return _embedder


def _normalise(m: np.ndarray) -> np.ndarray:
    n = np.linalg.norm(m, axis=-1, keepdims=True)
    return m / np.where(n == 0, 1, n)


# ── 3. indexing: embed what is missing or changed ──

ROWS_SQL = """SELECT v.id, v.title, v.channel_title, v.topics, v.reason, v.description, m.markdown AS summary,
                     e.text_hash, e.model AS e_model
              FROM videos v LEFT JOIN summaries m ON m.video_id=v.id LEFT JOIN embeddings e ON e.video_id=v.id"""


def index(conn, cfg: dict, progress=None, limit: int | None = None) -> dict:
    """Embed videos that have no vector yet, whose text changed (new summary, re-triage) or that were embedded with
    another model. Safe to run any time; unchanged videos cost nothing."""
    llm.guard(cfg)
    model = cfg["embed"]["model"]
    todo = []
    for r in conn.execute(ROWS_SQL):
        text = doc_text(r)
        h = _hash(text)
        if r["text_hash"] != h or r["e_model"] != model:
            todo.append((r["id"], text, h))
    if limit:
        todo = todo[:limit]
    if not todo:
        return {"embedded": 0}
    e = embedder(cfg)
    step = 256
    for i in range(0, len(todo), step):
        llm.guard(cfg)  # stop between chunks if AI was switched off meanwhile
        chunk = todo[i:i + step]
        if progress:
            progress(f"embedding videos {i + 1}-{i + len(chunk)} of {len(todo)}")
        vecs = _normalise(e.docs([t for _, t, _ in chunk]))
        conn.executemany(
            """INSERT INTO embeddings(video_id, model, dim, text_hash, vec, created_at) VALUES(?,?,?,?,?,?)
               ON CONFLICT(video_id) DO UPDATE SET model=excluded.model, dim=excluded.dim,
               text_hash=excluded.text_hash, vec=excluded.vec, created_at=excluded.created_at""",
            [(vid, model, len(v), h, v.tobytes(), db.now()) for (vid, _, h), v in zip(chunk, vecs)])
        conn.commit()
    _cache.pop("embeddings", None)
    return {"embedded": len(todo), "model": model}


# ── 4. search: query vector . every stored vector ──

_cache: dict = {}  # {table: {"key": (model, count, last created_at), "ids": [...], "matrix": ndarray}}
TABLE_KEY = {"embeddings": "video_id", "chunks": "id", "history_embeddings": "video_id"}


def _matrix(conn, model: str, table: str = "embeddings") -> tuple[list, np.ndarray]:
    """All vectors of one table as a matrix, rebuilt only when the table changed."""
    col = TABLE_KEY[table]
    key = tuple(conn.execute(f"SELECT ?, count(*), max(created_at) FROM {table} WHERE model=?",
                             (model, model)).fetchone())
    c = _cache.setdefault(table, {})
    if c.get("key") != key:
        rows = conn.execute(f"SELECT {col}, vec FROM {table} WHERE model=?", (model,)).fetchall()
        c.update(key=key, ids=[r[0] for r in rows],
                 matrix=np.vstack([np.frombuffer(r[1], dtype=np.float32) for r in rows]) if rows
                 else np.zeros((0, 1), dtype=np.float32))
    return c["ids"], c["matrix"]


def search(conn, cfg: dict, query: str, allowed: set[str] | None = None, k: int = 20) -> list[tuple[str, float]]:
    """[(video_id, similarity)] best first. allowed: restrict to these ids (filters applied in SQL first)."""
    llm.guard(cfg)
    if cfg["embed"].get("backend") == "sqlite-vec":
        q = _normalise(embedder(cfg).query(query))
        return [(vid, sim) for vid, sim in _vec_search(conn, cfg, "videos", q, k, allowed)]
    ids, m = _matrix(conn, cfg["embed"]["model"])
    if not ids:
        return []
    q = _normalise(embedder(cfg).query(query))
    scores = m @ q
    order = np.argsort(-scores)
    out = []
    for i in order:
        if allowed is None or ids[i] in allowed:
            out.append((ids[i], float(scores[i])))
            if len(out) >= k:
                break
    return out


# ── 5. transcript chunks (step 2) ──

CHUNK_WORDS = 200     # ~260 tokens: fits the model's 512-token window with room for the title header
OVERLAP_WORDS = 40    # a sentence cut at a boundary still appears whole in one of the two chunks


def chunk_transcript(snippets: list[list]) -> list[dict]:
    """[[start_s, text], ...] -> [{"start_s", "end_s", "text"}]. Windows are built from whole caption snippets, so
    every chunk starts at a real timestamp; consecutive windows share ~OVERLAP_WORDS words."""
    out, i, n = [], 0, len(snippets)
    while i < n:
        words, j = 0, i
        while j < n and (words < CHUNK_WORDS or j == i):
            words += len(snippets[j][1].split())
            j += 1
        out.append({"start_s": snippets[i][0], "end_s": snippets[j - 1][0],
                    "text": " ".join(t for _, t in snippets[i:j]).strip()})
        if j >= n:
            break
        back, k = 0, j  # step back from the end until ~OVERLAP_WORDS are repeated, but always move forward
        while k - 1 > i and back < OVERLAP_WORDS:
            k -= 1
            back += len(snippets[k][1].split())
        i = max(k, i + 1)
    return out


def chunk_header(title: str, channel: str) -> str:
    """Prepended to every chunk before embedding (not stored): a passage saying "so then we tighten it" means
    nothing alone; with the title in front, the vector knows it is about, say, bike brakes."""
    return f"{title} ({channel})\n" if channel else f"{title}\n"


def index_transcripts(conn, cfg: dict, progress=None) -> dict:
    """Chunk and embed every stored transcript that has no chunks yet for this model (or was fetched again)."""
    llm.guard(cfg)
    model = cfg["embed"]["model"]
    rows = conn.execute("""SELECT t.video_id, t.snippets, t.fetched_at, v.title, v.channel_title FROM transcripts t
                           JOIN videos v ON v.id=t.video_id
                           WHERE t.snippets IS NOT NULL AND NOT EXISTS (
                             SELECT 1 FROM chunks c WHERE c.video_id=t.video_id AND c.model=? AND c.source_at=t.fetched_at)""",
                        (model,)).fetchall()
    if not rows:
        return {"transcripts": 0, "chunks": 0}
    e, total = embedder(cfg), 0
    for n, r in enumerate(rows, 1):
        llm.guard(cfg)
        if progress:
            progress(f"embedding transcript {n} of {len(rows)}")
        chunks = chunk_transcript(json.loads(r["snippets"]))
        if not chunks:
            continue
        head = chunk_header(r["title"] or "", r["channel_title"] or "")
        vecs = _normalise(e.docs([head + c["text"] for c in chunks]))
        conn.execute("DELETE FROM chunks WHERE video_id=?", (r["video_id"],))
        conn.executemany("""INSERT INTO chunks(video_id, seq, start_s, end_s, text, model, source_at, vec, created_at)
                            VALUES(?,?,?,?,?,?,?,?,?)""",
                         [(r["video_id"], i, c["start_s"], c["end_s"], c["text"], model, r["fetched_at"],
                           v.tobytes(), db.now()) for i, (c, v) in enumerate(zip(chunks, vecs))])
        conn.commit()
        total += len(chunks)
    _cache.pop("chunks", None)
    return {"transcripts": len(rows), "chunks": total}


def index_all(conn, cfg: dict, progress=None) -> dict:
    return {**index(conn, cfg, progress), **index_transcripts(conn, cfg, progress)}


def search_chunks(conn, cfg: dict, query: str, allowed: set[str] | None = None, k: int = 10,
                  per_video: int = 2, video_id: str = "") -> list[dict]:
    """Best transcript passages: [{"chunk_id", "video_id", "start_s", "similarity"}]. At most per_video hits from one
    video, so a single long video can't fill the whole result list."""
    llm.guard(cfg)
    if cfg["embed"].get("backend") == "sqlite-vec":
        q = _normalise(embedder(cfg).query(query))
        return [{"chunk_id": cid, "video_id": vid, "similarity": sim}
                for cid, vid, sim in _vec_search(conn, cfg, "chunks", q, k, allowed, per_video, video_id)]
    ids, m = _matrix(conn, cfg["embed"]["model"], "chunks")
    if not ids:
        return []
    owner = dict(conn.execute("SELECT id, video_id FROM chunks WHERE model=?", (cfg["embed"]["model"],)).fetchall())
    scores = m @ _normalise(embedder(cfg).query(query))
    out, seen = [], {}
    for i in np.argsort(-scores):
        vid = owner.get(ids[i])
        if vid is None or (allowed is not None and vid not in allowed) or seen.get(vid, 0) >= per_video:
            continue
        seen[vid] = seen.get(vid, 0) + 1
        out.append({"chunk_id": ids[i], "video_id": vid, "similarity": float(scores[i])})
        if len(out) >= k:
            break
    return out


# ── 6. sqlite-vec backend (step 3) ──
#
# vec0 is an exhaustive scan in C over vectors stored in SQLite: no load step and no per-process RAM copy, but each
# query reads every vector from disk/page cache, so on a few thousand vectors numpy in memory is faster.
#
# The hard part of any vector index is filtering. "Top 10 among open videos from my Watch Later" can be done two ways:
#   pre-filter   take the allowed rows first, score only those            -> exact, cost grows with the allowed set
#   post-filter  ask the index for the top K', drop disallowed hits, retry with a bigger K' if too few remain
#                -> cheap when most rows are allowed, wasteful (or impossible past k=4096) when few are
# vec0 can pre-filter inside the scan only on its own columns with = != < > (no IN, no joins). Our filters (status IN,
# playlist membership) don't fit, so: small allowed set -> pre-filter with vec_distance_cosine() on the BLOB table;
# large -> KNN + post-filter. Searching inside one video uses vec0's own video_id column (true in-index pre-filter).

VEC_K_MAX = 4096           # sqlite-vec's limit for k in one KNN query
PREFILTER_SHARE = 0.25     # allowed set below this share of all rows -> pre-filter

VEC = {"videos": {"src": "embeddings", "src_id": "video_id", "vt": "vec_videos", "vt_id": "video_id"},
       "chunks": {"src": "chunks", "src_id": "id", "vt": "vec_chunks", "vt_id": "chunk_id"}}


def _vec_load(conn):
    try:
        conn.execute("SELECT vec_version()")
    except Exception:  # noqa: BLE001 - not loaded on this connection yet
        import sqlite_vec
        conn.enable_load_extension(True)
        sqlite_vec.load(conn)
        conn.enable_load_extension(False)


def _vec_sync(conn, cfg: dict, kind: str) -> int:
    """Make the vec0 table mirror the BLOB table for the current model; returns the row count. Rebuilds from scratch
    when the model or row set changed (a few seconds per 100k rows)."""
    _vec_load(conn)
    t, model = VEC[kind], cfg["embed"]["model"]
    n, last, dim = conn.execute(f"SELECT count(*), max(created_at), max(dim) FROM {t['src']} WHERE model=?"
                                if kind == "videos" else
                                f"SELECT count(*), max(created_at), length(max(vec))/4 FROM {t['src']} WHERE model=?",
                                (model,)).fetchone()
    stamp = f"{model}|{n}|{last}"
    if db.get_setting(conn, "vec_" + kind) == stamp:
        return n
    conn.execute(f"DROP TABLE IF EXISTS {t['vt']}")
    if n:
        extra = "video_id text," if kind == "chunks" else ""  # metadata column: filterable inside the scan
        key = "chunk_id integer primary key" if kind == "chunks" else "video_id text primary key"
        conn.execute(f"CREATE VIRTUAL TABLE {t['vt']} USING vec0({key}, {extra} "
                     f"embedding float[{dim}] distance_metric=cosine)")
        cols = "chunk_id, video_id, embedding" if kind == "chunks" else "video_id, embedding"
        sel = "id, video_id, vec" if kind == "chunks" else "video_id, vec"
        conn.execute(f"INSERT INTO {t['vt']}({cols}) SELECT {sel} FROM {t['src']} WHERE model=?", (model,))
    db.set_setting(conn, "vec_" + kind, stamp)  # commits
    log.info("vec index %s rebuilt: %d rows", kind, n)
    return n


def _vec_search(conn, cfg: dict, kind: str, q: np.ndarray, k: int, allowed: set[str] | None,
                per_video: int = 0, video_id: str = "") -> list[tuple]:
    """videos: [(video_id, sim)]; chunks: [(chunk_id, video_id, sim)]. Similarity = 1 - cosine distance."""
    total = _vec_sync(conn, cfg, kind)
    if not total:
        return []
    t, qb, model = VEC[kind], q.astype(np.float32).tobytes(), cfg["embed"]["model"]
    out, seen = [], {}

    def take(rows) -> bool:  # add accepted rows; True when full
        for r in rows:
            vid = r[1] if kind == "chunks" else r[0]
            if (allowed is not None and vid not in allowed) or any(x[0] == r[0] for x in out):
                continue
            if per_video and seen.get(vid, 0) >= per_video:
                continue
            seen[vid] = seen.get(vid, 0) + 1
            out.append((*r[:-1], 1 - r[-1]))
            if len(out) >= k:
                return True
        return False

    vid_cols = "id, video_id" if kind == "chunks" else "video_id"
    if allowed is not None and len(allowed) < PREFILTER_SHARE * total and not video_id:
        # pre-filter: exact distances for the allowed rows only, straight from the BLOB table
        take(conn.execute(f"""SELECT {vid_cols}, vec_distance_cosine(vec, ?) AS d FROM {t['src']}
                              WHERE model=? AND video_id IN (SELECT value FROM json_each(?)) ORDER BY d""",
                          (qb, model, json.dumps(sorted(allowed)))))
        return out
    # KNN + post-filter, growing K' until enough hits survive the filter
    cols = "chunk_id, video_id" if kind == "chunks" else "video_id"
    where = " AND video_id = ?" if video_id else ""
    kk = min(total, VEC_K_MAX, max(k * 4, 50))
    while True:
        out.clear(), seen.clear()
        rows = conn.execute(f"SELECT {cols}, distance FROM {t['vt']} WHERE embedding MATCH ? AND k = ?{where}",
                            (qb, kk, *([video_id] if video_id else []))).fetchall()
        if take(rows) or kk >= min(total, VEC_K_MAX):
            return out
        kk = min(total, VEC_K_MAX, kk * 4)


# ── 6. watch history (separate table: history videos are not in `videos` and never triaged) ──

HISTORY_SQL = """SELECT h.video_id, max(CASE WHEN h.title LIKE 'https://%' THEN '' ELSE h.title END) AS title,
                        max(h.channel_title) AS channel_title, m.tags, m.description, e.text_hash, e.model AS e_model
                 FROM watch_history h LEFT JOIN history_meta m ON m.video_id=h.video_id
                 LEFT JOIN history_embeddings e ON e.video_id=h.video_id GROUP BY h.video_id"""


HISTORY_DESC_CHARS = 200  # (tags capped at 150 chars too) CPU cost grows steeply with length (measured with bge-small: title only ~180 docs/s,
                          # +200 chars ~45/s, +600 chars ~12/s). Full-text search already covers 1,000 chars.


def history_doc_text(r) -> str:
    from .core import history_doc_extra
    head = [r["title"], f"Channel: {r['channel_title']}" if r["channel_title"] else ""]
    return "\n".join(p for p in (*head, history_doc_extra(r["tags"], r["description"], HISTORY_DESC_CHARS, 150)) if p)


def index_history(conn, cfg: dict, progress=None, limit: int | None = None) -> dict:
    """Embed history videos with no vector yet or whose text changed (e.g. details looked up since). Videos without
    a title (removed/private, nothing known) are skipped: there is nothing to search by."""
    llm.guard(cfg)
    model = cfg["embed"]["model"]
    todo = []
    for r in conn.execute(HISTORY_SQL):
        if not r["title"]:
            continue
        text = history_doc_text(r)
        h = _hash(text)
        if r["text_hash"] != h or r["e_model"] != model:
            todo.append((r["video_id"], text, h))
    if limit:
        todo = todo[:limit]
    if not todo:
        return {"history_embedded": 0}
    e = embedder(cfg)
    step = 512
    for i in range(0, len(todo), step):
        llm.guard(cfg)
        chunk = todo[i:i + step]
        if progress:
            progress(f"embedding history {i + 1:,}–{i + len(chunk):,} of {len(todo):,}")
        vecs = _normalise(e.docs([t for _, t, _ in chunk]))
        conn.executemany(
            """INSERT INTO history_embeddings(video_id, model, dim, text_hash, vec, created_at) VALUES(?,?,?,?,?,?)
               ON CONFLICT(video_id) DO UPDATE SET model=excluded.model, dim=excluded.dim,
               text_hash=excluded.text_hash, vec=excluded.vec, created_at=excluded.created_at""",
            [(vid, model, len(v), h, v.tobytes(), db.now()) for (vid, _, h), v in zip(chunk, vecs)])
        conn.commit()
    _cache.pop("history_embeddings", None)
    return {"history_embedded": len(todo), "model": model}


def search_history(conn, cfg: dict, query: str, allowed: set[str] | None = None,
                   k: int = 200) -> list[tuple[str, float]]:
    """[(video_id, similarity)] best first over history vectors (numpy; ~50k x 384 floats = 75 MB in memory)."""
    llm.guard(cfg)
    ids, m = _matrix(conn, cfg["embed"]["model"], "history_embeddings")
    if not ids:
        return []
    scores = m @ _normalise(embedder(cfg).query(query))
    out = []
    for i in np.argsort(-scores):
        if allowed is None or ids[i] in allowed:
            out.append((ids[i], float(scores[i])))
            if len(out) >= k:
                break
    return out
