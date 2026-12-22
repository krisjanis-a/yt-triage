# Feed & triage

The Feed is your queue: what the AI found worth your time, newest decisions first.

## What's the difference between Watch, Summary and Skip?
<!-- id: verdicts; pages: /feed /video/ /playlists /curate -->
- **Watch**: worth your time *as a video*: craft, visuals, hands-on content you are learning, or something your
  profile says you always want. The AI is strict, so most videos are not Watch.
- **Summary**: possibly useful, but talking heads, news, opinions and listicles are faster to read. Open the video
  and press **Summarize**.
- **Skip**: not relevant, low substance, clickbait, drama, or on your profile's skip list.
- **Not triaged**: no verdict yet (new, or AI was off).

## What is the score?
<!-- id: score; pages: /feed /video/ -->
A 0–100 number the AI gives for how valuable the video is *to you*. **Sort: score** puts the best first. Compare
scores within your library; they are not a fixed scale.

## Why did a video get this verdict?
<!-- id: why-verdict; pages: /feed /video/ -->
The line under each card is the AI's reason. The AI only sees cheap signals: title, channel, length, the start of
the description, a few top comments, your channel rating and comment, your interest profile, what it learned
about you, and your ratings of comparable videos. It never watches the video.
If verdicts keep missing, improve the **Interest profile**, rate the channel, or rate and comment on a few videos. To check a single video again, open
it and press **Re-triage**.

## How do I change a verdict myself?
<!-- id: own-verdict; pages: /video/ -->
Open the video and click **watch**, **summary** or **skip** next to *AI verdict*. Re-triaging all videos after a
profile change keeps your own verdicts.

## What do the Feed filters do?
<!-- id: feed-filters; pages: /feed -->
- **Verdict chips** (Watch, Summary, Skip, Not triaged, All verdicts); the numbers are open videos.
- **Which videos**: *Not watched yet* (default), *Watched*, *Hidden* or *Everything*.
- **Source**: subscriptions, watch history or one imported playlist (e.g. Watch Later).
- **Sort**: score, newest, oldest, shortest, or playlist position.
- **Length**: any, or under 10/20/30/60 minutes.
- **🎧 Listenable**: only videos that work as audio, like a podcast.

**Show all** switches to every video; **Default view** goes back to Watch + not watched.
The filters live in the address, so you can bookmark a view.

## What does Listenable (🎧) mean?
<!-- id: listenable; pages: /feed /video/ /channel/ -->
A listenable video works as audio only: you can play it in the background like a podcast or audiobook (interviews,
talks, commentary). It is separate from the verdict, so a **Watch** or a **Summary** video can both be listenable.
- The AI guesses it at triage from the title, description, channel and length. It doesn't see the video, so it can be wrong.
- Press **🎧** on a card, or **🎧 yes** / **needs screen** on the video page, to set it yourself. **auto** goes back
  to the guess.
- On a channel page, **🎧 Mostly listenable** or **Mostly needs screen** sets it for all that channel's videos.
  A video's own setting still wins.
- Press **🎧 Listenable** in the Feed filters to get your listening queue.

## What happens when I press Watch?
<!-- id: watch-button; pages: /feed /video/ -->
YouTube opens in a new tab and the video is marked **watched**, so it leaves the Feed. Undo from the message that
appears, or press **✓ Watched** again.

## What is the difference between Watched and Hide?
<!-- id: watched-vs-hide; pages: /feed /video/ -->
Both take the video out of the Feed. **Watched** means you saw it; **Hide** means "not interested". Find them again
with *Which videos → Watched* or *Hidden*, and press the button again to undo. Neither changes anything on YouTube.

## How do I say how much of a video I watched?
<!-- id: watched-amount; pages: /feed /video/ /channel/ /history -->
Press **▾** next to **Watched** and pick **1% / 10% / 25% / 50% / 75% / 100%**, or type your own percent and press **Set**.
It marks the video watched too, so it leaves the Feed, and the bar under the thumbnail shows how far you got. The
percent is only used to estimate your watch time on **History** and **Settings**
(see [How is watch time estimated?](/help#watch-time)). A plain **Watched** click keeps the amount unknown;
**Don't know** forgets one you set.
On **History**, press **✓ Watched** on a row to set it.

Below 5% the button says **✓ Opened** instead of **✓ Watched**: it counts as watched, but you only opened it (pick
**1%** for a video you opened and left). On **History**, YouTube's progress bar counts too when you haven't set a
percent: the button then shows YouTube's percent, and a percent you pick replaces it (syncs never overwrite yours). Change the 5% in **Settings → Configure** (*Show "Opened" instead of "Watched" below*; 0 turns it off).

## Are there keyboard shortcuts?
<!-- id: shortcuts; pages: /feed /channel/ -->
Yes, in video lists: **j / k** next / previous, **Enter** details, **o** watch on YouTube (marks watched),
**w** toggle watched, **x** hide / unhide. The **Keyboard shortcuts** button above the list shows them.

## How do I switch between list and grid?
<!-- id: layout-toggle; pages: /feed /channel/ -->
Use the layout buttons at the right of the filter row: list, 3 per row or 5 per row. The choice is remembered.

## What does the rating on a video card do?
<!-- id: video-rating; pages: /feed /video/ /history -->
**☆ Rate** is your own 0–10 rating of that video. The AI learns from it: it shapes
[What the AI learned](/help#learned-profile), and when a new video looks comparable (same channel, or similar in
meaning), triage sees your rating as an example. Rating doesn't re-triage the video itself.

## What is the Comment button on a card?
<!-- id: video-comment; pages: /feed /video/ /history /curate /channel/ -->
**Comment** on a card in the Feed, a channel, History or the curator opens a small window with your private note
on that video. Press **Save** (or **Ctrl + Enter**); clear the text and save to remove it. On a video page the
**My comment** box saves when you click away. The AI learns from your comments, the strongest hint of what you
liked or not; they are never posted to YouTube.
Commenting on a History video that isn't in yt-triage yet adds it, like rating does.

## Why are some videos Not triaged?
<!-- id: untriaged; pages: /feed /playlists -->
Triage runs after each check when automatic triage is on (`[triage] auto`). Videos stay untriaged when AI is
switched off, when triage failed (see **Settings → Recent runs**), or for imported playlists, which you triage
yourself. On *Not triaged*, press **Triage now**.

## Why did a Short or a very long video go straight to Skip?
<!-- id: rule-skip; pages: /feed /video/ -->
Some videos are decided by rule, for free, before the AI: Shorts (`skip_shorts`), videos outside the length limits
(`min_duration_s` / `max_duration_s`) and channels you rated **0**. Channels rated **10** go straight to Watch.
The reason then says which rule fired. With `skip_shorts` on, new uploads are read from each channel's Videos tab
feed, which has no Shorts, so channels that post many Shorts can't crowd their real videos out of a check.
