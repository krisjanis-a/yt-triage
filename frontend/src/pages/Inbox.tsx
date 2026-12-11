import { useCallback, useMemo } from 'react';
import { Link, useNavigate, useSearchParams } from 'react-router';

import { post } from '../api/client';
import { flatRows, queryClient, useSources, useVideos, type VideoFilters } from '../api/queries';
import { LayoutToggle } from '../components/LayoutToggle';
import { KeyboardHelp, VideoList } from '../components/VideoList';
import { Async, LoadMore, useTitle } from '../components/ui';
import { num } from '../lib/format';
import { kick, useLiveState, useManualRefreshPrompt } from '../lib/jobs';
import { LAYOUTS, usePref } from '../lib/prefs';
import { toast } from '../lib/toast';
import { HelpTip } from '../guidance/HelpTip';
import '../styles/inbox.css';

const VERDICT_CHIPS = [
  ['watch', 'Watch', 'var(--watch)'],
  ['summary', 'Summary', 'var(--summary)'],
  ['skip', 'Skip', 'var(--skip)'],
  ['untriaged', 'Not triaged', ''],
  ['all', 'All verdicts', ''],
] as const;
const SHOWS = [['unwatched', 'Not watched yet'], ['watched', 'Watched'], ['hidden', 'Hidden'], ['all', 'Everything']] as const;
const ORDERS = ['score', 'newest', 'oldest', 'shortest', 'position'];

function useFilters(): VideoFilters {
  const [p] = useSearchParams();
  return useMemo(() => ({
    verdict: p.get('verdict') || 'watch',
    source: p.get('source') || '',
    show: p.get('show') || 'unwatched',
    q: p.get('q') || '',
    order: p.get('order') || 'score',
    max_min: Number(p.get('max_min') || 0),
    channel: '',
    listen: p.get('listen') === 'yes' ? 'yes' : '',
  }), [p]);
}

/** URL for the Feed with some filters changed; defaults are left out of the URL. */
function feedUrl(f: VideoFilters, change: Partial<VideoFilters>) {
  const n = { ...f, ...change };
  const p = new URLSearchParams();
  if (n.verdict !== 'watch') p.set('verdict', n.verdict);
  if (n.source) p.set('source', n.source);
  if (n.show !== 'unwatched') p.set('show', n.show);
  if (n.q) p.set('q', n.q);
  if (n.order !== 'score') p.set('order', n.order);
  if (n.max_min) p.set('max_min', String(n.max_min));
  if (n.listen) p.set('listen', n.listen);
  const s = p.toString();
  return s ? `/feed?${s}` : '/feed';
}

export function InboxPage() {
  const f = useFilters();
  const navigate = useNavigate();
  const q = useVideos(f);
  const { data: sources = [] } = useSources();
  const [layout, setLayout] = usePref('feed.layout', 'list', LAYOUTS);
  const counts = useLiveState().data?.counts.verdicts ?? {};
  useTitle('Feed');

  // jobs finished: offer the new list instead of reshuffling cards under the cursor
  const refresh = useCallback(() => void queryClient.refetchQueries({ queryKey: ['videos'], type: 'active' }), []);
  useManualRefreshPrompt(refresh);

  const set = (change: Partial<VideoFilters>) => navigate(feedUrl(f, change));
  const everything = f.verdict === 'all' && f.show === 'all' && !(f.source || f.q || f.max_min || f.listen);
  const plTitle = useMemo(() => Object.fromEntries(sources.map((s) => [s.id, s.title])), [sources]);

  return (
    <div className="p-inbox">
      <nav className="chips" aria-label="Verdict" data-tour="feed.chips">
        {VERDICT_CHIPS.map(([v, label, color]) => (
          <Link key={v} to={feedUrl(f, { verdict: v })} className={f.verdict === v ? 'on' : ''}>
            {color && <span className="d" style={{ background: color }} />}
            {label}
            {v !== 'all' && !!counts[v] && <span className="c">{counts[v]}</span>}
          </Link>
        ))}
        <Link to={everything ? '/feed' : '/feed?verdict=all&show=all'} className={`showall ${everything ? 'on' : ''}`}
          title={everything ? 'Back to the default view (Watch, not watched yet)' : 'Every video: any verdict, watched or not, any source and length'}>
          {everything ? 'Default view' : 'Show all'}
        </Link>
        <HelpTip id="verdicts" label="What do Watch, Summary and Skip mean?" />
      </nav>
      <div className="filters" data-tour="feed.filters">
        <form onSubmit={(e) => e.preventDefault()}>
          <select value={f.show} title="Which videos" onChange={(e) => set({ show: e.target.value })}>
            {SHOWS.map(([s, l]) => <option key={s} value={s}>{l}</option>)}
          </select>
          <select value={f.source} onChange={(e) => set({ source: e.target.value })}>
            <option value="">All sources</option>
            <option value="sub">Subscriptions</option>
            <option value="history">Watch History</option>
            {sources.map((s) => (
              <option key={s.id} value={s.id}>{s.title} ({s.item_count ?? 0})</option>
            ))}
          </select>
          <select value={f.order} title="sort" onChange={(e) => set({ order: e.target.value })}>
            {ORDERS.map((o) => <option key={o} value={o}>Sort: {o}</option>)}
          </select>
          <select value={f.max_min} title="maximum length" onChange={(e) => set({ max_min: Number(e.target.value) })}>
            <option value={0}>Any length</option>
            {[10, 20, 30, 60].map((m) => <option key={m} value={m}>Under {m} min</option>)}
          </select>
          <button type="button" className={`listen-filter ${f.listen ? 'cur' : ''}`} aria-pressed={!!f.listen}
            onClick={() => set({ listen: f.listen ? '' : 'yes' })}
            title={f.listen ? 'Show every video again' : 'Only videos that work as audio, like a podcast'}>
            🎧 Listenable
          </button>
          <HelpTip id="listenable" label="What does Listenable mean?" />
        </form>
        <span className="spacer" />
        <KeyboardHelp />
        <LayoutToggle value={layout} onChange={setLayout} />
      </div>
      <Async q={q}>
        {({ pages }) => { const data = pages[0]; const rows = flatRows(pages, (r) => r.id); return (
          <>
            <p className="muted small tally">
              {num(data.total)} videos · {data.hours.toFixed(1)} h of watching
              {f.q && <> · matching “{f.q}” <Link to={feedUrl(f, { q: '' })}>clear</Link></>}
              {f.verdict === 'untriaged' && data.total > 0 && (
                <> · <button className="primary" onClick={() => post('/api/triage').then(kick, (e) =>
                  toast(e.message, { type: 'error' }))}>Triage now</button></>
              )}
            </p>
            <VideoList key={JSON.stringify(f)} rows={rows} filters={f} plTitle={plTitle}
              stale={q.isPlaceholderData} layout={layout} />
            {rows.length === 0 && (
              <div className="empty">
                Nothing here. {!Object.keys(counts).length && 'Add channels or import Watch Later to get started.'}
              </div>
            )}
            <LoadMore q={q} />
          </>
        ); }}
      </Async>
    </div>
  );
}
