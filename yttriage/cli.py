import argparse
import json
import logging
import sys

from .config import ROOT, db_path, load_config


def _logging(stdout: bool = True):
    (ROOT / "data").mkdir(exist_ok=True)
    handlers = [logging.FileHandler(ROOT / "data" / "yttriage.log")]
    if stdout:  # never for `mcp`: stdout is the MCP protocol channel
        handlers.append(logging.StreamHandler(sys.stdout))
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s", handlers=handlers)
    for noisy in ("httpx", "anthropic", "mcp"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


def _sim(hit: dict) -> str:
    """similarity column for search output; keyword-only hits have none."""
    sim = f"{hit['similarity']:.3f}" if "similarity" in hit else "  -  "
    return f"{hit['relevance']:6.2f}  {sim}" if "relevance" in hit else sim


def main():
    p = argparse.ArgumentParser(prog="yttriage", description="Self-hosted YouTube triage")
    sub = p.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", help="web UI + background scheduler")
    r.add_argument("--no-scheduler", action="store_true")
    sub.add_parser("poll", help="check subscriptions once (no triage)")
    t = sub.add_parser("triage", help="triage untriaged videos")
    t.add_argument("--limit", type=int)
    lb = sub.add_parser("listen-backfill", help="guess 'listenable' for open Watch/Summary videos triaged before it existed")
    lb.add_argument("--limit", type=int)
    lb.add_argument("--yes", action="store_true", help="run it (without: only show how many videos and the estimate)")
    sub.add_parser("import-wl", help="import Watch Later (needs cookies file)")
    ip = sub.add_parser("import-playlist", help="import a playlist by URL")
    ip.add_argument("url")
    s = sub.add_parser("import-subs", help="import Google Takeout subscriptions.csv or OPML")
    s.add_argument("file")
    h = sub.add_parser("import-history", help="import Google Takeout watch-history.json (or the Takeout .zip)")
    h.add_argument("file")
    hs = sub.add_parser("sync-history", help="read recent watch history via yt-dlp (needs cookies file)")
    hs.add_argument("--limit", type=int, default=1000, help="newest N entries (0 = all yt-dlp can reach)")
    sub.add_parser("enrich-history", help="look up length/description/tags of history videos (Data API, resumable)")
    eh = sub.add_parser("embed-history", help="embed history videos for meaning search")
    eh.add_argument("--limit", type=int)
    sub.add_parser("sync-subs", help="sync subscriptions from the connected YouTube account")
    rc = sub.add_parser("rate-channel", help="rate a channel 0-10 (followed or not), or 'none' to clear")
    rc.add_argument("channel_id", help="UC… channel id")
    rc.add_argument("rating", choices=[*map(str, range(11)), "none"])
    sm = sub.add_parser("summarize", help="summarize one video and print the Markdown")
    sm.add_argument("video_id")
    e = sub.add_parser("embed", help="embed new/changed videos for semantic search")
    e.add_argument("--limit", type=int)
    q = sub.add_parser("search", help="semantic search from the terminal (for trying out queries)")
    q.add_argument("query")
    q.add_argument("-k", type=int, default=15)
    q.add_argument("--status", default="all", help="open | watched | hidden | all (default: all)")
    q.add_argument("-t", "--transcripts", action="store_true", help="search transcript passages instead of videos")
    q.add_argument("--video", default="", help="with -t: search inside one video")
    q.add_argument("-m", "--mode", default="hybrid", choices=["hybrid", "vector", "keyword"])
    q.add_argument("--no-rerank", action="store_true", help="skip the cross-encoder reranking step")
    ft = sub.add_parser("fetch-transcripts", help="fetch missing transcripts slowly (for transcript search)")
    ft.add_argument("--verdict", default="watch", help="watch | summary | skip | '' = any (default: watch)")
    ft.add_argument("--source", default="", help="sub | WL | playlist id")
    ft.add_argument("--limit", type=int, default=20)
    ft.add_argument("--delay", type=float, default=5.0, help="seconds between requests")
    bv = sub.add_parser("bench-vectors", help="benchmark numpy vs sqlite-vec search (temporary DB, read-only)")
    bv.add_argument("--sizes", default="10000,100000,300000", help="extra collection sizes to simulate")
    eb = sub.add_parser("eval-build", help="LLM writes test queries for sampled videos/passages (data/eval/)")
    eb.add_argument("--videos", type=int, default=30)
    eb.add_argument("--chunks", type=int, default=30)
    eb.add_argument("--seed", type=int, default=1)
    ev = sub.add_parser("eval", help="recall@k / MRR of each search pipeline on the eval set")
    ev.add_argument("-k", type=int, default=10)
    ev.add_argument("--pipelines", default="", help="comma list: vector,keyword,hybrid,vector+rerank,hybrid+rerank")
    ev.add_argument("--misses", default="", help="list queries this pipeline ranked below 3")
    rc7 = sub.add_parser("rag-costs", help="storage/time/tokens of embeddings and transcripts, and what transcripts add")
    rc7.add_argument("--price-per-mtok", type=float, help="API embedding price in $ per million tokens, to estimate cost")
    us = sub.add_parser("usage", help="LLM call log: stats | prune | clear (the UI shows it under Settings)")
    us.add_argument("action", choices=["stats", "prune", "clear"])
    us.add_argument("--days", type=int, default=30, help="stats: period in days")
    us.add_argument("--before", help="prune: drop prompt/response text of calls before this date (YYYY-MM-DD)")
    us.add_argument("--yes", action="store_true", help="clear: skip the confirmation")
    sub.add_parser("mcp", help="MCP server on stdio for Claude Code / Claude Desktop")
    ai = sub.add_parser("ai", help="AI kill switch: on | off | status")
    ai.add_argument("state", choices=["on", "off", "status"])
    args = p.parse_args()

    _logging(stdout=args.cmd != "mcp")
    if args.cmd == "mcp":
        from .mcp_server import main as mcp_main
        return mcp_main()
    cfg = load_config()
    if args.cmd == "run":
        import uvicorn
        from .web import app
        app.state.scheduler = not args.no_scheduler
        uvicorn.run(app, host=cfg["general"]["host"], port=int(cfg["general"]["port"]), log_level="warning")
        return

    from . import core, db, usage
    usage.set_base(trigger="cli", job=args.cmd)
    conn = db.connect(db_path(cfg))
    if args.cmd == "poll":
        out = core.poll_subscriptions(conn, cfg)
    elif args.cmd == "triage":
        from . import triage
        out = triage.run(conn, cfg, limit=args.limit, progress=lambda m: print(m, flush=True))
    elif args.cmd == "listen-backfill":
        from . import triage
        ids = triage.backfill_ids(conn)[:args.limit or None]
        model = cfg["llm"]["triage_model"]
        chars = sum(len(triage._listen_block(r)) for r in conn.execute(
            "SELECT * FROM videos WHERE id IN (SELECT value FROM json_each(?))", (json.dumps(ids),)))
        batches = -(-len(ids) // triage.LISTEN_BATCH)
        est = {"input": chars // 4 + batches * 250, "output": len(ids) * 20}  # ~4 chars/token; prompt; JSON per video
        price = usage.cost(cfg, model, {"input_tokens": est["input"], "output_tokens": est["output"]})
        print(f"{len(ids)} videos, {batches} calls to {model}, ~{est['input']} input + ~{est['output']} output tokens"
              + (f", about ${price:.2f}" if price is not None else " (model has no price in config)"), flush=True)
        out = (triage.listen_pass(conn, cfg, ids, progress=lambda m: print(m, flush=True)) if args.yes
               else {"dry_run": True, "hint": "add --yes to run it"})
    elif args.cmd == "import-wl":
        out = core.import_playlist(conn, cfg, "WL")
    elif args.cmd == "import-playlist":
        out = core.import_playlist(conn, cfg, args.url)
    elif args.cmd == "import-subs":
        with open(args.file, "rb") as f:
            out = {"added": core.import_subscriptions(conn, f.read())}
    elif args.cmd == "import-history":
        with open(args.file, "rb") as f:
            out = core.import_watch_history(conn, f.read())
    elif args.cmd == "sync-history":
        out = core.sync_watch_history(conn, cfg, args.limit or None)
    elif args.cmd == "enrich-history":
        out = core.enrich_history(conn, cfg, progress=lambda m: print(m, flush=True))
    elif args.cmd == "embed-history":
        from . import embed
        out = embed.index_history(conn, cfg, progress=lambda m: print(m, flush=True), limit=args.limit)
    elif args.cmd == "sync-subs":
        out = core.sync_subscriptions(conn, cfg)
    elif args.cmd == "rate-channel":
        rating = None if args.rating == "none" else int(args.rating)
        db.set_channel_rating(conn, args.channel_id, rating)
        out = {"channel_id": args.channel_id, "rating": rating}
    elif args.cmd == "embed":
        from . import embed
        say = lambda m: print(m, flush=True)  # noqa: E731
        out = {**embed.index(conn, cfg, progress=say, limit=args.limit), **embed.index_transcripts(conn, cfg, say)}
    elif args.cmd == "fetch-transcripts":
        from . import embed
        say = lambda m: print(m, flush=True)  # noqa: E731
        out = core.fetch_transcripts(conn, cfg, args.verdict, args.source, args.limit, args.delay, say)
        out.update(embed.index_transcripts(conn, cfg, say))
    elif args.cmd == "search":
        from . import tools
        if args.transcripts:
            res = tools.search_transcripts(conn, cfg, args.query, args.video, status=args.status, limit=args.k,
                                           mode=args.mode, rerank=False if args.no_rerank else None)
            for p in res["passages"]:
                print(f"{_sim(p)}  {p['match']:7}  {p['title'][:60]}  @ {p['at']}  {p['url']}\n"
                      f"                {p['text'][:220]}")
            print(res.get("note") or f"({res['videos_with_transcripts']} videos with transcripts indexed)")
            return
        res = tools.semantic_search(conn, cfg, args.query, status=args.status, limit=args.k, mode=args.mode,
                                    rerank=False if args.no_rerank else None)
        for v in res["videos"]:
            print(f"{_sim(v)}  {v['match']:7}  {v.get('verdict', '-'):7}  {v['title'][:80]}  ({v['channel']})")
        if res.get("note"):
            print(res["note"])
        return
    elif args.cmd == "bench-vectors":
        from . import bench
        bench.print_table(bench.run(conn, [int(x) for x in args.sizes.split(",") if x], model=cfg["embed"]["model"]))
        return
    elif args.cmd == "rag-costs":
        from . import costs
        print(costs.report(conn, cfg, args.price_per_mtok))
        return
    elif args.cmd == "eval-build":
        from . import evalset
        out = evalset.build(conn, cfg, args.videos, args.chunks, args.seed, lambda m: print(m, flush=True))
    elif args.cmd == "eval":
        from . import evalset
        res = evalset.run(conn, cfg, args.k, [p for p in args.pipelines.split(",") if p] or None,
                          lambda m: print(m, flush=True))
        print(evalset.report(res))
        if "error" not in res:
            if args.misses:
                print(f"\nbelow #3 with {args.misses}:\n" + evalset.misses(res, args.misses))
            print(f"\nsaved {evalset.save(res)}")
        return
    elif args.cmd == "ai":
        from . import llm
        if args.state != "status":
            if args.state == "on" and llm.ai_forced_off():
                raise SystemExit(f"AI is forced off by {llm.FORCE_OFF_ENV}")
            llm.set_ai_enabled(conn, args.state == "on")
        out = {"ai_enabled": llm.ai_enabled(cfg), "forced_off": llm.ai_forced_off()}
    elif args.cmd == "usage":
        if args.action == "stats":
            out = usage.stats(conn, cfg, args.days)
        elif args.action == "prune":
            out = usage.prune(conn, cfg, args.before)
        else:
            n = conn.execute("SELECT count(*) FROM llm_calls").fetchone()[0]
            if not args.yes and input(f"Delete all {n} logged LLM calls and their texts? [y/N] ").lower() != "y":
                return
            out = usage.clear(conn)
    elif args.cmd == "summarize":
        from . import summarize
        if db.video(conn, args.video_id) is None:  # allow summarizing any video id, not only stored ones
            db.upsert_video(conn, args.video_id)
            conn.commit()
        print(summarize.summarize(conn, cfg, args.video_id))
        return
    print(json.dumps(out, indent=2, default=str))
