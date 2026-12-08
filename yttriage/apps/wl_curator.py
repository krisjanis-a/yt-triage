"""Watch Later curator tile. The app itself is interactive (web.py /curate, curate.py); this only registers it."""
from . import App


def run(conn, cfg, params):
    raise ValueError("The Watch Later curator is interactive: open it from Apps")


APP = App(
    name="wl_curator",
    title="Watch Later curator",
    description="Filter Watch Later by keyword, topic, meaning, unavailable videos or an LLM prompt, tick what to "
                "remove, move to yt-purgatory or copy to a playlist. Changes wait for your approval.",
    fields=[],
    run=run,
    uses_llm=False,
    href="/curate",
    icon=('<svg viewBox="0 0 48 48"><rect x="6" y="9" width="30" height="6" rx="3" fill="#a78bfa"/>'
          '<rect x="6" y="20" width="22" height="6" rx="3" fill="#8b5cf6"/><rect x="6" y="31" width="14" height="6" rx="3" fill="#7c3aed"/>'
          '<circle cx="35" cy="33" r="9" fill="#10b981"/><path d="m31 33 3 3 5-6" fill="none" stroke="#fff" stroke-width="3" '
          'stroke-linecap="round" stroke-linejoin="round"/></svg>'),
)
