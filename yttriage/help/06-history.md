# History

Everything you have watched on YouTube, searchable by words and by meaning.

## Where does the history come from?
<!-- id: history-sources; pages: /history -->
Three sources, use any of them (under **Sources & indexing** on the History page):
- **Daily Google export** (exact times, automatic): click **Connect Google export** once and approve on Google's
  screen. Pick **time-based** access, 180 days, so you reconnect less often. The first export is your whole history.
  After that one runs every 24 h for the new days. Google takes about 10 minutes to prepare it, then it imports by
  itself. **Export now** starts one right away. The box shows when access ends and warns a week ahead: click
  **Reconnect** (see [Why does it say Reconnect?](/help#google-reconnect)).
- **Google Takeout** (the same data, by hand): takeout.google.com → YouTube → History as **JSON**. Import
  the `.zip` or `watch-history.json`. Re-importing is safe.
- **Sync recent history** (about the last 1,000, no exact times): uses the cookies file. Synced entries show
  "seen <date>", the time the sync first saw them. It also reads how far you got in each (YouTube's progress bar).
  An export or Takeout import later replaces those with the exact time.

History is not added to the triage queue, so it costs nothing. Videos already in yt-triage get marked watched,
and so do videos from a playlist you import later if they are in your history.

## What is the difference between Text and Meaning search?
<!-- id: history-search; pages: /history -->
- **Text**: the words must appear in the title, channel, tags or description. Any order, partial words and
  "quoted phrases" work.
- **Meaning**: describe the video, e.g. *guy restoring an old boat*, and it finds videos about it even with other
  words. Runs on a local model; counts as AI for the kill switch.

## How do the timeline and filters work?
<!-- id: history-timeline; pages: /history -->
The month bars show how much you watched: number of watches, or estimated hours with **Hours** under the
timeline. Click one to narrow to that month. The timeline follows your search, so
it shows *when* you watched a topic. Also filter by dates, channel (click a channel name) and length. Badges above
the list show active filters; ✕ clears one.

## How is watch time estimated?
<!-- id: watch-time; pages: /history /settings -->
For every watch: the video's length × how much of it you watched. The percent comes from, in this order:
1. your own, set with **▾** next to **Watched** (or **✓ Watched** on a History row);
2. YouTube's red progress bar, which **Sync recent history** reads for your recent history (the thin bar on the thumbnail);
3. otherwise what you pick in **Unknown counts as** (on **Settings → Activity → Watch time** and above the History
   list; one setting, it applies at once):
   - **100%**: every such watch counts in full;
   - **config.toml** (the default): `assume_watched_pct` from `config.toml` or **Settings → Configure**, 100% if it isn't set;
   - **Average** / **Median** of the known percents (yours and YouTube's), 100% while there are none.

   Takeout has no progress, so older history always uses this.

One watch counts at most 4 hours (`max_watch_hours`), because 24/7 live streams report years as their length. Re-watches
count again. Videos without a known length (look up details first) are left out and the line above the list says
how many. It is shown with ≈: above the History list, per day, in the timeline (**Hours**) and on **Settings**
(**Watched** tile and **Watch time** in the activity chart).

## What do Look up details and Index for meaning search do?
<!-- id: history-setup; pages: /history -->
One-time setup, later syncs only process new videos:
- **Look up details**: length, description and tags from the YouTube Data API (about 1 unit per 50 videos; needs
  `YOUTUBE_API_KEY`). Resumes if the daily quota runs out.
- **Index for meaning search**: builds the local search index. Best after looking up details.

## What does Add to yt-triage do?
<!-- id: history-add; pages: /history -->
Copies a watched video into your library (untriaged, marked watched, source *Watch History*) so you can triage,
summarize or search it with the chat. Rating it does the same.
