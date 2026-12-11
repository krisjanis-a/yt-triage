// The guided tour, in full-tour order. Anchors are data-tour="…" attributes in the pages; tests/test_help.py checks
// that every anchor named here exists in the frontend source. Raise a chapter's version when it changes noticeably.
import { get } from '../../api/client';
import type { Chapter } from './types';

const exact = (p: string) => (path: string) => path === p;
const under = (p: string) => (path: string) => path.startsWith(p);

/** Any stored video, for the video-page chapter: the best Watch first, otherwise anything. */
async function someVideo(): Promise<string> {
  for (const params of [{ verdict: 'watch' }, { verdict: 'all', show: 'all' }]) {
    const r = await get<{ rows: { id: string }[] }>('/api/videos', params).catch(() => ({ rows: [] }));
    if (r.rows[0]) return `/video/${encodeURIComponent(r.rows[0].id)}`;
  }
  return '/feed';
}

export const CHAPTERS: Chapter[] = [
  {
    id: 'basics', title: 'Getting around', version: 2,
    summary: 'The menu, search, Check now, the AI switch and where help lives.',
    segments: [{
      url: () => '/', match: exact('/'),
      steps: [
        { title: 'Welcome to yt-triage', body: 'A short tour of the main parts. End it any time with × or Esc, and replay any part from Help.' },
        { anchor: 'nav.main', title: 'Main menu', side: 'right',
          body: 'Home first, then your library (Feed, Channels, Playlists, History); Apps, Chat, Help and Settings below.' },
        { anchor: 'mast.search', title: 'Search', side: 'bottom',
          body: 'Searches titles, channels and topics. On the Feed it keeps your filters; elsewhere it opens the Feed and searches everything.' },
        { anchor: 'mast.check', title: 'Check now', side: 'bottom', align: 'end',
          body: 'Checks your channels for new videos and triages them. It also runs by itself every few hours. Progress shows in the Activity list beside it.' },
        { anchor: 'mast.ai', title: 'AI switch', side: 'bottom', align: 'end',
          body: 'One click stops all AI: triage, summaries, chat, MCP. Checks and imports keep running.' },
        { anchor: 'mast.help', title: 'Help for this page', side: 'bottom', align: 'end',
          body: 'Opens answers for the page you are on, a search over all help, and an assistant you can ask about the app.' },
      ],
    }],
  },
  {
    id: 'home', title: 'Home', version: 2,
    summary: 'Picks to watch now, your viewing stats and what is waiting.',
    segments: [{
      url: () => '/', match: exact('/'),
      steps: [
        { anchor: 'home.picks', title: 'Picks', side: 'bottom',
          body: 'Five Watch videos to start with. The tabs switch between top picks, short ones, this week, channels you love and topics. Hover a thumbnail and press ▶ to watch.' },
        { anchor: 'home.shuffle', title: 'Shuffle', side: 'bottom', align: 'end',
          body: 'The picks are drawn at random from your best Watch videos and change every 4 hours. Shuffle draws a new mix now.' },
        { anchor: 'home.stats', title: 'Your week', side: 'left',
          body: 'What you watched, how long, and how that compares with the period before: green when you watched less, red when more. Hover a bar for that day.' },
        { anchor: 'home.habits', title: 'Habits', side: 'top', optional: true,
          body: 'Is your viewing getting better? Each tile is green (better), yellow (no change) or red (worse) against the period before, with a tip.' },
        { anchor: 'home.period', title: 'Week or month', side: 'bottom', align: 'end',
          body: 'Switch the stats and facts between the last 7 and the last 30 days.' },
        { anchor: 'home.facts', title: 'Noticed', side: 'top',
          body: 'A few facts counted from your history, no AI involved. They rotate with the picks.' },
        { anchor: 'home.queue', title: 'Waiting for you', side: 'top', align: 'end',
          body: 'Open videos per verdict. Click one to open that part of the Feed.' },
      ],
    }],
  },
  {
    id: 'feed', title: 'The Feed', version: 3,
    summary: 'Verdicts, filters and what to do with each video.',
    segments: [{
      url: () => '/feed', match: exact('/feed'),
      steps: [
        { anchor: 'feed.chips', title: 'Verdicts', side: 'bottom',
          body: 'Watch = worth seeing as a video. Summary = reading is enough. Skip = not worth your time. The numbers are videos still waiting.' },
        { anchor: 'feed.filters', title: 'Filters', side: 'bottom',
          body: 'Watched or not, source (subscriptions, Watch Later, a playlist), sort order and length. They stay in the address, so you can bookmark a view.' },
        { anchor: 'video.why', title: 'Why this verdict', side: 'bottom', optional: true,
          body: 'The AI’s one-line reason. It only reads the title, channel, length, description and top comments, plus your profile and channel rating.' },
        { anchor: 'video.actions', title: 'Act on a video', side: 'top', optional: true,
          body: 'Watch opens YouTube and marks it watched. Details shows the summary. Rate and comment are private notes. Watched and Hide take it out of the Feed; ▾ next to Watched says how much you saw.' },
        { anchor: 'feed.shortcuts', title: 'Keyboard', side: 'bottom', align: 'end',
          body: 'j / k to move, Enter for details, o to watch, w for watched, x to hide.' },
      ],
    }],
  },
  {
    id: 'video', title: 'A video page', version: 1,
    summary: 'Verdict, your comment and summaries.',
    segments: [{
      url: someVideo, match: under('/video/'),
      steps: [
        { anchor: 'vpage.verdict', title: 'AI verdict', side: 'bottom',
          body: 'The verdict, score and reason. Click watch, summary or skip to set it yourself, or Re-triage to ask the AI again.' },
        { anchor: 'vpage.comment', title: 'My comment', side: 'top',
          body: 'Your private note on the video, kept for later AI evaluation. Never posted to YouTube.' },
        { anchor: 'vpage.summary', title: 'Summary', side: 'top',
          body: 'Summarize fetches the transcript and writes key points with timestamps (one AI call). It is stored, so reading it again is free.' },
      ],
    }],
  },
  {
    id: 'channels', title: 'Channels & ratings', version: 1,
    summary: 'Following channels and how ratings steer triage.',
    segments: [{
      url: () => '/channels', match: exact('/channels'),
      steps: [
        { anchor: 'channels.account', title: 'Subscriptions', side: 'bottom',
          body: 'Connect your YouTube account once and your subscription list syncs every day. Without it, import subscriptions.csv from Google Takeout.' },
        { anchor: 'channels.legend', title: 'Channel ratings', side: 'bottom',
          body: '10 = always Watch, no AI call. 1–9 = the AI weighs your trust. 0 = collected but auto-skipped. Unrated = the AI judges the video alone.' },
      ],
    }],
  },
  {
    id: 'watchlater', title: 'Watch Later cleanup', version: 2,
    summary: 'Importing playlists and cleaning up Watch Later safely.',
    segments: [
      {
        url: () => '/playlists', match: exact('/playlists'),
        steps: [
          { anchor: 'playlists.import', title: 'Import', side: 'bottom',
            body: 'Import Watch Later (needs a cookies file), any playlist by URL, or several of your own at once with Browse my playlists. Imported playlists are triaged only when you press Triage.' },
          { anchor: 'playlists.acts', title: 'Playlist actions', side: 'top', optional: true,
            body: 'Refresh re-imports, Triage judges the untriaged videos, Curate opens the Watch Later cleanup. Remove only forgets it here.' },
        ],
      },
      {
        url: () => '/curate', match: exact('/curate'),
        steps: [
          { anchor: 'curate.filters', title: 'Find videos', side: 'top',
            body: 'Combine keywords, topic, meaning, verdict, channel rating, age, length, unavailable or duplicate videos.' },
          { anchor: 'curate.prompt', title: 'Ask the AI to pick', side: 'top',
            body: 'Describe what to find, e.g. “news that is outdated by now”. The result can be combined with the filters.' },
          { anchor: 'curate.tabs', title: 'Nothing changes until you approve', side: 'bottom',
            body: 'Ticked videos go to Pending. Only Approve changes YouTube, and Done lets you put removed or moved videos back.' },
        ],
      },
    ],
  },
  {
    id: 'history', title: 'History', version: 2,
    summary: 'Searching everything you watched, by words or meaning.',
    segments: [{
      url: () => '/history', match: exact('/history'),
      steps: [
        { anchor: 'history.search', title: 'Search your history', side: 'bottom',
          body: 'Text finds the words; Meaning finds videos about something, even in other words (“guy restoring an old boat”).' },
        { anchor: 'history.timeline', title: 'Timeline', side: 'bottom', optional: true,
          body: 'How much you watched per month, as watches or estimated hours. It follows your search, so it shows when you watched a topic. Click a month to narrow.' },
        { anchor: 'history.sources', title: 'Sources & indexing', side: 'top',
          body: 'Import Google Takeout or sync recent history, then look up details and build the meaning-search index once.' },
      ],
    }],
  },
  {
    id: 'ai', title: 'Apps & chat', version: 2,
    summary: 'Mini-apps, saved documents and the library chat.',
    segments: [
      {
        url: () => '/apps', match: exact('/apps'),
        steps: [
          { anchor: 'apps.tiles', title: 'Apps', side: 'bottom',
            body: 'Learning plans from a playlist, a subscription digest and the Watch Later curator. Results are saved to Outputs.' },
        ],
      },
      {
        url: () => '/chat', match: under('/chat'),
        steps: [
          { anchor: 'chat.ask', title: 'Chat about your library', side: 'top',
            body: 'Ask what to watch, what was said in a video, or for a plan. It reads your library only and can propose Watch Later changes for you to approve.' },
          { anchor: 'chat.model', title: 'Model and effort', side: 'top', optional: true,
            body: 'Pick another model or effort for this chat. Default follows Settings → Configure.' },
        ],
      },
    ],
  },
  {
    id: 'settings', title: 'Settings & profile', version: 3,
    summary: 'The overview, your interest profile and AI costs.',
    segments: [
      {
        url: () => '/settings', match: exact('/settings'),
        steps: [
          { anchor: 'settings.kpis', title: 'Overview', side: 'bottom',
            body: 'Your library, queue, AI spend and job health at a glance.' },
          { anchor: 'settings.sections', title: 'Sections', side: 'top',
            body: 'Interest profile, AI usage (every call with its cost), connections and recent runs. Look at Recent runs first when something didn’t happen.' },
        ],
      },
      {
        url: () => '/settings/profile', match: exact('/settings/profile'),
        steps: [
          { anchor: 'profile.editor', title: 'Interest profile', side: 'top',
            body: 'The AI reads this for every batch of videos. Be concrete: name topics, formats and creators under Watch, Summary is enough and Skip.' },
          { anchor: 'profile.learned', title: 'What the AI learned', side: 'bottom', optional: true,
            body: 'Open this tab for a summary the AI builds from your ratings, comments, playlists and viewing. Triage reads it next to your profile; your rules win where they disagree.' },
          { anchor: 'profile.suggestions', title: 'Suggestions', side: 'bottom', optional: true,
            body: 'In this tab the AI reads your history and ratings and suggests rules. Add the ones you agree with.' },
        ],
      },
    ],
  },
];

/** The chapter (and its segment) that covers a page, for "Tour this page". */
export function chapterForPath(path: string): { chapter: Chapter; segment: number } | null {
  // the specific chapters first: on the Feed, "Tour this page" means the Feed chapter, not Getting around
  for (const chapter of [...CHAPTERS.slice(1), CHAPTERS[0]]) {
    const segment = chapter.segments.findIndex((s) => s.match(path));
    if (segment >= 0) return { chapter, segment };
  }
  return null;
}
