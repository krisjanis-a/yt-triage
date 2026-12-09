# yt-triage

See README.md for setup, commands and the code layout.

## Keep the help current
User-facing help lives in `yttriage/help/*.md` (Help page, the ? panel, the help assistant) and the guided tour in
`frontend/src/guidance/tour/chapters.ts`. A change a user can see updates them in the same commit:
- New or changed feature, button label, setting or behaviour: add or edit the help entry (`## Question`, then
  `<!-- id: …; pages: … -->`). Write for a daily user: short, second person, button names in **bold**.
- New page/route: list it in some entry's `pages`.
- Moved or renamed element that a tour step points at: keep its `data-tour="…"` attribute; when a tour chapter
  changes noticeably, raise its `version` (Help then marks it as updated).
- `tests/test_help.py` fails on unknown routes, broken `/help#…` links, `HelpTip` ids and tour anchors.
