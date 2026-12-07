"""Daily/weekly digest of new subscription videos: what to watch, what to read, what was skipped."""
from datetime import datetime, timedelta, timezone

from . import App, Field


def run(conn, cfg, params: dict) -> tuple[str, str]:
    days = int(params.get("days") or 1)
    since = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat(timespec="seconds")
    rows = conn.execute("""SELECT v.*, (SELECT 1 FROM summaries m WHERE m.video_id=v.id) AS has_summary
                           FROM videos v JOIN video_sources s ON s.video_id=v.id AND s.source='sub'
                           WHERE v.first_seen >= ? ORDER BY v.score IS NULL, v.score DESC""", (since,)).fetchall()
    md = [f"{len(rows)} new videos in the last {days} day(s).", ""]
    for verdict, head in (("watch", "Watch"), ("summary", "Read the summary"), ("skip", "Skipped")):
        rs = [r for r in rows if r["verdict"] == verdict]
        if not rs:
            continue
        md.append(f"## {head} ({len(rs)})")
        for r in rs:
            mins = f"{round(r['duration_s'] / 60)} min" if r["duration_s"] else ""
            if verdict == "skip":
                md.append(f"- {r['title']} · {r['channel_title']}")
            else:
                md.append(f"- **[{r['title']}](/video/{r['id']})** · {r['channel_title']} · {mins}"
                          f"{' · summary ready' if r['has_summary'] else ''}  \n  {r['reason'] or ''}")
        md.append("")
    pending = [r for r in rows if r["verdict"] is None]
    if pending:
        md.append(f"_{len(pending)} not triaged yet._")
    return f"Digest: last {days} day(s)", "\n".join(md)


APP = App(
    name="digest",
    title="Subscription digest",
    description="One page with what's new from your subscriptions, grouped by verdict. No LLM cost.",
    fields=[Field("days", "Days back", "select", ["1", "3", "7"], default="1")],
    run=run,
    uses_llm=False,
    icon=('<svg viewBox="0 0 48 48"><rect x="6" y="9" width="30" height="32" rx="5" fill="#8b5cf6"/>'
          '<path d="M36 17h4a3 3 0 0 1 3 3v16a5 5 0 0 1-5 5h-6" fill="#c4b5fd"/>'
          '<rect x="11" y="15" width="20" height="7" rx="2" fill="#fff"/>'
          '<path d="M11 28h20M11 34h13" stroke="#ede9fe" stroke-width="3" stroke-linecap="round"/></svg>'),
)
