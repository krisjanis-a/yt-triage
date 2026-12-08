"""Hybrid search (RAG step 4): keyword search (SQLite FTS5, BM25) fused with vector search (embed.py).

Why both: embeddings match meaning ("fix squeaky brakes" finds "brake pad noise") but blur exact tokens: names, error
codes, version numbers and acronyms ("E0502", "RP2040", "Ableton 12") land near anything similar-looking. BM25 is the
reverse: exact tokens, rare words weigh most, no idea of meaning. Each catches what the other misses.

Fusion: the two scores can't be added (cosine 0..1 vs BM25 unbounded, and their spreads differ per query), so
Reciprocal Rank Fusion uses only ranks: score(d) = sum over lists of 1 / (RRF_K + rank). A document ranked well in
both lists beats one ranked first in only one; RRF_K = 60 (the value from the original paper) flattens the gap between
rank 1 and rank 5 so one list can't dominate.

The keyword index needs no model, so with AI switched off, hybrid search degrades to keyword search instead of failing.
"""
import json
import logging
import re

from . import db, embed, llm

log = logging.getLogger(__name__)

RRF_K = 60
DEPTH = 50           # hits each list contributes before fusion; deeper = more recall, slower
FTS_VERSION = "1"    # bump when columns or tokenizer change: forces a rebuild
TOKENIZE = "porter unicode61 remove_diacritics 2"   # porter: "repairing" matches "repair"
# bm25 weight per column (video_id, title, channel, topics, body): a word in the title says more than one in the body
VIDEO_WEIGHTS = (0, 4.0, 2.0, 3.0, 1.0)

STOP = frozenset("""a an and are as at be but by can do does for from how i if in into is it its me my of on or so
that the their there this to was we what when where which who why will with you your about video videos""".split())


# ── 1. the keyword index ──
#
# Same text the embedder sees, but complete: FTS has no 512-token window, so the full description and summary are
# indexed. Rebuilt when the source tables change (cheap stamp check per query, rebuild ~0.1 s per few thousand rows).

def _stamp(conn, kind: str) -> str:
    if kind == "videos":
        a = conn.execute("SELECT count(*), max(first_seen), max(triaged_at), max(meta_at) FROM videos").fetchone()
        b = conn.execute("SELECT count(*), max(created_at) FROM summaries").fetchone()
        return f"{FTS_VERSION}|{tuple(a)}|{tuple(b)}"
    return f"{FTS_VERSION}|{tuple(conn.execute('SELECT count(*), max(created_at) FROM chunks').fetchone())}"


def sync(conn, kind: str) -> bool:
    """Make fts_<kind> mirror its source; True when it was rebuilt."""
    table = "fts_" + kind
    stamp, old = _stamp(conn, kind), db.get_setting(conn, table)
    if old == stamp:
        return False
    if old.split("|")[0] != FTS_VERSION:
        conn.execute(f"DROP TABLE IF EXISTS {table}")
    if kind == "videos":
        conn.execute(f"""CREATE VIRTUAL TABLE IF NOT EXISTS fts_videos USING fts5(
                           video_id UNINDEXED, title, channel, topics, body, tokenize='{TOKENIZE}')""")
        rows = conn.execute("""SELECT v.id, v.title, v.channel_title, v.topics, v.reason, v.description,
                                      m.markdown AS summary
                               FROM videos v LEFT JOIN summaries m ON m.video_id=v.id""").fetchall()
        conn.execute("DELETE FROM fts_videos")  # opens the transaction: readers see old or new, never empty
        conn.executemany("INSERT INTO fts_videos VALUES (?,?,?,?,?)", (
            (r["id"], r["title"] or "", r["channel_title"] or "", " ".join(json.loads(r["topics"] or "[]")),
             "\n".join(x for x in (r["reason"], r["summary"], embed.URL.sub("", r["description"] or "")) if x))
            for r in rows))
    else:
        conn.execute(f"""CREATE VIRTUAL TABLE IF NOT EXISTS fts_chunks USING fts5(
                           text, chunk_id UNINDEXED, video_id UNINDEXED, tokenize='{TOKENIZE}')""")
        conn.execute("DELETE FROM fts_chunks")
        conn.execute("INSERT INTO fts_chunks(text, chunk_id, video_id) SELECT text, id, video_id FROM chunks")
    db.set_setting(conn, table, stamp)  # commits
    log.info("keyword index %s rebuilt", kind)
    return True


def fts_query(text: str) -> str:
    """Plain words -> a safe FTS5 query. "quoted phrases" stay phrases; other words are OR-ed, so a long
    natural-language question still matches documents that contain only some of its words (BM25 ranks those with
    more and rarer words first). Every term is quoted, so user input can't inject FTS syntax (AND, NEAR, col:)."""
    phrases = [p.strip() for p in re.findall(r'"([^"]*)"', text) if p.strip()]
    words = re.findall(r"\w+", re.sub(r'"[^"]*"', " ", text).lower())
    terms = [w for w in words if w not in STOP] or words   # all stopwords ("the who") -> keep them
    parts = [f'"{p}"' for p in phrases] + [f'"{t}"' for t in dict.fromkeys(terms)]
    return " OR ".join(parts)


def keyword(conn, kind: str, query: str, allowed: set[str] | None = None, k: int = DEPTH,
            video_id: str = "") -> list[tuple]:
    """BM25 ranking. videos: [(video_id, bm25)]; chunks: [(chunk_id, video_id, bm25)]. Lower bm25 = better."""
    q = fts_query(query)
    if not q:
        return []
    sync(conn, kind)
    where, args = [f"fts_{kind} MATCH ?"], [q]
    if allowed is not None:
        where.append("video_id IN (SELECT value FROM json_each(?))")
        args.append(json.dumps(sorted(allowed)))
    if video_id:
        where.append("video_id = ?")
        args.append(video_id)
    if kind == "videos":
        cols, rank = "video_id", f"bm25(fts_videos, {', '.join(map(str, VIDEO_WEIGHTS))})"
    else:
        cols, rank = "chunk_id, video_id", "bm25(fts_chunks)"
    rows = conn.execute(f"SELECT {cols}, {rank} AS s FROM fts_{kind} WHERE {' AND '.join(where)} ORDER BY s LIMIT ?",
                        (*args, k)).fetchall()
    return [tuple(r) if kind == "videos" else (int(r[0]), r[1], r[2]) for r in rows]


# ── 2. fusion ──

def rrf(lists: dict[str, list]) -> list[tuple]:
    """{"vector": [id, ...], "keyword": [id, ...]} -> [(id, score, {list: rank})] best first."""
    score: dict = {}
    ranks: dict = {}
    for name, ids in lists.items():
        for rank, i in enumerate(ids, 1):
            score[i] = score.get(i, 0.0) + 1.0 / (RRF_K + rank)
            ranks.setdefault(i, {})[name] = rank
    return sorted(((i, s, ranks[i]) for i, s in score.items()), key=lambda x: -x[1])


def _match(r: dict) -> str:
    return "both" if len(r) == 2 else next(iter(r))


MODES = ("hybrid", "vector", "keyword")


def search(conn, cfg: dict, query: str, allowed: set[str] | None = None, k: int = 20,
           mode: str = "hybrid") -> tuple[list[dict], str]:
    """Videos: ([{"video_id", "score", "match", "similarity"?}], note) best first. mode: hybrid | vector | keyword."""
    vec, kw, note = [], [], ""
    if mode in ("hybrid", "vector"):
        try:
            vec = embed.search(conn, cfg, query, allowed, k if mode == "vector" else max(k, DEPTH))
        except llm.LLMDisabled:
            if mode == "vector":
                raise
            note = "AI is off, so only the keyword half ran (exact words, no meaning)"
    if mode in ("hybrid", "keyword"):
        kw = keyword(conn, "videos", query, allowed, k if mode == "keyword" else max(k, DEPTH))
    sim = dict(vec)
    fused = rrf({"vector": [v for v, _ in vec], "keyword": [v for v, _ in kw]})[:k]
    return [{"video_id": vid, "score": s, "match": _match(r), **({"similarity": sim[vid]} if vid in sim else {})}
            for vid, s, r in fused], note


def search_chunks(conn, cfg: dict, query: str, allowed: set[str] | None = None, k: int = 10, per_video: int = 2,
                  video_id: str = "", mode: str = "hybrid") -> tuple[list[dict], str]:
    """Transcript passages: ([{"chunk_id", "video_id", "score", "match", "similarity"?}], note). The per-video cap is
    applied after fusion, so both lists compete for the slots first."""
    depth = max(k * per_video, DEPTH)
    vec, kw, note = [], [], ""
    if mode in ("hybrid", "vector"):
        try:
            vec = embed.search_chunks(conn, cfg, query, allowed, depth, per_video=depth, video_id=video_id)
        except llm.LLMDisabled:
            if mode == "vector":
                raise
            note = "AI is off, so only the keyword half ran (exact words, no meaning)"
    if mode in ("hybrid", "keyword"):
        kw = keyword(conn, "chunks", query, allowed, depth, video_id)
    owner = {h["chunk_id"]: h["video_id"] for h in vec} | {c: v for c, v, _ in kw}
    sim = {h["chunk_id"]: h["similarity"] for h in vec}
    out, seen = [], {}
    for cid, s, r in rrf({"vector": [h["chunk_id"] for h in vec], "keyword": [c for c, _, _ in kw]}):
        vid = owner[cid]
        if seen.get(vid, 0) >= per_video:
            continue
        seen[vid] = seen.get(vid, 0) + 1
        out.append({"chunk_id": cid, "video_id": vid, "score": s, "match": _match(r),
                    **({"similarity": sim[cid]} if cid in sim else {})})
        if len(out) >= k:
            break
    return out, note
