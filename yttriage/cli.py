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


def main():
    p = argparse.ArgumentParser(prog="yttriage", description="Self-hosted YouTube triage")
    sub = p.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", help="web UI + background scheduler")
    r.add_argument("--no-scheduler", action="store_true")
    sub.add_parser("poll", help="check subscriptions once (no triage)")
    t = sub.add_parser("triage", help="triage untriaged videos")
    t.add_argument("--limit", type=int)
    sub.add_parser("import-wl", help="import Watch Later (needs cookies file)")
    ip = sub.add_parser("import-playlist", help="import a playlist by URL")
    ip.add_argument("url")
    s = sub.add_parser("import-subs", help="import Google Takeout subscriptions.csv or OPML")
    s.add_argument("file")
    sub.add_parser("sync-subs", help="sync subscriptions from the connected YouTube account")
    a = sub.add_parser("add-channel", help="follow a channel (@handle, URL or UC id)")
    a.add_argument("url")
    a.add_argument("--priority", default="normal", choices=["always", "normal", "mute"])
    sm = sub.add_parser("summarize", help="summarize one video and print the Markdown")
    sm.add_argument("video_id")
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

    from . import core, db
    conn = db.connect(db_path(cfg))
    if args.cmd == "poll":
        out = core.poll_subscriptions(conn, cfg)
    elif args.cmd == "triage":
        from . import triage
        out = triage.run(conn, cfg, limit=args.limit, progress=lambda m: print(m, flush=True))
    elif args.cmd == "import-wl":
        out = core.import_playlist(conn, cfg, "WL")
    elif args.cmd == "import-playlist":
        out = core.import_playlist(conn, cfg, args.url)
    elif args.cmd == "import-subs":
        with open(args.file, "rb") as f:
            out = {"added": core.import_subscriptions(conn, f.read())}
    elif args.cmd == "sync-subs":
        out = core.sync_subscriptions(conn, cfg)
    elif args.cmd == "add-channel":
        out = dict(zip(("id", "title"), core.add_channel(conn, cfg, args.url, args.priority)))
    elif args.cmd == "ai":
        from . import llm
        if args.state != "status":
            if args.state == "on" and llm.ai_forced_off():
                raise SystemExit(f"AI is forced off by {llm.FORCE_OFF_ENV}")
            llm.set_ai_enabled(conn, args.state == "on")
        out = {"ai_enabled": llm.ai_enabled(cfg), "forced_off": llm.ai_forced_off()}
    elif args.cmd == "summarize":
        from . import summarize
        if db.video(conn, args.video_id) is None:  # allow summarizing any video id, not only stored ones
            db.upsert_video(conn, args.video_id)
            conn.commit()
        print(summarize.summarize(conn, cfg, args.video_id))
        return
    print(json.dumps(out, indent=2, default=str))
