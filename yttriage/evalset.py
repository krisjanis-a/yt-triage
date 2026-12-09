"""Retrieval eval (RAG step 6): does a change to search actually find more of the right things?

An eval set is a list of queries, each with the item that should be found. Then for every search pipeline:
  recall@k  share of queries whose target is in the top k        ("is it on the first screen?")
  MRR       mean of 1/rank of the target (0 when missing)      (rewards rank 1 over rank 5)
Comparing pipelines on the same set replaces judging by eye on three hand-picked queries.

Where the queries come from: an LLM reads a sampled video or transcript passage and writes two queries it answers:
  meaning  a paraphrase without the text's distinctive words  (how you search when you half-remember)
  exact    built around a distinctive term that is in the text (a name, part number, rare word)
Biases to keep in mind: "exact" favours keyword search and "meaning" favours vectors by construction (so read them
separately), and LLM-written queries are cleaner than real ones. Hand-written queries are better: add lines with
"source": "manual" to data/eval/queries.jsonl; the file is the eval set, edit it freely.

A passage hit also counts the neighbouring chunk (seq ±1): chunks overlap by ~40 words, so the answer is often in both.
"""
import json
import random
import statistics
import time
from pathlib import Path

from . import db, embed, hybrid, llm, rerank, usage
from .config import resolve

EVAL_PATH = "data/eval/queries.jsonl"

SYSTEM = """You write search queries for testing the search engine of one person's private YouTube library.
For each numbered item (a video description or a transcript passage) write two queries that THIS item answers:
- "meaning": how someone searches when they half-remember the content. Paraphrase in plain words; do NOT copy
  distinctive words from the item (no names, titles, product names, numbers or rare terms). 3-10 words.
- "exact": a short query built around one distinctive term that appears verbatim in the item (a name, product,
  part number, tool or rare word), the way someone types it into a search box. 1-6 words.
Queries must point at this item specifically, not at a whole broad topic.
Set skip=true when the item has no substantive content (chat logs, lyrics, filler, sponsor read, greetings)."""

SCHEMA = {"type": "object", "properties": {"items": {"type": "array", "items": {
    "type": "object", "properties": {"n": {"type": "integer"}, "skip": {"type": "boolean"},
                                     "meaning": {"type": "string"}, "exact": {"type": "string"}},
    "required": ["n", "skip", "meaning", "exact"], "additionalProperties": False}}},
    "required": ["items"], "additionalProperties": False}

# name -> (mode, rerank)
PIPELINES = {"vector": ("vector", False), "keyword": ("keyword", False), "hybrid": ("hybrid", False),
             "vector+rerank": ("vector", True), "hybrid+rerank": ("hybrid", True)}


def load(path: str = EVAL_PATH) -> list[dict]:
    p = resolve(path)
    return [json.loads(line) for line in p.read_text().splitlines() if line.strip()] if p.exists() else []


# ── 1. build ──

def _sample(conn, kind: str, n: int, rng: random.Random, taken: set) -> list[dict]:
    if kind == "videos":
        rows = conn.execute(embed.ROWS_SQL + " WHERE v.reason IS NOT NULL OR m.markdown IS NOT NULL").fetchall()
        rows = [r for r in rows if r["id"] not in taken]
        rng.shuffle(rows)
        return [{"video_id": r["id"], "text": embed.doc_text(r)[:1500]} for r in rows[:n]]
    rows = conn.execute("""SELECT c.id, c.video_id, c.seq, c.text, v.title, v.channel_title FROM chunks c
                           JOIN videos v ON v.id=c.video_id""").fetchall()
    rows = [r for r in rows if r["id"] not in taken]
    rng.shuffle(rows)
    out, per = [], {}
    for r in rows:  # spread over videos: at most 2 passages from one video
        if per.get(r["video_id"], 0) < 2:
            per[r["video_id"]] = per.get(r["video_id"], 0) + 1
            out.append({"video_id": r["video_id"], "chunk_id": r["id"], "seq": r["seq"],
                        "text": embed.chunk_header(r["title"] or "", r["channel_title"] or "") + r["text"]})
        if len(out) >= n:
            break
    return out


def build(conn, cfg: dict, videos: int = 30, chunks: int = 30, seed: int = 1, progress=None) -> dict:
    """Append LLM-written queries for newly sampled videos and passages to the eval file."""
    llm.guard(cfg)
    existing = load()
    rng = random.Random(seed + len(existing))
    provider, model = llm.get(cfg), cfg["llm"]["triage_model"]
    added, skipped = 0, 0
    path = resolve(EVAL_PATH)
    path.parent.mkdir(parents=True, exist_ok=True)
    for kind, n in (("videos", videos), ("chunks", chunks)):
        key = "video_id" if kind == "videos" else "chunk_id"
        taken = {q[key] for q in existing if q.get("kind") == kind and key in q}
        items = _sample(conn, kind, n, rng, taken)
        for i in range(0, len(items), 10):
            batch = items[i:i + 10]
            if progress:
                progress(f"writing queries for {kind} {i + 1}-{i + len(batch)} of {len(items)}")
            user = "\n\n".join(f"### {j}\n{it['text']}" for j, it in enumerate(batch, 1))
            with usage.tag(feature="eval", ref=kind):
                out = provider.json(SYSTEM, user, SCHEMA, model, effort="low")
            llm.guard(cfg)
            with path.open("a") as f:
                for a in out["items"]:
                    if not 1 <= a["n"] <= len(batch):
                        continue
                    if a["skip"]:
                        skipped += 1
                        continue
                    it = {k: v for k, v in batch[a["n"] - 1].items() if k != "text"}
                    for style in ("meaning", "exact"):
                        if a[style].strip():
                            f.write(json.dumps({"kind": kind, "style": style, "query": a[style].strip(), **it,
                                                "source": "llm", "created": db.now()}) + "\n")
                            added += 1
    return {"added": added, "skipped_items": skipped, "total": len(load()), "file": str(path)}


# ── 2. run ──

def _rank(q: dict, hits: list[dict], seqs: dict) -> int | None:
    """1-based rank of the target in hits, or None. Passages: the target chunk or a neighbour (seq ±1)."""
    for r, h in enumerate(hits, 1):
        if q["kind"] == "videos":
            if h["video_id"] == q["video_id"]:
                return r
        elif h["video_id"] == q["video_id"] and abs(seqs.get(h["chunk_id"], -99) - q["seq"]) <= 1:
            return r
    return None


def run(conn, cfg: dict, k: int = 10, pipelines: list[str] | None = None, progress=None) -> dict:
    queries = load()
    if not queries:
        return {"error": f"no eval set yet; run `yttriage eval-build` (writes {EVAL_PATH})"}
    seqs = dict(conn.execute("SELECT id, seq FROM chunks").fetchall())
    live = {q["chunk_id"] for q in queries if q["kind"] == "chunks"} & set(seqs)
    queries = [q for q in queries if q["kind"] == "videos" or q["chunk_id"] in live]  # re-chunked targets are gone
    results = {}
    for name in pipelines or list(PIPELINES):
        mode, rr = PIPELINES[name]
        if progress:
            progress(f"running {name} on {len(queries)} queries")
        rows = []
        for q in queries:
            t = time.perf_counter()
            if q["kind"] == "videos":
                hits, note = hybrid.search(conn, cfg, q["query"], None, k, mode, rr)
            else:
                hits, note = hybrid.search_chunks(conn, cfg, q["query"], None, k, per_video=3, mode=mode,
                                                  use_rerank=rr)
            ms = (time.perf_counter() - t) * 1000
            rows.append({"kind": q["kind"], "style": q["style"], "query": q["query"], "rank": _rank(q, hits, seqs),
                         "ms": ms, "best_relevance": hits[0].get("relevance") if hits else None,
                         "no_match_note": "nothing looks clearly relevant" in note})
        results[name] = rows
    return {"k": k, "n": len(queries), "results": results}


def _metrics(rows: list[dict]) -> dict:
    n = len(rows) or 1
    rec = lambda c: sum(1 for r in rows if r["rank"] and r["rank"] <= c) / n  # noqa: E731
    return {"n": len(rows), "r@1": rec(1), "r@3": rec(3), "r@10": rec(10),
            "mrr": sum(1 / r["rank"] for r in rows if r["rank"]) / n,
            "ms": statistics.median(r["ms"] for r in rows) if rows else 0}


def report(res: dict) -> str:
    if "error" in res:
        return res["error"]
    groups = [("all", lambda r: True)] + [
        (f"{kind}/{style}", lambda r, kind=kind, style=style: r["kind"] == kind and r["style"] == style)
        for kind in ("videos", "chunks") for style in ("meaning", "exact")]
    lines = [f"{res['n']} queries, top {res['k']}. recall@k = share with the target in the top k; "
             "MRR = mean 1/rank; ms = median per query."]
    for gname, pred in groups:
        sub = {p: [r for r in rows if pred(r)] for p, rows in res["results"].items()}
        if not any(sub.values()):
            continue
        lines.append(f"\n{gname} (n={len(next(iter(sub.values())))})")
        lines.append(f"  {'pipeline':15} {'r@1':>6} {'r@3':>6} {'r@10':>6} {'MRR':>6} {'ms':>7}")
        for p, rows in sub.items():
            m = _metrics(rows)
            lines.append(f"  {p:15} {m['r@1']:6.2f} {m['r@3']:6.2f} {m['r@10']:6.2f} {m['mrr']:6.3f} {m['ms']:7.0f}")
    for p, rows in res["results"].items():
        rel = [r["best_relevance"] for r in rows if r["best_relevance"] is not None]
        if rel:
            false_none = sum(1 for r in rows if r["no_match_note"])
            lines.append(f"\n{p}: 'nothing relevant' note on {false_none}/{len(rows)} answerable queries "
                         f"(threshold {rerank.NO_MATCH_BELOW}); best relevance median {statistics.median(rel):.1f}")
    return "\n".join(lines)


def misses(res: dict, pipeline: str, limit: int = 15) -> str:
    rows = [r for r in res["results"].get(pipeline, []) if not r["rank"] or r["rank"] > 3]
    return "\n".join(f"  {('#' + str(r['rank'])) if r['rank'] else 'miss':5} {r['kind']}/{r['style']:7} {r['query']}"
                     for r in rows[:limit])


def save(res: dict) -> Path:
    p = resolve(f"data/eval/results-{time.strftime('%Y%m%d-%H%M%S')}.json")
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(res, indent=1))
    return p
