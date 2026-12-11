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
Google may end the history export's access too, because both use the same Google app. If it does, the History page
shows **Reconnect** within a minute.

## Why does it say Reconnect?
<!-- id: google-reconnect; pages: /channels /history -->
The subscription sync (Channels) and the daily history export (History) are two sign-ins to the same Google app,
"yt-triage". yt-triage checks both with Google when it starts, after you connect one, and once a day. A sign-in that
stopped working shows **Reconnect** on its page and a note in the activity panel. Common causes:
- you removed yt-triage at myaccount.google.com/connections, which ends **both**: reconnect both;
- the history export's access ran out (30 or 180 days, as picked on Google's screen). The History box shows the
  date, assuming 180 days, and warns a week ahead.

## Why is the video count lower than on YouTube?
<!-- id: channel-count; pages: /channels /channel/ -->
It counts only videos stored here: recent ones found by checks (videos older than `max_age_days` are ignored on a
channel's first check), plus any from Watch Later and imported playlists.

## What is on a channel page?
<!-- id: channel-page; pages: /channel/ -->
The channel's rating, your comment on the channel (triage reads it for that channel's videos), and its stored videos with the
same actions as the Feed.
