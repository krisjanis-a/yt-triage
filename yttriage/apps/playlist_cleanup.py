"""Cleanup report for a playlist (Watch Later first of all): what to drop, what is a duplicate, what is
unavailable. No LLM call; uses the triage verdicts. Read-only: removing videos on YouTube stays manual."""
from collections import Counter

from . import App, Field


def _line(r) -> str:
    mins = f"{round(r['duration_s'] / 60)} min" if r["duration_s"] else "? min"
    why = f" — {r['reason']}" if r["reason"] else ""
    return f"- [{r['title'] or r['id']}](https://youtu.be/{r['id']}) · {r['channel_title']} · {mins}{why}"


def run(conn, cfg, params: dict) -> tuple[str, str]:
    pid = params["playlist"]
    pl = conn.execute("SELECT * FROM playlists WHERE id=?", (pid,)).fetchone()
    rows = conn.execute("""SELECT v.* FROM video_sources s JOIN videos v ON v.id=s.video_id WHERE s.source=?
                           ORDER BY s.position""", (pid,)).fetchall()
    if not rows:
        raise ValueError("playlist is empty or not imported")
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
    name="playlist_cleanup",
    title="Playlist cleanup report",
    description="What to drop from Watch Later (or any playlist), duplicates, deleted videos, hours saved. "
                "No LLM cost. Removal on YouTube is up to you.",
    fields=[Field("playlist", "Playlist", "playlist", default="WL")],
    run=run,
    uses_llm=False,
)
