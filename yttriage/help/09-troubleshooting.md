# Troubleshooting

When something doesn't happen the way you expect.

## No new videos appear
<!-- id: no-new-videos; pages: / /feed /channels -->
- Check **Settings → Recent runs** for a failed check.
- Are channels followed? See **Channels**.
- A channel's first check ignores videos older than `max_age_days`.
- Press **Check now** and watch the **Activity** list.

## Videos stay Not triaged
<!-- id: stuck-untriaged; pages: /feed /settings -->
Is AI on (top bar)? Is automatic triage on (**Settings → Connections & schedule**)? Did the last triage run fail
(**Recent runs**)? Imported playlists are never triaged automatically: press **Triage** on the playlist.

## There are no comments or exact lengths
<!-- id: no-api-key; pages: /video/ /settings -->
That needs a `YOUTUBE_API_KEY` in `.env` (free, 10,000 units a day). Without it, metadata comes from yt-dlp, which
is slower and has no comments.

## Watch Later import comes back empty
<!-- id: wl-empty; pages: /playlists -->
The cookies expired. Export `data/cookies.txt` again from a private window (see [Why is Import Watch Later greyed out?](/help#cookies)).

## History sync says I'm not logged in
<!-- id: history-login; pages: /history -->
The cookie export needs the `LOGIN_INFO` cookie. Watch Later works without it, history doesn't. Export again from
a fresh private window.

## Transcripts or summaries keep failing
<!-- id: transcript-blocked; pages: /video/ -->
YouTube blocks transcript requests after a few dozen in quick succession, and blocks cloud servers entirely. Wait a
while and try again. Summaries fall back to the description and comments.

## The AI banner says AI is switched off
<!-- id: ai-off-banner; pages: / -->
Press **AI OFF** in the top bar to switch it back on. If the banner says *Forced by YTTRIAGE_AI_OFF*, remove that
line from `.env` and restart.
