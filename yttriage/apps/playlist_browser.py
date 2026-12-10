"""Playlist browser tile. The app itself is interactive (frontend PlaylistBrowser page, api/playlists.py library and
import-many); this only registers it."""
from . import App


def run(conn, cfg, params):
    raise ValueError("The playlist browser is interactive: open it from Apps")


APP = App(
    name="playlist_browser",
    title="Playlist browser",
    description="See every playlist in your YouTube library (yours, saved ones, Watch Later, Liked videos), tick the "
                "ones you want and import them into your Feed in one go.",
    fields=[],
    run=run,
    uses_llm=False,
    href="/playlists/browse",
    icon=('<svg viewBox="0 0 48 48"><rect x="5" y="7" width="17" height="15" rx="3" fill="#fb7185"/>'
          '<rect x="26" y="7" width="17" height="15" rx="3" fill="#f43f5e"/><rect x="5" y="26" width="17" height="15" '
          'rx="3" fill="#e11d48"/><rect x="26" y="26" width="17" height="15" rx="3" fill="#fda4af"/>'
          '<circle cx="36" cy="36" r="9" fill="#10b981"/><path d="M36 31v10M31 36h10" stroke="#fff" stroke-width="3" '
          'stroke-linecap="round"/></svg>'),
)
