# yt-triage

See README.md for setup, commands and the code layout (sections *Commands*, *Running it permanently*, *Code layout*).

## How it runs here (read before testing a change)
- The live app is the Docker container `yt-triage-app` on http://localhost:8792 (API under `/api/...`, e.g.
  `/api/settings/config`). `yttriage/` and `frontend/` are bind-mounted read-only; the image holds only dependencies.
- Python change → `make restart`. UI change → `make frontend` (builds `frontend/dist` in a Node container), then reload
  the page. `uv.lock` change → `make start` (rebuild). Without these the running app still shows the old code.
- `config.toml` is local (not in git), mounted read-only and read on every use; values changed in Settings → Configure
  are stored in the DB and sit on top of it. File-only keys (`base_url`, `[usage.prices]`, ...) need `make restart`.
- Checks: `uv run pytest -q` (temp DB, no network), `make typecheck`, `uv run ruff check yttriage tests`.
- AI: `yttriage/llm.py` (providers: Anthropic; OpenAI-compatible, with OpenAI's own chat on `/v1/responses`),
  `chat.py` (chat loop and tools boundary), `usage.py` (call log, cost from `[usage.prices]`, daily limit),
  `config.py` (`DEFAULTS` and `EDITABLE`, which drives the Configure page). Every model request goes through
  `llm.guard` (kill switch + daily spending limit).
- Model prices: look them up on developers.openai.com/api/docs/pricing or Anthropic's pricing page rather than leaving a
  model unpriced; note the source and date in `config.toml`.

## Keep the help current
User-facing help lives in `yttriage/help/*.md` (Help page, the ? panel, the help assistant) and the guided tour in
`frontend/src/guidance/tour/chapters.ts`. A change a user can see updates them in the same commit:
- New or changed feature, button label, setting or behaviour: add or edit the help entry (`## Question`, then
  `<!-- id: …; pages: … -->`). Write for a daily user: short, second person, button names in **bold**.
- New page/route: list it in some entry's `pages`.
- Moved or renamed element that a tour step points at: keep its `data-tour="…"` attribute; when a tour chapter
  changes noticeably, raise its `version` (Help then marks it as updated).
- `tests/test_help.py` fails on unknown routes, broken `/help#…` links, `HelpTip` ids and tour anchors.
