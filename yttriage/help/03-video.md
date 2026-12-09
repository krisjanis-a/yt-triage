# Video page & summaries

Everything about one video: verdict, your notes, summary, transcript and comments.

## What is on a video page?
<!-- id: video-page; pages: /video/ -->
The player link and basic facts, the channel and its rating, the **AI verdict** with its reason, **My comment**,
the **Summary**, then the description, chapters, links from the description, the transcript and the top comments.

## How do summaries work?
<!-- id: summaries; pages: /video/ -->
**Summarize** fetches the transcript and makes one LLM call (the summary model). The summary has key points with
timestamps, useful links from the description and what the top comments add. It is stored, so reading it again is
free. **Re-summarize** writes a new one.

## Why did a summary fail or come out thin?
<!-- id: summary-fail; pages: /video/ -->
- No transcript: the summary falls back to the description and comments.
- YouTube blocks transcript requests after a few dozen in a short time; the block lifts after a while.
- AI is switched off.

## What does Re-triage do?
<!-- id: retriage; pages: /video/ -->
Runs the triage model again on this one video (one small LLM call). Useful after you changed your profile or
rated the channel.

## Why does the transcript take a moment to open?
<!-- id: transcript; pages: /video/ -->
It is fetched from YouTube the first time you open it, then stored. Stored transcripts are also searchable by the
chat (*what was said in…*).

## Where does the channel rating on a video page apply?
<!-- id: rate-from-video; pages: /video/ -->
To every video of that channel, also channels you don't follow. See [What do channel ratings do?](/help#channel-ratings).
