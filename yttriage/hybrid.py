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

from . import db, embed, llm, rerank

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
AI_OFF = "AI is off, so only the keyword half ran (exact words, no meaning)"


def _join(*notes: str) -> str:
    return "; ".join(n for n in notes if n)


def _retrieve(conn, cfg: dict, kind: str, query: str, allowed, n: int, mode: str, video_id: str = ""):
    """Both retrieval lists, n deep each, fused. -> ([(id, rrf score, ranks)], {id: similarity}, {id: video_id}, note)"""
    vec, kw, note = [], [], ""
    if mode in ("hybrid", "vector"):
        try:
            if kind == "videos":
                vec = [{"id": v, "video_id": v, "similarity": s} for v, s in embed.search(conn, cfg, query, allowed, n)]
            else:
                vec = [{"id": h["chunk_id"], **h} for h in
                       embed.search_chunks(conn, cfg, query, allowed, n, per_video=n, video_id=video_id)]
        except llm.LLMDisabled:
            if mode == "vector":
                raise
            note = AI_OFF
    if mode in ("hybrid", "keyword"):
        kw = [(r[0], r[0] if kind == "videos" else r[1]) for r in keyword(conn, kind, query, allowed, n, video_id)]
    owner = {h["id"]: h["video_id"] for h in vec} | dict(kw)
    sim = {h["id"]: h["similarity"] for h in vec}
    return rrf({"vector": [h["id"] for h in vec], "keyword": [i for i, _ in kw]}), sim, owner, note


def _texts(conn, kind: str, ids: list) -> list[str]:
    """What the cross-encoder reads: the embedded video text (cut) or the chunk with its title header."""
    q = ",".join("?" * len(ids))
    if kind == "videos":
        rows = {r["id"]: r for r in conn.execute(embed.ROWS_SQL + f" WHERE v.id IN ({q})", ids)}
        return [embed.doc_text(rows[i])[:rerank.VIDEO_CHARS] if i in rows else "" for i in ids]
    rows = {r[0]: embed.chunk_header(r[1] or "", r[2] or "") + r[3] for r in conn.execute(
        f"SELECT c.id, v.title, v.channel_title, c.text FROM chunks c JOIN videos v ON v.id=c.video_id "
        f"WHERE c.id IN ({q})", ids)}
    return [rows.get(i, "") for i in ids]


def _rerank(conn, cfg: dict, kind: str, query: str, items: list[dict]) -> tuple[list[dict], str]:
    """Re-order candidates by cross-encoder relevance; adds "relevance" to each."""
    if not items:
        return items, ""
    try:
        scores = rerank.score(cfg, query, _texts(conn, kind, [it["id"] for it in items]))
    except llm.LLMDisabled:
        return items, "not reranked (AI is off)"
    for it, sc in zip(items, scores):
        it["relevance"] = sc
    items.sort(key=lambda it: -it["relevance"])
    best = items[0]["relevance"]
    if best < rerank.NO_MATCH_BELOW:
        return items, f"nothing looks clearly relevant (best reranker score {best:.1f}); the library may not cover this"
    return items, ""


def _use_rerank(cfg: dict, flag: bool | None) -> bool:
    return cfg["rerank"]["enabled"] if flag is None else flag


def _item(i, s: float, r: dict, sim: dict, owner: dict) -> dict:
    return {"id": i, "video_id": owner[i], "score": s, "match": _match(r),
            **({"similarity": sim[i]} if i in sim else {})}


def search(conn, cfg: dict, query: str, allowed: set[str] | None = None, k: int = 20, mode: str = "hybrid",
           use_rerank: bool | None = None) -> tuple[list[dict], str]:
    """Videos: ([{"video_id", "score", "match", "similarity"?, "relevance"?}], note) best first.
    mode: hybrid | vector | keyword. use_rerank: None = [rerank] enabled in config."""
    rr = _use_rerank(cfg, use_rerank)
    n = max(k, cfg["rerank"]["candidates"]) if rr else k
    fused, sim, owner, note = _retrieve(conn, cfg, "videos", query, allowed, max(n, DEPTH) if mode == "hybrid" else n,
                                        mode)
    items = [_item(i, s, r, sim, owner) for i, s, r in fused[:n]]
    if rr:
        items, rnote = _rerank(conn, cfg, "videos", query, items)
        note = _join(note, rnote)
    return items[:k], note


def _cap(items: list[dict], per_video: int, k: int) -> list[dict]:
    out, seen = [], {}
    for it in items:
        if seen.get(it["video_id"], 0) < per_video:
            seen[it["video_id"]] = seen.get(it["video_id"], 0) + 1
            out.append(it)
            if len(out) >= k:
                break
    return out


def search_chunks(conn, cfg: dict, query: str, allowed: set[str] | None = None, k: int = 10, per_video: int = 2,
                  video_id: str = "", mode: str = "hybrid", use_rerank: bool | None = None) -> tuple[list[dict], str]:
    """Transcript passages: ([{"chunk_id", "video_id", "score", "match", "similarity"?, "relevance"?}], note).
    The per-video cap is applied after fusion (and after reranking), so all candidates compete for the slots first;
    before reranking a looser cap keeps one long video from filling the whole candidate pool."""
    rr = _use_rerank(cfg, use_rerank)
    n = max(k, cfg["rerank"]["candidates"]) if rr else k
    fused, sim, owner, note = _retrieve(conn, cfg, "chunks", query, allowed, max(k * per_video, n, DEPTH), mode,
                                        video_id)
    items = _cap([_item(i, s, r, sim, owner) for i, s, r in fused], max(per_video, 3) if rr else per_video, n)
    if rr:
        items, rnote = _rerank(conn, cfg, "chunks", query, items)
        note = _join(note, rnote)
    return [{"chunk_id": it.pop("id"), **it} for it in _cap(items, per_video, k)], note
