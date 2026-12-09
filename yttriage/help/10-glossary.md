# Glossary

Words used across the app.

## Triage
<!-- id: g-triage -->
Deciding for each video whether it is **Watch**, **Summary** or **Skip**. Done by free rules first, then the AI.

## Verdict
<!-- id: g-verdict -->
The result of triage: Watch, Summary or Skip. Set by a rule, the AI, MCP or you.

## Source
<!-- id: g-source -->
Where a video came from: a subscription, an imported playlist (e.g. Watch Later) or your watch history.

## Open video
<!-- id: g-open -->
Not watched and not hidden: still waiting in the Feed. The menu badges count open videos.

## Pending change
<!-- id: g-pending -->
A Watch Later change (remove, move, copy) waiting for your **Approve** on the curator's Pending tab.

## Output
<!-- id: g-output -->
A Markdown document saved by an app, the chat or MCP. Listed under **Apps → Outputs**.

## Run / job
<!-- id: g-run -->
A background task: check, triage, import, sync, summary. Shown in **Activity** and **Settings → Recent runs**.

## Cookies file
<!-- id: g-cookies -->
`data/cookies.txt`, your browser's YouTube login exported to a file. Needed for Watch Later, private playlists,
history sync and applying approved changes.

## Embeddings / meaning search
<!-- id: g-embeddings -->
A local model turns each video into numbers that capture its meaning, so search finds *deploying containers* when
the title says *Docker*. Runs on this machine.
