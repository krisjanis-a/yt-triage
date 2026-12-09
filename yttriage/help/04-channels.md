# Channels & ratings

The channels you follow and how much you trust them.

## What do channel ratings do?
<!-- id: channel-ratings; pages: /channels /channel/ /video/ /curate -->
- **10 · always watch**: every new video goes to Watch, without an LLM call.
- **1–9**: the AI triages, weighing your rating (9 = consistently excellent, 5 = average, 1 = rarely worth it).
  A good channel can still post a Skip.
- **Unrated**: the AI judges on the video alone.
- **0 · mute**: videos are still collected but auto-skipped.

Ratings apply to new triage. To re-judge the existing queue, use **Settings → Interest profile → Re-triage**, or
**Re-triage** on a single video.

## How do I add channels?
<!-- id: add-channels; pages: /channels -->
Two ways:
- **Connect YouTube account**: your subscription list syncs every 24 hours (read-only access). Needs a one-time
  Google Cloud setup, described under *One-time setup* on the Channels page.
- **Import** `subscriptions.csv` from Google Takeout (or an OPML file). Then press **Check now**.

New subscriptions on YouTube appear after the next sync.

## How do I stop following a channel?
<!-- id: unfollow; pages: /channels -->
**Remove** stops following it in yt-triage only; your YouTube subscription stays and stored videos stay.
Channels synced from your account can't be removed here: unsubscribe on YouTube (the next sync removes it) or
rate it **0**.

## What does Disconnect do?
<!-- id: disconnect; pages: /channels -->
It revokes yt-triage's access at Google and deletes the stored sign-in. Your channels stay; they just stop syncing.

## Why is the video count lower than on YouTube?
<!-- id: channel-count; pages: /channels /channel/ -->
It counts only videos stored here: recent ones found by checks (videos older than `max_age_days` are ignored on a
channel's first check), plus any from Watch Later and imported playlists.

## What is on a channel page?
<!-- id: channel-page; pages: /channel/ -->
The channel's rating, your comment on the channel (kept for later AI evaluation), and its stored videos with the
same actions as the Feed.
