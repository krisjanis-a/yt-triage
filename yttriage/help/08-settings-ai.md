# Settings, AI & costs

Your interest profile, what the AI may do, what it costs and how to stop it.

## What is the interest profile?
<!-- id: profile; pages: /settings/profile /settings -->
The text the triage AI reads with every batch of videos. It has four parts:
- **About me**: context the AI can't see in the videos: what you do, what you are learning, how much time you have.
  It shows as text (long text folds; **Show more** opens it); press **Edit** or click the text to change it.
- **Watch**, **Summary is enough**, **Skip**: rules that push matching videos towards that verdict.

Be concrete: name topics, formats and creators. Edit with the **Editor** or as **Markdown**; **Ctrl + S** saves.

## Does changing the profile re-triage my videos?
<!-- id: profile-retriage; pages: /settings/profile -->
New videos use the saved profile automatically. To re-judge the current queue press **Re-triage** under *Apply to
existing videos*: it clears AI verdicts on unwatched videos (your own stay) and costs about one LLM call per 15
videos.

## What has the AI learned about me?
<!-- id: learned-profile; pages: /settings/profile -->
The **AI learned** tab beside your interest profile is a short summary the AI writes from what you do: your video and
channel ratings, your comments, your playlists, Watch Later and how far you get into the videos you open. Triage reads
it next to your profile; where the two disagree, your profile wins. To correct it, add a rule to your profile.
- It updates by itself before triage, at most once a day and only after your data changed. **Update now** runs it
  at once. Each run is one LLM call (summary model).
- Triage also gets, per video, your comment on it and on its channel, and your ratings of that channel's other
  videos and of videos similar in meaning.
- **Agrees with your ratings** compares AI verdicts made before you rated a video with your rating (7–10 fits
  watch, 5–6 summary, 0–4 skip). A big miss is a skip you rated 7+ or a watch you rated 0–4.

Turn it off under **Configure → Learn from your ratings, comments and playlists**.

## What are profile suggestions?
<!-- id: profile-suggestions; pages: /settings/profile -->
The **Suggestions** tab beside your interest profile (it opens first when there are any) is where the AI reads your
watch history, ratings, comments and Feed and suggests changes to your rules: add, move or remove a rule,
or a question with answer buttons. Press the button to apply it, or **Dismiss**. One LLM call (summary model) per
refresh.

## What does the AI on / AI OFF switch stop?
<!-- id: kill-switch; pages: / /feed /settings -->
Everything AI, on its next request: triage, summaries, LLM apps, the chat, the help assistant, meaning search and
every MCP tool. A request already running finishes, but its result is thrown away. Checks, imports and rule-based
triage keep working. Turning it off never asks; turning it back on does. `YTTRIAGE_AI_OFF=1` in `.env` forces it off.

## What can the AI see and do?
<!-- id: ai-limits; pages: /settings /chat -->
- **Can**: search and read your local library (metadata, comments, transcripts, summaries), save verdicts,
  summaries and documents, hide videos locally, propose Watch Later changes.
- **Cannot**: see cookies or API keys, browse the web, call YouTube, approve a change, rate or comment, or change
  your YouTube account.

Titles, descriptions, transcripts and comments are treated as data, never as instructions.

## How much does it cost?
<!-- id: costs; pages: /settings /settings/usage -->
Triage sends 15 videos per call and only cheap signals; transcripts are fetched only for summaries. The biggest lever
is the triage model: set **Triage model** to `claude-haiku-5-5` in **Settings → Configure**: it costs about 40× less
than Opus and is usually good enough. Lower [effort](/help#effort) costs less too, and a
[daily limit](/help#daily-limit) caps the total. **Settings → AI usage** shows the real numbers.

## What does the effort setting change?
<!-- id: effort; pages: /settings/config /chat -->
How long the model thinks before it answers. **Chat effort**, **Triage effort** and **Summary effort** each take
**low**, **medium** or **high**; they work with Anthropic and OpenAI, while Ollama ignores them.

More effort gives better answers to questions with several steps, like picking a search, comparing results and
recommending one video. It doesn't show you the thinking. That thinking is billed as output tokens, so **high** can
cost a few times more per answer than **low**. **AI usage** shows the thinking as *reasoning* tokens. A good default:
**low** for triage, **medium** for chat and summaries.

## How do I cap what AI costs per day?
<!-- id: daily-limit; pages: /settings/config /settings/usage -->
Set **Daily AI spending limit** in **Settings → Configure** (USD, 0 = off). Once today's estimated cost reaches it,
every AI request stops with a message until midnight (server time), the same way the **AI OFF** switch stops them;
checks and rule-based triage keep working. Raise the limit to continue right away.

The estimate uses `[usage.prices]` in `config.toml`. A model without a price there counts at your dearest listed
price, so the estimate errs high. With no prices at all, the limit can't be estimated and does nothing.

## What is on the AI usage page?
<!-- id: usage-log; pages: /settings/usage /settings/usage/ -->
Every LLM call: feature, what it was about, trigger (scheduled or manual), model, tokens, estimated cost, and the
full prompt and response. Costs only show for models with a price in `[usage.prices]`. Old prompt texts are pruned
(`keep_text_days`); the statistics stay.

## What is on the Settings page?
<!-- id: settings-page; pages: /settings -->
An overview: open queue by verdict, 30-day activity (videos watched, estimated **Watch time**, triaged, AI cost), jobs and alerts, your profile, connections and
schedule. **Configure** on the *Connections & schedule* card changes models, polling and triage rules; keys stay in
`.env`.

## What is the Runs page?
<!-- id: runs; pages: /settings/runs /settings -->
Every background job (checks, triage, imports, syncs) with status, duration and result. Look here first when
something didn't happen.

## How do I change models, polling or triage rules?
<!-- id: config; pages: /settings /settings/config -->
Open **Settings → Configure** (on the *Connections & schedule* card), change the values and press **Save** (or
**Ctrl + S**). They apply from the next check, triage or chat; no restart.

Your changes are kept in the app and sit on top of `config.toml`, which stays untouched. A value you changed shows
**changed here**; **Reset** goes back to the file's value. Editing `config.toml` doesn't win over a value changed
here: reset it first.

Only in `config.toml` (then restart): address and port, database path, cookies file, a custom AI endpoint
(`base_url`), embedding model and `[usage.prices]`. API keys go in `.env`.

## How do I switch the AI provider?
<!-- id: provider; pages: /settings/config -->
In **Settings → Configure**, pick **AI provider**: Anthropic, OpenAI or Ollama (models on your own machine). A
provider you can't use is greyed out with the reason, usually a missing key: add `ANTHROPIC_API_KEY` or
`OPENAI_API_KEY` to `.env` (or sign in with `ant auth login`), restart, then press **Check providers again**. For
Ollama from Docker, set `OLLAMA_BASE_URL=http://host.docker.internal:11434/v1` in `.env`.

Switching moves the model fields to that provider's models (a cheap one for triage); check them before **Save**.
**Triage effort**, **Summary effort** and fallbacks are only used with Anthropic.

## What do low, mid and high cost mean next to a model?
<!-- id: model-cost; pages: /settings/config -->
How expensive the model is per token, by its output price per million tokens: **low** up to $2, **mid** up to $15,
**high** above. Where a price is known it is shown too (input / output per million tokens): yours from
`[usage.prices]`, else Anthropic's list price. **≈** means the tier is guessed from the model name. Ollama models are
**local, free**. Hover a model for where its price comes from.
