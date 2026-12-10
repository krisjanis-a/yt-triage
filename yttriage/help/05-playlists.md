# Playlists & Watch Later

Importing Watch Later and other playlists, and cleaning up Watch Later safely.

## How do I import Watch Later?
<!-- id: import-wl; pages: /playlists -->
**Playlists → Import Watch Later**. YouTube has no API for Watch Later, so it is read with a cookies file from your
browser. **Refresh** on the playlist card imports it again to pick up changes.

## Why is Import Watch Later greyed out?
<!-- id: cookies; pages: /playlists /history /settings -->
There is no cookies file (`data/cookies.txt`). To create one:
1. Install a cookies.txt exporter extension (e.g. "Get cookies.txt LOCALLY").
2. Open a **private/incognito window**, log in to YouTube, open your Watch Later.
3. Export cookies for youtube.com to `data/cookies.txt`, then close the private window **without logging out**.

Cookies from a private window last much longer. If an import comes back empty, export again. The file stays on
this machine and is never given to the AI.

## How do I import another playlist?
<!-- id: import-playlist; pages: /playlists -->
Paste its URL and press **Import playlist**. Public and unlisted playlists work without cookies; private ones need
the cookies file.

## How do I import several of my playlists at once?
<!-- id: playlist-browser; pages: /playlists/browse /playlists /apps -->
Open **Browse my playlists** on the Playlists page (or **Apps → Playlist browser**). It lists every playlist in your
YouTube library: your own, ones you saved from other channels, Watch Later and Liked videos. Tick the ones you want
(**Select all** ticks every shown playlist that isn't imported yet) and press **Import**. They are imported one after
another in the background and their videos join your Feed. Ticking a playlist marked **Imported** refreshes it.
It reads your library with the cookies file (see [Why is Import Watch Later greyed out?](/help#cookies)); press
**Reload from YouTube** after changing playlists there.

## Are imported playlists triaged automatically?
<!-- id: playlist-triage; pages: /playlists -->
No. Press **Triage** on the playlist card. It tells you roughly how many LLM calls it takes (about one per 15
videos); free rules (muted channels, Shorts, length) run first.

## What does Remove on a playlist do?
<!-- id: remove-playlist; pages: /playlists -->
Removes it from yt-triage only. Nothing changes on YouTube, and you can import it again any time.
Videos that are also in another playlist, Watch Later or your subscriptions stay. Videos that were only in this
playlist are forgotten, unless you rated, commented on, watched, hid or summarised them: those stay in your Feed.

## How do I clean up Watch Later?
<!-- id: curator; pages: /curate /playlists /apps -->
Open **Curate** on the Watch Later card (or **Apps → Watch Later curator**):
1. **Filter**: combine keywords, triage topic, *Similar to* (meaning search), verdict, channel, channel rating,
   age, length, unavailable or duplicate videos. All filters must match.
2. Tick videos, choose **remove from Watch Later**, **move to playlist** or **copy to playlist**, then
   **Add to pending**.
3. **Pending** tab: review and **Approve**. Only now does YouTube change.
4. **Done** tab: every applied change; **Put back in Watch Later** undoes removes and moves.

## What is the prompt filter in the curator?
<!-- id: prompt-filter; pages: /curate -->
**Ask the LLM to pick videos**: describe what you want, e.g. *news that is probably outdated by now*. It checks the
current filter result (up to 600 videos), or the 300 best search matches when no filter is set, using titles and
metadata only. The result is saved; choose it under **Prompt filter result** to combine it with other filters.

## What is yt-purgatory?
<!-- id: purgatory; pages: /curate -->
The default playlist for **move to playlist**: a safe place for videos you are not sure about, instead of deleting
them. Missing playlists are created as private when the change is applied.

## Is it safe to approve changes?
<!-- id: approve-safety; pages: /curate -->
- Nothing on YouTube changes before you press **Approve**.
- Moves add to the target playlist first and remove from Watch Later only after that worked.
- Removes and moves can be undone from **Done** (deleted/private videos can't be put back).
- Up to 1,000 changes per run; the rest stay approved for **Resume**.

It uses youtube.com's internal API with your cookies, which YouTube can change without notice.

## Why did applying stop with "export cookies.txt again"?
<!-- id: cookies-expired; pages: /curate /playlists -->
YouTube signed the cookies out. Export a fresh `data/cookies.txt` (see [Why is Import Watch Later greyed out?](/help#cookies)),
then **Resume** on the Pending tab.

## What does "not duplicates" do?
<!-- id: duplicates; pages: /curate -->
The curator groups videos with very similar titles as possible duplicates. **not duplicates** tells it they are
different videos so it stops grouping them.

## Can the AI change my Watch Later?
<!-- id: ai-proposes; pages: /curate /chat -->
Only by *proposing* changes: they land on the **Pending** tab like your own and do nothing until you approve.
