"""Watch Later cleanup report: what to drop, what is a duplicate, what is unavailable, hours saved.
No LLM call; uses the triage verdicts. Read-only: removing videos on YouTube stays manual."""
from collections import Counter

from .. import db
from . import App


def _line(r) -> str:
    mins = f"{round(r['duration_s'] / 60)} min" if r["duration_s"] else "? min"
    why = f" — {r['reason']}" if r["reason"] else ""
    return f"- [{r['title'] or r['id']}](https://youtu.be/{r['id']}) · {r['channel_title']} · {mins}{why}"


def run(conn, cfg, params: dict) -> tuple[str, str]:
    pid = db.WATCH_LATER
    pl = conn.execute("SELECT * FROM playlists WHERE id=?", (pid,)).fetchone()
    rows = conn.execute("""SELECT v.* FROM video_sources s JOIN videos v ON v.id=s.video_id WHERE s.source=?
                           ORDER BY s.position""", (pid,)).fetchall()
    if not rows:
        raise ValueError("Watch Later is not imported yet: Playlists → Import Watch Later")
    by = {k: [r for r in rows if r["verdict"] == k] for k in ("watch", "summary", "skip")}
    untriaged = [r for r in rows if r["verdict"] is None]
    gone = [r for r in rows if r["title"] in ("[Deleted video]", "[Private video]") or not r["title"]]
    hours = lambda rs: round(sum(r["duration_s"] or 0 for r in rs) / 3600, 1)  # noqa: E731
    dup_titles = [t for t, n in Counter(r["title"].lower() for r in rows if r["title"]).items() if n > 1]
    channels = Counter(r["channel_title"] for r in rows).most_common(10)

    md = [f"**{len(rows)} videos, {hours(rows)} h total.**", "",
          "| verdict | videos | hours |", "|---|---|---|"]
    for k in ("watch", "summary", "skip"):
        md.append(f"| {k} | {len(by[k])} | {hours(by[k])} |")
    md.append(f"| not triaged | {len(untriaged)} | {hours(untriaged)} |")
    md += ["", f"Removing the **skip** videos saves {hours(by['skip'])} h; reading summaries instead of watching the "
           f"**summary** ones saves another {hours(by['summary'])} h.", ""]
    if untriaged:
        md += [f"> {len(untriaged)} videos are not triaged yet. Run triage first for a complete report.", ""]
    if gone:
        md += ["## Unavailable (deleted/private)", *map(_line, gone), ""]
    if dup_titles:
        md += ["## Possible duplicates", *[_line(r) for r in rows if r["title"].lower() in dup_titles], ""]
    md += ["## Remove (skip)", *map(_line, sorted(by["skip"], key=lambda r: r["score"] or 0)), ""]
    md += ["## Read the summary instead", *map(_line, sorted(by["summary"], key=lambda r: -(r["score"] or 0))), ""]
    md += ["## Keep and watch", *map(_line, sorted(by["watch"], key=lambda r: -(r["score"] or 0))), ""]
    md += ["## Most saved channels", *[f"- {c or '?'}: {n}" for c, n in channels]]
    return f"Cleanup report: {pl['title'] if pl else pid}", "\n".join(md)


APP = App(
    name="watch_later_cleanup",
    title="Watch Later cleanup",
    description="What to drop from Watch Later, duplicates, deleted videos and the hours you'd save. Uses the "
                "triage verdicts, no LLM cost. Removing videos on YouTube is up to you.",
    fields=[],
    run=run,
    uses_llm=False,
    icon=('<svg viewBox="0 0 48 48"><circle cx="21" cy="22" r="15" fill="#f59e0b"/>'
          '<path d="M21 13v9l6 4" fill="none" stroke="#fff" stroke-width="3.2" stroke-linecap="round" stroke-linejoin="round"/>'
          '<circle cx="35" cy="35" r="10" fill="#ef4444"/><path d="M30 35h10" stroke="#fff" stroke-width="3.2" stroke-linecap="round"/></svg>'),
)
