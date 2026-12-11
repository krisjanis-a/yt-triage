# Getting started

The basics: what yt-triage is, the layout and the first things to set up.

## What is yt-triage?
<!-- id: what-is-it; pages: / /help -->
It keeps an eye on your YouTube subscriptions, Watch Later and playlists so you don't have to scroll YouTube.
Every new video gets a **verdict** from the AI:

- **Watch**: worth seeing as a video.
- **Summary**: the information may be useful, but reading a summary is enough.
- **Skip**: not worth your time.

**Home** gives you a few picks to watch and your viewing stats; the **Feed** is the full queue, instead of YouTube's
home page. Everything is stored on this machine, and
nothing on your YouTube account changes unless you approve it.

## How is the screen laid out?
<!-- id: layout; pages: / /feed /help -->
- **Top bar**: search, the **Activity** list of running jobs, **Check now** and the **AI on / AI OFF** switch.
- **Left menu**: Home, then Feed, Channels, Playlists and History (your library), then Apps, Chat, Help and Settings.
- The **?** button in the top bar opens help for the page you are on.
- Above each page title: **‹ Back** and **Forward ›**, named after the page they lead to. They follow your path in
  this tab, like the browser's buttons, but skip filter and search changes on the same page. Opened a page directly?
  **‹ Back** then leads up to its section (for example **Playlists** from the playlist browser).

## What is on the Home page?
<!-- id: home; pages: / -->
A quick check-in:

- **Picks**: five Watch videos to start with. The tabs switch between **Top picks**, **Under 15 min**, **This week**,
  **Channels you love** (rated 8 or higher) and two topics from your queue. Hover a thumbnail and press ▶ to watch.
- **Your week / month**: videos watched, watch time, channels and channels new to you, compared with the period
  before, plus hours per day and your most watched channels. **Last 7 days / Last 30 days** switches the period.
  Fewer videos and less watch time show green, more show red.
- **Habits**: whether your viewing is getting better, one tile per signal, with a tip.
- **Noticed**: a few facts about your viewing.
- **Waiting for you**: how many videos are open per verdict; click one to open that part of the **Feed**.

Old Feed bookmarks (`/?verdict=…`) still open the Feed, which now lives at `/feed`.

## How are the Home picks chosen?
<!-- id: home-picks; pages: / -->
From your open Watch videos (not watched, not hidden). Each tab takes the best-scored candidates and draws five at
random, higher scores more often, so good videos come up regularly without the list always being the same. The mix
changes by itself every 4 hours; **Shuffle** draws a new one right away. A video shows in one tab only.

## Where do the Home facts come from?
<!-- id: home-facts; pages: / -->
They are counted from your watch history and library, with no AI involved: your busiest hour and day, new channels,
rewatches, video length, topics and so on (time, late nights, Shorts and Skip videos are under **Habits**). Only
facts the numbers support are shown, four at a time, and they rotate with the picks. Watch time uses the same
estimate as **History**. Facts need watch history: import it on the **History** page.

## What do the Home habit colors mean?
<!-- id: home-habits; pages: / -->
**Habits** checks whether your viewing is getting better: less time, and better time. Each tile compares this period
with the one before (up to the same time of day): **green** is better, **yellow** is about the same, **red** is worse,
and grey means there is not enough data to compare yet. Each comes with a tip.

- **Watch time**: less is better.
- **After midnight**, **Shorts**, **Left early** (opened but left before 25%) and **Watched Skip videos**: a smaller
  share is better.
- **AI agrees with you**: how often the AI's verdict fits your rating (7–10 Watch, 5–6 Summary, 0–4 Skip). The trend
  compares what you rated in the last 30 days with what you rated before, so re-triaging old videos doesn't count as
  progress. It needs at least 10 rated videos on each side.

A high share of Watch verdicts is not a bad sign, so it isn't colored.

## What should I set up first?
<!-- id: first-steps; pages: / /settings /channels /playlists -->
1. **Settings → Interest profile**: describe what you want to watch, read or skip. The AI reads it for every video.
2. **Channels**: connect your YouTube account (subscriptions then sync daily), or import `subscriptions.csv` from Google Takeout.
3. **Playlists → Import Watch Later** (needs a cookies file, see [Why is Import Watch Later greyed out?](/help#cookies)).
4. Press **Check now** in the top bar.

## Is there a guided tour?
<!-- id: tour; pages: / /help -->
Yes. **Help → Guided tour** walks through the app with popovers on the real buttons. Take the whole tour or replay
one part; **▶ Tour this page** in the **?** panel shows only the page you are on. End it any time with × or Esc.
When a part of the tour changes in a new version, the **Help** menu entry shows a dot and the part is marked
*updated*.

## Where do the small ? icons lead?
<!-- id: help-tips; pages: / /channels /playlists /settings/profile -->
Next to some controls there is a small **?**. It opens the help panel on the answer about that control.

## What does Check now do?
<!-- id: check-now; pages: / /channels /settings -->
It checks every followed channel for new videos, triages them (when automatic triage is on) and updates the search
index. The same check also runs on its own every few hours (**Check subscriptions every** in **Settings → Configure**). Progress shows
in the **Activity** list next to the button.

## What is the Activity list?
<!-- id: activity; pages: / /feed -->
The icon left of **Check now** shows background jobs: checks, triage, imports, syncs and summaries. Open it to see
progress; **Clear finished** tidies the list. Every job is also kept under **Settings → Recent runs**.

## Does the page update by itself?
<!-- id: live-updates; pages: / /feed -->
Yes. When a job finishes, lists refresh. On the Feed, new results are offered with a prompt instead of reshuffling
cards under your cursor.

## How do I search?
<!-- id: search-box; pages: / /feed /history -->
The search box in the top bar searches titles, channels and topics in the Feed. On the Feed it keeps your current
filters; from any other page it opens the Feed and searches everything. To search what you watched on YouTube, use **History**.
