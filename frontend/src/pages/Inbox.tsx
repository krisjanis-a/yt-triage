import { useCallback, useMemo } from 'react';
import { Link, useNavigate, useSearchParams } from 'react-router';

import { post } from '../api/client';
import { queryClient, useSources, useVideos, type VideoFilters } from '../api/queries';
import { LayoutToggle } from '../components/LayoutToggle';
import { KeyboardHelp, VideoList } from '../components/VideoList';
import { Async, useTitle } from '../components/ui';
import { num } from '../lib/format';
import { kick, useLiveState, useManualRefreshPrompt } from '../lib/jobs';
import { LAYOUTS, usePref, useThumbs } from '../lib/prefs';
import { toast } from '../lib/toast';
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
    page: Math.max(1, Number(p.get('page') || 1)),
  }), [p]);
}

/** URL for the Feed with some filters changed; defaults are left out of the URL. */
function feedUrl(f: VideoFilters, change: Partial<VideoFilters>) {
  const n = { ...f, page: 1, ...change };
  const p = new URLSearchParams();
  if (n.verdict !== 'watch') p.set('verdict', n.verdict);
  if (n.source) p.set('source', n.source);
  if (n.show !== 'unwatched') p.set('show', n.show);
  if (n.q) p.set('q', n.q);
  if (n.order !== 'score') p.set('order', n.order);
  if (n.max_min) p.set('max_min', String(n.max_min));
  if (n.page > 1) p.set('page', String(n.page));
  const s = p.toString();
  return s ? `/?${s}` : '/';
}

export function InboxPage() {
  const f = useFilters();
  const navigate = useNavigate();
  const q = useVideos(f);
  const { data: sources = [] } = useSources();
  const [thumbs, setThumbs] = useThumbs();
  const [layout, setLayout] = usePref('feed.layout', 'list', LAYOUTS);
  const counts = useLiveState().data?.counts.verdicts ?? {};
  useTitle('Feed');

  // jobs finished: offer the new list instead of reshuffling cards under the cursor
  const refresh = useCallback(() => void queryClient.refetchQueries({ queryKey: ['videos'], type: 'active' }), []);
  useManualRefreshPrompt(refresh);

  const set = (change: Partial<VideoFilters>) => navigate(feedUrl(f, change));
  const everything = f.verdict === 'all' && f.show === 'all' && !(f.source || f.q || f.max_min);
  const plTitle = useMemo(() => Object.fromEntries(sources.map((s) => [s.id, s.title])), [sources]);

  return (
    <div className="p-inbox">
      <nav className="chips" aria-label="Verdict">
        {VERDICT_CHIPS.map(([v, label, color]) => (
          <Link key={v} to={feedUrl(f, { verdict: v })} className={f.verdict === v ? 'on' : ''}>
            {color && <span className="d" style={{ background: color }} />}
            {label}
            {v !== 'all' && !!counts[v] && <span className="c">{counts[v]}</span>}
          </Link>
        ))}
        <Link to={everything ? '/' : '/?verdict=all&show=all'} className={`showall ${everything ? 'on' : ''}`}
          title={everything ? 'Back to the default view (Watch, not watched yet)' : 'Every video: any verdict, watched or not, any source and length'}>
          {everything ? 'Default view' : 'Show all'}
        </Link>
      </nav>
      <div className="filters">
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
        </form>
        <span className="spacer" />
        <KeyboardHelp />
        <label className="tog small muted">
          <input type="checkbox" checked={thumbs} onChange={(e) => setThumbs(e.target.checked)} /> Thumbnails
        </label>
        <LayoutToggle value={layout} onChange={setLayout} />
      </div>
      <Async q={q}>
        {(data) => (
          <>
            <p className="muted small tally">
              {num(data.total)} videos · {data.hours.toFixed(1)} h of watching
              {f.q && <> · matching “{f.q}” <Link to={feedUrl(f, { q: '' })}>clear</Link></>}
              {f.verdict === 'untriaged' && data.total > 0 && (
                <> · <button className="primary" onClick={() => post('/api/triage').then(kick, (e) =>
                  toast(e.message, { type: 'error' }))}>Triage now</button></>
              )}
            </p>
            <VideoList key={JSON.stringify(f)} rows={data.rows} filters={f} plTitle={plTitle} thumbs={thumbs}
              stale={q.isPlaceholderData} layout={layout} />
            {data.rows.length === 0 && (
              <div className="empty">
                Nothing here. {!Object.keys(counts).length && 'Add channels or import Watch Later to get started.'}
              </div>
            )}
            {data.pages > 1 && (
              <div className="pager">
                {f.page > 1 && <Link className="btn" to={feedUrl(f, { page: f.page - 1 })}>← Previous</Link>}
                <span className="muted small">Page {f.page} of {data.pages}</span>
                {f.page < data.pages && <Link className="btn" to={feedUrl(f, { page: f.page + 1 })}>Next →</Link>}
              </div>
            )}
          </>
        )}
      </Async>
    </div>
  );
}
