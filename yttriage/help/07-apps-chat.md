# Apps, outputs & chat

Mini-apps that build documents from your library, and the assistant that answers questions about it.

## What are Apps?
<!-- id: apps; pages: /apps /apps/ -->
Small tools that read your library and save a Markdown document to **Outputs**:
- **Learning plan / guide**: orders a themed playlist into stages with practice tasks. Uses stored summaries where
  they exist, otherwise descriptions.
- **Subscription digest**: what's new, grouped by verdict (no LLM cost).
- **Watch Later curator**: see [How do I clean up Watch Later?](/help#curator).

Apps marked **no LLM cost** make no AI calls.

## What are Outputs?
<!-- id: outputs; pages: /outputs /apps -->
Every document saved by apps, the chat and MCP. Open one to read it, **Download .md**, **Copy Markdown** or
**Delete**.

## What can the Chat do?
<!-- id: chat; pages: /chat /chat/ -->
Ask about your library in plain words: *what's worth watching from this week?*, *summarize everything about synth
sound design in Watch Later*, *make a 4-week plan from my drawing playlist*. It searches by meaning and exact words,
reads videos, transcripts and summaries, saves documents to Outputs and can propose Watch Later changes for you to
approve. It cannot change YouTube or browse the web.

Videos and channels in an answer link to their page in the app, so you can check the summary, verdict and rating
first; the small **↗** beside each opens it on YouTube.

Conversations are kept, grouped by day on the right; answers run on the server, so you can leave the page while it
works. **Copy** under an answer copies it as Markdown; the bin icon deletes the chat.

## Can I use a different model in one chat?
<!-- id: chat-model; pages: /chat /chat/ -->
Yes. Under the message box, pick a **model** and an **effort** for this conversation. They apply from your next
message on and stay with the chat; **Default** follows **Settings → Configure** (*Chat model*, *Chat effort*).
Higher effort is better at multi-step questions but slower and dearer; `$`, `$$`, `$$$` hint at the model's price.

The list shows the current AI provider's models only; switch the provider in **Settings → Configure**. A chat whose
model belongs to another provider goes back to the default. Effort is hidden for Ollama and other OpenAI-compatible
servers, which don't take it. Each answer shows the model that wrote it next to **Copy**. If a model refuses the
effort setting, the answer says so: pick another effort or model.

## Where do the suggested questions on the Chat page come from?
<!-- id: chat-suggestions; pages: /chat -->
A new chat shows a few questions tailored to your library: your playlists, frequent topics, Watch Later and history.
Click one to send it. At first they are built from your library without AI. With AI on, the help model (cheap) writes
sharper ones about once a day when you open the Chat page; **New ideas** asks for fresh ones now. Each costs one
small AI call and shows in **Settings → AI usage**.

## Chat or help assistant: which one do I use?
<!-- id: chat-vs-help; pages: /chat /chat/ /help -->
- **Chat** answers about your **videos**: what to watch, what was said, plans.
- The **help assistant** (the **?** button → *Ask*) answers how **yt-triage itself** works, using these help pages.

The Chat can also look things up in help, so either works for simple questions.

## What is MCP?
<!-- id: mcp; pages: /apps /settings -->
yt-triage can be used from Claude Code or Claude Desktop (`yttriage mcp`, registered in `.mcp.json`). Claude can then
search, triage, summarize and save outputs through your Claude subscription instead of API calls. MCP use does not
show in the AI usage log. The AI switch turns MCP off too.
