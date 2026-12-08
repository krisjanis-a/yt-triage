"""What the RAG parts cost, and what transcripts add (RAG step 7).

The question: fetch and embed transcripts for everything up front, or keep fetching them on demand (summaries, chat)?
Three inputs decide it, all measured here on the live library rather than assumed:
  cost      storage per item, embedding time per item (local CPU), tokens per item (what an API provider would bill)
  supply    how many videos have a transcript, and what getting the rest takes (YouTube blocks the IP after a few
            dozen requests, so fetching is slow and rationed, not a compute cost)
  value     for questions about what was SAID in a video, how often metadata-only search still finds that video,
            versus passage search. If metadata search already finds most of them, transcripts mainly add the
            timestamp, not the video.
"""
import statistics
import time

from . import embed, evalset, hybrid

FETCHES_PER_SESSION = 25    # seen before YouTube blocked the IP (2026-12, home IP, 2 s spacing)


def _mb(n: float) -> str:
    return f"{n / 1e6:.1f} MB"


def inventory(conn) -> dict:
    q = lambda sql: conn.execute(sql).fetchone()  # noqa: E731
    v = q("SELECT count(*) FROM videos")[0]
    e = q("SELECT count(*), coalesce(sum(length(vec)), 0) FROM embeddings")
    ch = q("SELECT count(*), count(DISTINCT video_id), coalesce(sum(length(vec)), 0), coalesce(sum(length(text)), 0) "
           "FROM chunks")
    t = q("SELECT count(*), sum(snippets IS NOT NULL), coalesce(sum(length(snippets)), 0) FROM transcripts")
    errs = conn.execute("SELECT error, count(*) FROM transcripts WHERE snippets IS NULL AND coalesce(error, '') <> '' "
                        "GROUP BY 1 ORDER BY 2 DESC").fetchall()
    return {"videos": v, "embedded": e[0], "embedding_bytes": e[1], "chunks": ch[0], "chunk_videos": ch[1],
            "chunk_vec_bytes": ch[2], "chunk_text_bytes": ch[3], "transcripts_tried": t[0],
            "transcripts_ok": t[1] or 0, "transcript_bytes": t[2], "transcript_errors": [tuple(r) for r in errs]}


def timings(conn, cfg: dict, sample: int = 64) -> dict:
    """Embed a sample of real video texts and chunks (results discarded) to get per-item time and tokens."""
    e = embed.embedder(cfg)
    docs = [embed.doc_text(r) for r in conn.execute(embed.ROWS_SQL + f" ORDER BY random() LIMIT {sample}")]
    chunks = [embed.chunk_header(r[0] or "", r[1] or "") + r[2] for r in conn.execute(
        f"SELECT v.title, v.channel_title, c.text FROM chunks c JOIN videos v ON v.id=c.video_id "
        f"ORDER BY random() LIMIT {sample}")]
    e.docs(["warm up"])
    out = {}
    for name, texts in (("video", docs), ("chunk", chunks)):
        if not texts:
            continue
        t = time.perf_counter()
        e.docs(texts)
        out[f"{name}_ms"] = (time.perf_counter() - t) * 1000 / len(texts)
        tok = getattr(getattr(e, "m", None), "model", None)
        if tok is not None and hasattr(tok, "token_count"):
            out[f"{name}_tokens"] = statistics.mean(tok.token_count(x) for x in texts)
        else:  # API embedder: rough rule of thumb, ~4 characters per token for English
            out[f"{name}_tokens"] = statistics.mean(len(x) for x in texts) / 4
    per_tx = conn.execute("SELECT avg(n) FROM (SELECT count(*) n FROM chunks GROUP BY video_id)").fetchone()[0]
    out["chunks_per_transcript"] = per_tx or 0
    return out


def coverage(conn) -> list[tuple]:
    return conn.execute("""SELECT coalesce(v.verdict, 'untriaged') AS verdict, count(*) AS videos,
                                  sum(t.snippets IS NOT NULL) AS with_transcript,
                                  sum(t.video_id IS NULL AND NOT v.is_short) AS never_tried
                           FROM videos v LEFT JOIN transcripts t ON t.video_id=v.id
                           GROUP BY 1 ORDER BY 2 DESC""").fetchall()


def value(conn, cfg: dict, use_rerank: bool = True) -> dict:
    """Eval passage queries (questions about what was said): is the right VIDEO in the top 10 via metadata-only
    video search, and via passage search?"""
    seqs = dict(conn.execute("SELECT id, seq FROM chunks").fetchall())
    qs = [q for q in evalset.load() if q["kind"] == "chunks" and q["chunk_id"] in seqs]
    rows = []
    for q in qs:
        vids, _ = hybrid.search(conn, cfg, q["query"], None, 10, "hybrid", use_rerank)
        pas, _ = hybrid.search_chunks(conn, cfg, q["query"], None, 10, per_video=3, use_rerank=use_rerank)
        rank = lambda ids: next((i for i, v in enumerate(ids, 1) if v == q["video_id"]), None)  # noqa: E731
        rows.append({"style": q["style"], "meta": rank([h["video_id"] for h in vids]),
                     "passage": rank(list(dict.fromkeys(h["video_id"] for h in pas)))})
    return {"n": len(rows), "rows": rows}


def report(conn, cfg: dict, price_per_mtok: float | None = None) -> str:
    inv, tm = inventory(conn), timings(conn, cfg)
    L = ["== what is stored"]
    L.append(f"videos {inv['videos']}, embedded {inv['embedded']} ({_mb(inv['embedding_bytes'])}, "
             f"{inv['embedding_bytes'] / max(inv['embedded'], 1):.0f} B each)")
    L.append(f"transcripts tried {inv['transcripts_tried']}, stored {inv['transcripts_ok']} "
             f"({_mb(inv['transcript_bytes'])}); chunks {inv['chunks']} from {inv['chunk_videos']} videos "
             f"(vectors {_mb(inv['chunk_vec_bytes'])}, text {_mb(inv['chunk_text_bytes'])})")
    if inv["transcript_errors"]:
        L.append("transcript errors: " + ", ".join(f"{e[:40]} x{n}" for e, n in inv["transcript_errors"]))
    L.append("\n== cost per item (measured now, local CPU)")
    L.append(f"video: {tm.get('video_ms', 0):.1f} ms to embed, ~{tm.get('video_tokens', 0):.0f} tokens")
    L.append(f"chunk: {tm.get('chunk_ms', 0):.1f} ms to embed, ~{tm.get('chunk_tokens', 0):.0f} tokens; "
             f"{tm['chunks_per_transcript']:.0f} chunks per transcript on average")
    per_tx_ms = tm.get("chunk_ms", 0) * tm["chunks_per_transcript"]
    per_tx_tok = tm.get("chunk_tokens", 0) * tm["chunks_per_transcript"]
    vid_bytes = inv["embedding_bytes"] / max(inv["embedded"], 1)
    tx_bytes = (inv["transcript_bytes"] + inv["chunk_vec_bytes"] + inv["chunk_text_bytes"]) / max(inv["chunk_videos"], 1)
    L.append(f"one transcript: {per_tx_ms / 1000:.1f} s to embed, ~{per_tx_tok:.0f} tokens, "
             f"~{tx_bytes / 1000:.0f} KB stored (snippets + chunk text + vectors) vs {vid_bytes / 1000:.1f} KB "
             f"for a video's metadata vector")
    cov = coverage(conn)
    missing = sum((r["videos"] - (r["with_transcript"] or 0)) for r in cov)
    L.append("\n== transcript coverage")
    L.append(f"  {'verdict':10} {'videos':>7} {'with tx':>8} {'never tried':>12}")
    for r in cov:
        L.append(f"  {r['verdict']:10} {r['videos']:7} {r['with_transcript'] or 0:8} {r['never_tried'] or 0:12}")
    L.append(f"all {missing} missing: embedding ~{missing * per_tx_ms / 3.6e6:.1f} h CPU, ~{missing * per_tx_tok / 1e6:.1f}M "
             f"tokens, ~{_mb(missing * tx_bytes)}; fetching ~{missing / FETCHES_PER_SESSION:.0f} sessions of "
             f"{FETCHES_PER_SESSION} before YouTube blocks the IP")
    if price_per_mtok is not None:
        L.append(f"at ${price_per_mtok}/M tokens (API embeddings): ${missing * per_tx_tok / 1e6 * price_per_mtok:.2f} "
                 f"for those transcripts, ${inv['videos'] * tm.get('video_tokens', 0) / 1e6 * price_per_mtok:.2f} to "
                 f"re-embed all video metadata")
    v = value(conn, cfg)
    if v["n"]:
        L.append(f"\n== value: {v['n']} eval questions about what was said (hybrid + rerank, right VIDEO in top k)")
        L.append(f"  {'style':8} {'n':>3} {'meta@1':>7} {'meta@10':>8} {'passage@1':>10} {'passage@10':>11}")
        for style in ("meaning", "exact", "all"):
            rs = [r for r in v["rows"] if style == "all" or r["style"] == style]
            if not rs:
                continue
            f = lambda key, k: sum(1 for r in rs if r[key] and r[key] <= k) / len(rs)  # noqa: E731
            L.append(f"  {style:8} {len(rs):3} {f('meta', 1):7.2f} {f('meta', 10):8.2f} {f('passage', 1):10.2f} "
                     f"{f('passage', 10):11.2f}")
        L.append("  meta = metadata-only video search (works without any transcript); passage = transcript search")
    return "\n".join(L)

