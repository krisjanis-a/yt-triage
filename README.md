# yt-triage

A self-hosted app that watches your YouTube subscriptions and playlists so you don't have to. New videos are
triaged into **watch** (worth seeing), **summary** (reading is enough) or **skip**. Summaries include key points with
timestamps, useful links from the description and what the top comments add. Web UI at http://127.0.0.1:8792.

| Data | How | Needs |
|---|---|---|
| New subscription videos | channel RSS feeds (no quota) | nothing |
| Subscription list | Google Takeout `subscriptions.csv` or OPML | nothing |
| Exact length, stats, top comments | YouTube Data API v3 | `YOUTUBE_API_KEY` (free, 10,000 units/day) |
| Metadata without an API key | yt-dlp (a few seconds per video) | nothing |
| Watch Later, private playlists | yt-dlp with your browser cookies | `data/cookies.txt` |
| Watch history | Google export (Data Portability API, daily, with times), Google Takeout `watch-history.json` (full, with times) and/or yt-dlp `:ythistory` (recent, no times) | OAuth client / nothing / `data/cookies.txt` |
| Transcripts (for summaries only) | youtube-transcript-api | home IP (cloud IPs get blocked) |
| Triage, summaries, plans, chat | Claude API, or any OpenAI-compatible endpoint (Ollama...) | `ANTHROPIC_API_KEY` / `ant auth login`, or `OPENAI_API_KEY` |

## Setup
```sh
cp config.example.toml config.toml     # models, polling interval, triage rules
cp .env.example .env                   # keys
uv sync
make frontend                          # build the web UI (in a Node container; or: cd frontend && npm ci && npm run build)
uv run yttriage run                    # UI + scheduler
```
Then: **Settings** → write your interest profile. **Channels** → import `subscriptions.csv` (takeout.google.com → YouTube →
subscriptions). **Playlists** → Import Watch Later. Press **Check now**.

Anthropic credentials: `ant auth login` (browser sign-in, no key to copy), or set `ANTHROPIC_API_KEY` in `.env`.

### Costs
Triage only reads cheap signals (title, channel, length, description excerpt, 5 top comments) and sends 15 videos
per call. Transcripts are fetched only when you ask for a summary. Triage uses `claude-opus-5-5` by default.
For bulk work such as a 2,000-video Watch Later list, `triage_model = "claude-haiku-5-5"` in `config.toml` costs about 40x
less and is usually good enough for this task.

### YouTube API key (optional, recommended)
1. https://console.cloud.google.com → create a project → "APIs & Services" → enable **YouTube Data API v3**.
2. Credentials → Create credentials → **API key**. Restrict it to YouTube Data API v3.
3. Put it in `.env` as `YOUTUBE_API_KEY=...`.

No billing account is needed. Without a key, Watch Later metadata comes from yt-dlp, which is slow for thousands of
videos, and comments are not available.

### Subscription sync (optional, automatic)
Connect your YouTube account once and the subscription list syncs every 24 h (new subscriptions added, unsubscribed
channels removed; channels you added by hand are kept). Without it, import `subscriptions.csv` from Google Takeout.
1. Google Cloud → **Google Auth Platform** (same project as the API key): Branding (app name, your email), Audience →
   External, Data access → add `.../auth/youtube.readonly`.
2. Audience → **Publish app**. In "Testing" mode Google expires the sign-in after 7 days. When you connect, Google shows
   "app not verified": expected for a personal app (Advanced → continue).
3. Clients → Create client → **Web application**, authorized redirect URI `http://127.0.0.1:8792/oauth/callback`.
4. Put the client ID/secret in `.env` (`GOOGLE_OAUTH_CLIENT_ID`, `GOOGLE_OAUTH_CLIENT_SECRET`), restart, then
   Channels → **Connect YouTube account**.

The sign-in is read-only (`youtube.readonly`), stored in `data/google_oauth.json` (owner-only permissions), used only
by the core for the subscription list, and never given to the LLM. Disconnect revokes it at Google. It cannot read
Watch Later and watch history: the API has returned them empty since 2016, so they use cookies (or Takeout).

### Google export of the watch history (optional, automatic)
Takeout without the clicking: the Google **Data Portability API** exports YouTube activity on request, for a time window.
It is available to accounts in the EEA. yt-triage starts one export every 24 h for the days since the last one. Google
prepares it in about 10 minutes, then it is downloaded and imported like a Takeout file, exact watch times included. The
first export is the whole history.
1. Same Google Cloud project and OAuth client as the subscription sync (above). Enable the **Data Portability API**.
   Under Google Auth Platform → Data access, add `.../auth/dataportability.myactivity.youtube`.
2. History → Sources & indexing → **Connect Google export**. On Google's screen pick time-based access, 180 days. When
   it runs out the History page says so: **Reconnect**.

A separate sign-in from the subscription sync, because Google doesn't combine these grants. It is stored with the export
state in `data/google_portability.json` (owner-only permissions), used only by the core, and never given to the LLM.
Disconnect revokes it at Google.

### Watch history
Stored in its own table and **not** added to the triage queue (no LLM cost). Videos already in yt-triage get their
"watched" mark filled in from it. Sources, use any of them (History page, or the CLI):
- **Google export** (daily, automatic, exact times): see above.
- **Takeout** (full history, exact times): takeout.google.com → deselect all → YouTube and YouTube Music →
  "Multiple formats" → History: **JSON** → "All YouTube data included" → only *history*. Import the `.zip` or
  `watch-history.json`. Ads and YouTube Music plays are skipped. Re-importing is safe (duplicates are ignored).
- **Sync** (recent ~1,000 entries, no times; new entries get the sync time): reads `:ythistory` with the cookies
  file. Needs the `LOGIN_INFO` cookie in the export (Watch Later works without it, history does not).

The **History** page searches it all:
- **Text** search (SQLite FTS5): title, channel, tags and description; words in any order, word prefixes, accents
  ignored, "quoted phrases"; ranked by match (title counts most). Falls back to substring matching.
- **Meaning** search: local embeddings (same model as video search) of title, channel, tags and the top of the
  description; finds "guy restoring an old boat" without those words. Counts as AI for the kill switch.
- Filters: date range, a month-by-month timeline (click to narrow; it follows the search, so it shows *when* you
  watched a topic), channel, length.
- Setup (Sources & indexing panel, or CLI), once: **Look up details** (`enrich-history`: Data API, 1 unit per 50
  videos, ~1,000 units for 50k; resumes if the daily quota runs out; removed/private videos are remembered as
  unavailable) and **Index for meaning search** (`embed-history`: CPU, ~45 videos/s here, so ~20 min for 50k).
  Later syncs look up and index only the new videos.

### Cookies (Watch Later and private playlists)
YouTube offers no API for Watch Later, so yt-dlp reads it with your login cookies. Chrome/Edge encrypt their cookie
store in a way that tools running in WSL can't read, so export a file instead:
1. Install a cookies.txt exporter extension (e.g. "Get cookies.txt LOCALLY").
2. Open a **private/incognito window**, log in to YouTube, open youtube.com/playlist?list=WL, export cookies for
   youtube.com to `data/cookies.txt`, then **close the private window without logging out**. Exported cookies from
   a normal window get rotated by YouTube quickly; the private-window export lasts much longer.
3. If an import later comes back empty, or history sync says you're not logged in, re-export.

The cookie file is equivalent to your logged-in session. It stays in `data/` (git-ignored), is only read by the core,
and is never given to an LLM.

## Help, guided tour and help assistant
- **Help** (left menu): every feature in short answers, searchable, from `yttriage/help/*.md`, plus the guided tour
  (driver.js popovers on the real buttons; take it all or replay one part).
- **?** in the top bar: help for the current page, **▶ Tour this page**, and **Ask**: an assistant that answers
  from the help pages and a secret-free status snapshot (`get_app_state`: which keys are set, models, last runs).
  It uses `[llm] help_model` (default `claude-haiku-5-5` on Anthropic, `chat_model` otherwise) and counts as AI for
  the kill switch. The library chat and MCP can also look things up with `search_help`.
- Writing help: see `CLAUDE.md`; `tests/test_help.py` keeps links, routes and tour anchors consistent.

## What the AI can and cannot do
Every LLM capability is listed in [`yttriage/tools.py`](yttriage/tools.py), used by both the built-in chat and the
MCP server:

- **Can:** search and read the local library (metadata, comments, summaries), fetch a transcript of one video
  (through the core), store verdicts/summaries/outputs, hide videos or put them back in the Feed locally (never rate or comment: only the user does).
  Propose Watch Later changes (`propose_changes`): they only land in the local pending list for you to approve.
- **Cannot:** see cookies or API keys, open a browser, browse the web, call YouTube APIs, approve a change, or change
  anything on your YouTube account. The app itself changes YouTube only for changes you approve on the Watch Later
  curator's Pending tab (see "Changing Watch Later and playlists" below).

Video titles, descriptions, transcripts and comments are third-party text. Every prompt marks them as data, and
model output is sanitized before it is shown.

## AI kill switch
The **AI on / AI OFF** button in the header stops all AI with one click: triage, summaries, LLM mini-apps, the
built-in chat and every MCP tool. Turning it off never asks; turning it back on does.
- Takes effect on the next request in every process (web app, scheduler, MCP server); the state lives in the DB.
- A request already in flight finishes, but its result is discarded and none of its tool calls run.
- Polling, imports and rule-based triage keep working.
- Fails closed: if the switch can't be read, AI counts as off.
- Without the UI: `yttriage ai off|on|status` (or `make ai-off`).
- Hard override: `YTTRIAGE_AI_OFF=1` in `.env` forces AI off no matter what the UI says (restart to apply).

## AI usage log
**Settings → AI usage** lists every LLM call the app makes: origin (feature, video / chat, scheduled or manual),
provider, model, tokens, estimated cost, the full prompt and the response. Failed calls are logged too.
- Call rows (stats, costs) are kept forever (~200 bytes each). Prompt/response text is compressed and stored once per
  distinct content (a chat's repeated history costs nothing extra), and pruned after `[usage] keep_text_days` or
  above `max_text_mb`.
- Costs come from `[usage.prices]` in `config.toml` (USD per million tokens); models without a price show tokens only.
- Not logged: embeddings and reranking (local models), and MCP use (the model runs on Claude's side).
- CLI: `yttriage usage stats [--days N] | prune [--before YYYY-MM-DD] | clear`. The UI has no delete.

## MCP (Claude Code / Claude Desktop)
`.mcp.json` registers `uv run yttriage mcp`. Claude Code can then triage (`set_triage`), summarize (`save_summary`)
and build plans (`save_output`) through your subscription instead of API calls. Prompts `triage_untriaged` and
`learning_plan` are included.

## Semantic search
Finds videos by meaning, not exact words: "deploying containers" also finds "Docker Visualized". One embedding per
video (title, channel, topics, triage reason, summary, start of the description), stored in the `embeddings` table and
searched by cosine similarity in memory. Used by the chat and MCP tool `semantic_search` and by `yttriage search`.
- Default: local model via fastembed (`BAAI/bge-small-en-v1.5`, ~70 MB, downloaded once into `data/models`); text
  never leaves the machine. Or any OpenAI-compatible embeddings endpoint (`[embed]` in `config.toml`).
- New and changed videos are embedded after each poll and import. A first full run (`yttriage embed`) takes a few
  minutes on CPU for a few thousand videos. Changing the model re-embeds everything.
- Similarity scores are relative: compare them within one result list, not against a fixed threshold.
- Counts as AI for the kill switch.

**Transcript search** (`search_transcripts`, `yttriage search -t "query" [--video=ID]`) finds what was *said*, with a
timestamped link to the moment. Stored transcripts are cut into ~200-word overlapping chunks, each embedded with the
video title in front. Only videos whose transcript is stored are covered: transcripts are still fetched on demand
(summaries, chat), or explicitly with `yttriage fetch-transcripts [--verdict watch] [--limit 20] [--delay 5]`.
YouTube blocks the IP after a few dozen quick transcript requests (the block lifts after a while); the command stops
on its own when that happens, so run it in small batches.

**Backends** (`[embed] backend`): `numpy` (default) loads all vectors into RAM per process and scores them in one
matrix product; `sqlite-vec` scans them inside SQLite, with no load step or RAM copy. Both are exact and return the same
results. `yttriage bench-vectors` compares them on your vectors, plus simulated larger libraries. Measured here: numpy
answers faster up to at least 300k vectors (22 ms vs 191 ms) but needs 1.2 s and 460 MB to load them in each process.
With sqlite-vec, filters that keep under 25% of rows are scored directly (pre-filter); broader ones ask the index for
more hits and drop the rest (post-filter).

**Hybrid** (default for both searches; `mode`: `hybrid` | `vector` | `keyword`, CLI `-m`): embeddings blur exact
tokens (part numbers, names, error codes) into "something similar", and always return *something*; a keyword index
(SQLite FTS5, BM25, full description and summary) matches exact words but knows nothing about meaning. Both lists are
fused by Reciprocal Rank Fusion (ranks only, `1/(60 + rank)` summed), and each result says whether it was found by
`vector`, `keyword` or `both`. The keyword index needs no model, so with AI off the CLI search still runs keyword-only.
It is rebuilt when videos, summaries or chunks change (about 0.2 s for 3,400 videos).

**Reranking** (`[rerank]`, on by default; CLI `--no-rerank`): the top 30 hybrid results are re-scored by a local
cross-encoder (`ms-marco-MiniLM-L-6-v2`, 80 MB), which reads query and text together instead of comparing two
precomputed vectors. Its score (`relevance`) is more absolute than similarity: here, real matches scored about -0.5 to
+8, and when nothing fits every candidate is below about -6, so the result carries a note saying so. Costs ~0.6-0.9 s
per search on CPU (vs ~30 ms without); counts as AI for the kill switch.

**Eval** (`yttriage eval-build`, `yttriage eval [--misses PIPELINE]`): `eval-build` has the LLM write two queries
for sampled videos and transcript passages, one paraphrased ("meaning") and one around a distinctive term ("exact"),
into `data/eval/queries.jsonl` (git-ignored; add your own lines with `"source": "manual"`). `eval` runs every pipeline
(vector, keyword, hybrid, each with or without reranking) and prints recall@1/3/10 and MRR per query style, plus how
often the "nothing relevant" note fires on queries that do have an answer. Measured here on 104 queries: MRR 0.61
vector, 0.71 keyword, 0.76 hybrid, 0.83 hybrid + rerank.

**Costs** (`yttriage rag-costs [--price-per-mtok X]`): storage, embedding time and tokens per video and per
transcript, transcript coverage per verdict, and what transcripts add on the eval's "what was said" questions.
Measured here: a video's metadata vector is 1.5 KB and ~0.12 s to embed; a transcript is ~26 chunks, ~3.5 s, ~7,500
tokens and ~100 KB. Embedding is cheap; the limit is fetching (YouTube blocks the IP after ~25 requests). Among the
same 26 videos, transcripts put the right video first for 93% of exact-term questions vs 41% from metadata alone
(paraphrased: 96% vs 81%).

## Mini-apps
Apps live in `yttriage/apps/` and show as tiles under **Apps**; each opens its own page with its options and past
results. Each one reads the local library (and may call the LLM) and saves a Markdown output.
- **Learning plan / guide:** orders a themed playlist into stages with practice tasks.
- **Subscription digest:** what's new, grouped by verdict (no LLM).
- **Watch Later curator** (`/curate`): an overview (videos and hours per verdict, possible duplicates, most-saved
  channels; each row filters), then filter Watch Later by keywords (title, tags, channel, topics, optionally
  description), triage topic, meaning ("similar to"), verdict, channel, channel rating, age, length, unavailable
  (deleted/private) or duplicate titles, plus an optional LLM prompt filter that checks the current result (up to 600
  videos) or the 300 best search matches. Tick videos and choose **remove from Watch Later**, **move to playlist**
  (default `yt-purgatory`) or **copy to playlist**; they go to the **Pending** tab, where **Approve** applies them on
  YouTube. The **Done** tab logs every applied change.

To add one: create `apps/<name>.py` with `APP = App(name, title, description, fields, run, icon=...)` (icon: inline
SVG, viewBox `0 0 48 48`) where
`run(conn, cfg, params) -> (title, markdown)`, and add it to `MODULES` in `apps/__init__.py`. Use `db`/`tools` for data
and `llm.get(cfg)` for the model. Apps don't import `core`: going through the core keeps YouTube access in one place.

## Changing Watch Later and playlists
Approved changes are applied by `yttriage/youtube/innertube.py` through youtube.com's own internal API, signed in with
`data/cookies.txt`. It is not an official API, so YouTube can break it without notice. The official Data API can't
change Watch Later at all and allows only about 200 playlist inserts a day.
- **Order:** moves add to the target playlist first and remove from Watch Later only after the add succeeded. A move
  that was added but not removed is retried as a removal only, so it is never added twice.
- **Missing playlists** (e.g. `yt-purgatory`) are created as private.
- **Local library:** each confirmed change is mirrored in the DB right away. Removed deleted/private videos that are in
  no other playlist are dropped from the library.
- **Brand accounts:** the changes go to the channel the cookies have selected (the one you were using when you exported
  them), same as the Watch Later import.
- **Pace:** about one request per 25 videos, 1 s apart; up to 1,000 changes per run (the rest stay approved: Resume).
- **Cookies expire:** when YouTube signs them out, the run stops with "export cookies.txt again". Exported cookies
  last longest when exported from a private/incognito window that you close right after exporting, so the browser
  never rotates that session.

## Commands
- `make test`: pytest suite (temporary DB, fake YouTube client, no network)
- `make frontend`: build the React UI into `frontend/dist` (Node runs in a container) · `make frontend-dev`: hot-reloading
  UI on http://localhost:5173 against the running server · `make typecheck`
- `yttriage run [--no-scheduler]`: web UI plus background polling
- `yttriage poll` · `yttriage triage [--limit N]`
- `yttriage listen-backfill [--limit N] [--yes]`: guess "listenable" for open Watch/Summary videos triaged before it
  existed (LLM calls; without `--yes` it only shows the count and the cost estimate)
- `yttriage import-wl` · `yttriage import-playlist <url>` · `yttriage import-subs subscriptions.csv`
- `yttriage import-history watch-history.json|takeout.zip` · `yttriage sync-history [--limit 1000]`
- `yttriage enrich-history` · `yttriage embed-history [--limit N]`
- `yttriage rate-channel UC… 0-10|none` (0 = auto-skip, 10 = auto-watch, 1–9 = hint for the AI)
- `yttriage summarize <video_id>` (prints Markdown)
- `yttriage embed [--limit N]` · `yttriage search "query" [-k 15] [--status all] [-m hybrid|vector|keyword] [--no-rerank] [-t [--video=ID]]`
- `yttriage fetch-transcripts [--verdict watch] [--source WL] [--limit 20] [--delay 5]`
- `yttriage bench-vectors [--sizes 10000,100000,300000]` (temporary DB; changes nothing)
- `yttriage eval-build [--videos 30] [--chunks 30]` (LLM calls) · `yttriage eval [-k 10] [--pipelines hybrid,hybrid+rerank] [--misses hybrid]`
- `yttriage rag-costs [--price-per-mtok X]` (embeds a small sample to time it; changes nothing)
- `yttriage mcp`

## Running it permanently
Pick **one** of these. They all use port 8792 and the same `data/`, so don't run two at once.

**Docker**
```sh
make start        # build + run in the background (restart: unless-stopped)
make logs | make restart | make stop | make recreate | make import-wl
```
`config.toml`, `./data`, the Python source and the built UI (`frontend/dist`) are bind-mounted, so data stays on disk
(shared with native runs) and the image only holds Python dependencies: rebuild (`make start`) only after `uv.lock`
changes. Python changes: `make restart`. UI changes: `make frontend` (builds in a Node container), then reload the page. Inside Docker, use
`ANTHROPIC_API_KEY` or `OPENAI_API_KEY` in `.env` (the `ant` sign-in profile is not mounted). There is no login, so keep
it bound to 127.0.0.1 unless it runs behind something that adds authentication.

**systemd user service** (Linux, or WSL with systemd enabled)
```sh
make service-install    # fills in this folder's path + uv, enables and starts it
make service-status | make service-logs | make service-restart | make service-uninstall
```
On WSL it runs while the WSL VM is up; to start without a login session: `sudo loginctl enable-linger $USER`.

## Known limits
- Removing videos from Watch Later is manual (no API exists; the cleanup report lists what to remove).
- Transcripts depend on an unofficial endpoint. If YouTube blocks it, summaries fall back to description + comments.
  Whisper transcription is a possible later addition.
- Using cookies and transcript scraping is outside YouTube's API terms. This is a personal tool: use it on your own
  terms.

## Code layout
- `yttriage/` — Python backend. `web.py` is the FastAPI app shell (routers, Google sign-in, `.md` downloads, serving
  the UI); `api/` holds the JSON API, one router per area (videos, channels, playlists, history, apps, curate, settings,
  system); `core.py`, `db.py`, `curate.py`, `triage.py`, … are the library the API, CLI and MCP server share.
- `frontend/` — React + TypeScript UI (Vite, React Router, TanStack Query). `src/pages/` has one file per page,
  `src/components/` the shell (top bar, sidebar, activity panel, dialogs, toasts), `src/api/` the typed client and
  queries, `src/styles/` the CSS (global + one scoped file per page).
