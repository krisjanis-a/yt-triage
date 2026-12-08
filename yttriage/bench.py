"""Vector search benchmark (RAG step 3): numpy brute force vs sqlite-vec, plus binary quantization.

Run: yttriage bench-vectors [--sizes 10000,100000,300000]
Nothing here touches the app's tables: it reads the stored video vectors and works in a temporary database.

What it measures, per collection size N:
  load      numpy has to read every BLOB into a matrix before the first query (per process, after every change);
            sqlite-vec queries straight from disk, so it has no load step
  query     median latency of one top-10 search (query vector already computed)
  exact?    whether both return the same top 10 (they should: both are exhaustive scans)
  bit+rr    binary quantization: 1 bit per dimension (32x smaller), Hamming-distance scan for 100 candidates, then
            exact cosine on just those. recall@10 = how many of the true top 10 it still finds
Scaling vectors are real ones plus a little noise, so they keep the shape of real embeddings."""
import sqlite3
import statistics
import tempfile
import time
from pathlib import Path

import numpy as np
import sqlite_vec


def _load_vec(c):
    c.enable_load_extension(True)
    sqlite_vec.load(c)
    c.enable_load_extension(False)


def _ms(f, runs: int) -> tuple[float, object]:
    times, out = [], None
    for _ in range(runs):
        t = time.perf_counter()
        out = f()
        times.append((time.perf_counter() - t) * 1000)
    return statistics.median(times), out


def _grow(base: np.ndarray, n: int, rng) -> np.ndarray:
    reps = [base]
    while sum(len(r) for r in reps) < n:
        noisy = base + rng.normal(0, 0.03, base.shape).astype(np.float32)
        reps.append(noisy / np.linalg.norm(noisy, axis=1, keepdims=True))
    return np.vstack(reps)[:n].astype(np.float32)


def run(conn, sizes: list[int], queries: int = 20, model: str = "") -> list[dict]:
    rows = conn.execute("SELECT vec FROM embeddings" + (" WHERE model=?" if model else ""),
                        (model,) if model else ()).fetchall()
    if not rows:
        raise SystemExit("no stored vectors; run `yttriage embed` first")
    base = np.vstack([np.frombuffer(r[0], dtype=np.float32) for r in rows])
    dim = base.shape[1]
    rng = np.random.default_rng(0)
    qs = base[rng.choice(len(base), queries, replace=False)]  # real vectors as queries
    results = []
    with tempfile.TemporaryDirectory() as tmp:
        for n in [len(base), *sizes]:
            m = base if n == len(base) else _grow(base, n, rng)
            path = Path(tmp) / f"bench_{n}.db"
            c = sqlite3.connect(path)
            _load_vec(c)
            c.execute("CREATE TABLE blobs (id INTEGER PRIMARY KEY, vec BLOB)")
            c.execute(f"CREATE VIRTUAL TABLE v USING vec0(id INTEGER PRIMARY KEY, e float[{dim}] distance_metric=cosine)")
            c.execute(f"CREATE VIRTUAL TABLE vb USING vec0(id INTEGER PRIMARY KEY, e bit[{dim}])")
            t = time.perf_counter()
            c.executemany("INSERT INTO blobs VALUES (?, ?)", ((i, m[i].tobytes()) for i in range(n)))
            c.executemany("INSERT INTO v(id, e) VALUES (?, ?)", ((i, m[i].tobytes()) for i in range(n)))
            c.executemany("INSERT INTO vb(id, e) VALUES (?, vec_quantize_binary(?))", ((i, m[i].tobytes()) for i in range(n)))
            c.commit()
            build_s = time.perf_counter() - t

            # numpy: cold load from BLOBs, then dot products
            load_ms, mat = _ms(lambda: np.vstack([np.frombuffer(b, dtype=np.float32)
                                                  for (b,) in c.execute("SELECT vec FROM blobs")]), 1)
            np_ms, exact = [], []
            for q in qs:
                ms, top = _ms(lambda: np.argsort(-(mat @ q))[:10], 3)
                np_ms.append(ms)
                exact.append(set(int(i) for i in top))

            vec_ms, same = [], 0
            for q, ex in zip(qs, exact):
                ms, got = _ms(lambda: [r[0] for r in c.execute(
                    "SELECT id FROM v WHERE e MATCH ? AND k = 10", (q.tobytes(),))], 3)
                vec_ms.append(ms)
                same += set(got) == ex

            bit_ms, recall = [], []
            for q, ex in zip(qs, exact):
                def bit_rerank():
                    cand = [r[0] for r in c.execute(
                        "SELECT id FROM vb WHERE e MATCH vec_quantize_binary(?) AND k = 100", (q.tobytes(),))]
                    sims = mat[cand] @ q  # exact cosine on the 100 candidates only
                    return [cand[i] for i in np.argsort(-sims)[:10]]
                ms, got = _ms(bit_rerank, 3)
                bit_ms.append(ms)
                recall.append(len(set(got) & ex) / 10)

            results.append({"n": n, "build_s": round(build_s, 1), "numpy_load_ms": round(load_ms, 1),
                            "numpy_query_ms": round(statistics.median(np_ms), 2),
                            "vec_query_ms": round(statistics.median(vec_ms), 2),
                            "vec_exact": f"{same}/{len(qs)}",
                            "bit_rerank_ms": round(statistics.median(bit_ms), 2),
                            "bit_recall10": round(statistics.mean(recall), 3),
                            "db_mb": round(path.stat().st_size / 1e6, 1),
                            "numpy_ram_mb": round(mat.nbytes / 1e6, 1)})
            c.close()
            mat = None  # free before the next size
    return results


def print_table(results: list[dict]):
    cols = [("n", "N"), ("numpy_load_ms", "np load ms"), ("numpy_query_ms", "np query ms"),
            ("vec_query_ms", "vec query ms"), ("vec_exact", "vec=np top10"), ("bit_rerank_ms", "bit+rr ms"),
            ("bit_recall10", "bit recall@10"), ("numpy_ram_mb", "np RAM MB"), ("db_mb", "test DB MB")]
    print("  ".join(f"{h:>13}" for _, h in cols))
    for r in results:
        print("  ".join(f"{str(r[k]):>13}" for k, _ in cols))
