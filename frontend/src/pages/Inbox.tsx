import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Link, useNavigate, useSearchParams } from 'react-router';

import { post } from '../api/client';
import { keys, queryClient, useSources, useVideos, type VideoFilters } from '../api/queries';
import type { Status, VideoRow } from '../api/types';
import { BookmarkIcon, Icon, PlayIcon } from '../components/Icon';
import { Async, Avatar, Score, useTitle, VerdictBadge } from '../components/ui';
import { ago, dur, num, ytThumb } from '../lib/format';
import { kick, useLiveState, useManualRefreshPrompt } from '../lib/jobs';
import { useThumbs } from '../lib/prefs';
import { toast } from '../lib/toast';
import '../styles/inbox.css';

const VERDICT_CHIPS = [
  ['watch', 'Watch', 'var(--watch)'],
  ['summary', 'Summary', 'var(--summary)'],
  ['skip', 'Skip', 'var(--skip)'],
  ['untriaged', 'Not triaged', ''],
  ['all', 'All verdicts', ''],
] as const;
const STATUSES = [['open', 'Open (new + saved)'], ['new', 'New'], ['saved', 'Saved'], ['done', 'Done'], ['hidden', 'Hidden'],
  ['all', 'Any status']] as const;
const ORDERS = ['score', 'newest', 'oldest', 'shortest', 'position'];
const STATUS_LABEL: Record<string, string> = { saved: 'Saved', new: 'Moved back to open', done: 'Marked done', hidden: 'Hidden' };

function useFilters(): VideoFilters {
  const [p] = useSearchParams();
  return useMemo(() => ({
    verdict: p.get('verdict') || 'watch',
    source: p.get('source') || '',
    status: p.get('status') || 'open',
    q: p.get('q') || '',
    order: p.get('order') || 'score',
    max_min: Number(p.get('max_min') || 0),
    watched: p.get('watched') || '',
    page: Math.max(1, Number(p.get('page') || 1)),
  }), [p]);
}

/** URL for the inbox with some filters changed; defaults are left out of the URL. */
function inboxUrl(f: VideoFilters, change: Partial<VideoFilters>) {
  const n = { ...f, page: 1, ...change };
  const p = new URLSearchParams();
  if (n.verdict !== 'watch') p.set('verdict', n.verdict);
  if (n.source) p.set('source', n.source);
  if (n.status !== 'open') p.set('status', n.status);
  if (n.q) p.set('q', n.q);
  if (n.order !== 'score') p.set('order', n.order);
  if (n.max_min) p.set('max_min', String(n.max_min));
  if (n.watched) p.set('watched', n.watched);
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
  const counts = useLiveState().data?.counts.verdicts ?? {};
  useTitle(f.status === 'saved' ? 'Saved' : 'Videos');

  // jobs finished: offer the new list instead of reshuffling cards under the cursor
  const refresh = useCallback(() => void queryClient.refetchQueries({ queryKey: ['videos'], type: 'active' }), []);
  useManualRefreshPrompt(refresh);

  const set = (change: Partial<VideoFilters>) => navigate(inboxUrl(f, change));
  const everything = f.verdict === 'all' && f.status === 'all' && !(f.source || f.q || f.watched || f.max_min);
  const plTitle = useMemo(() => Object.fromEntries(sources.map((s) => [s.id, s.title])), [sources]);

  return (
    <div className="p-inbox">
      <nav className="chips" aria-label="Verdict">
        {VERDICT_CHIPS.map(([v, label, color]) => (
          <Link key={v} to={inboxUrl(f, { verdict: v })} className={f.verdict === v ? 'on' : ''}>
            {color && <span className="d" style={{ background: color }} />}
            {label}
            {v !== 'all' && !!counts[v] && <span className="c">{counts[v]}</span>}
          </Link>
        ))}
        <Link to={everything ? '/' : '/?verdict=all&status=all'} className={`showall ${everything ? 'on' : ''}`}
          title={everything ? 'Back to the default view (Watch, open)' : 'Every video: any verdict, status, source and length'}>
          {everything ? 'Default view' : 'Show all'}
        </Link>
      </nav>
      <div className="filters">
        <form onSubmit={(e) => e.preventDefault()}>
          <select value={f.source} onChange={(e) => set({ source: e.target.value })}>
            <option value="">All sources</option>
            <option value="sub">Subscriptions</option>
            {sources.map((s) => (
              <option key={s.id} value={s.id}>{s.title} ({s.item_count ?? 0})</option>
            ))}
          </select>
          <select value={f.status} title="status" onChange={(e) => set({ status: e.target.value })}>
            {STATUSES.map(([s, l]) => <option key={s} value={s}>{l}</option>)}
          </select>
          <select value={f.watched} onChange={(e) => set({ watched: e.target.value })}
            title="your Watched flag (combine with status 'all' to see every watched video)">
            <option value="">Watched or not</option>
            <option value="yes">Watched</option>
            <option value="no">Not watched</option>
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
        <label className="tog small muted">
          <input type="checkbox" checked={thumbs} onChange={(e) => setThumbs(e.target.checked)} /> Thumbnails
        </label>
      </div>
      <Async q={q}>
        {(data) => (
          <>
            <p className="muted small tally">
              {num(data.total)} videos · {data.hours.toFixed(1)} h of watching
              {f.q && <> · matching “{f.q}” <Link to={inboxUrl(f, { q: '' })}>clear</Link></>}
              {f.verdict === 'untriaged' && data.total > 0 && (
                <> · <button className="primary" onClick={() => post('/api/triage').then(kick, (e) =>
                  toast(e.message, { type: 'error' }))}>Triage now</button></>
              )}
            </p>
            <VideoList key={JSON.stringify(f)} rows={data.rows} filters={f} plTitle={plTitle} thumbs={thumbs}
              stale={q.isPlaceholderData} />
            {data.rows.length === 0 && (
              <div className="empty">
                Nothing here. {!Object.keys(counts).length && 'Add channels or import Watch Later to get started.'}
              </div>
            )}
            {data.pages > 1 && (
              <div className="pager">
                {f.page > 1 && <Link className="btn" to={inboxUrl(f, { page: f.page - 1 })}>← Previous</Link>}
                <span className="muted small">Page {f.page} of {data.pages}</span>
                {f.page < data.pages && <Link className="btn" to={inboxUrl(f, { page: f.page + 1 })}>Next →</Link>}
              </div>
            )}
          </>
        )}
      </Async>
    </div>
  );
}

type Local = Partial<Pick<VideoRow, 'status' | 'user_verdict' | 'watched_at'>> & { leaving?: boolean; gone?: boolean };

/** The cards, with local (optimistic) edits on top of the fetched rows and keyboard navigation. */
function VideoList({ rows, filters, plTitle, thumbs, stale }: {
  rows: VideoRow[];
  filters: VideoFilters;
  plTitle: Record<string, string>;
  thumbs: boolean;
  stale: boolean;
}) {
  const [local, setLocal] = useState<Record<string, Local>>({});
  const [sel, setSel] = useState(-1);
  const timers = useRef<Record<string, number>>({});
  const view = rows.map((r) => ({ ...r, ...local[r.id] })).filter((r) => !r.gone);

  const patch = (id: string, p: Local) => setLocal((l) => ({ ...l, [id]: { ...l[id], ...p } }));
  const fits = (s: Status) =>
    filters.status === 'all' || filters.status === s || (filters.status === 'open' && (s === 'new' || s === 'saved'));

  const save = async (id: string, body: Record<string, unknown>, revert: Local) => {
    try {
      await post(`/api/video/${encodeURIComponent(id)}`, body);
      void queryClient.invalidateQueries({ queryKey: keys.state });  // sidebar counts
      return true;
    } catch (e) {
      patch(id, { ...revert, leaving: false, gone: false });
      toast((e as Error).message, { type: 'error', title: 'Not saved' });
      return false;
    }
  };

  const setStatus = async (v: VideoRow & Local, s: Status, undo = true) => {
    const prev = v.status;
    if (prev === s) s = 'new';  // clicking Done/Hide again on a dimmed card restores it
    clearTimeout(timers.current[v.id]);
    if (fits(s)) patch(v.id, { status: s, leaving: false, gone: false });
    else {  // leaves this view: collapse it out, then drop it (Undo brings it back)
      patch(v.id, { status: s, leaving: true });
      timers.current[v.id] = window.setTimeout(() => patch(v.id, { gone: true }), 420);
    }
    if (!(await save(v.id, { status: s }, { status: prev }))) return;
    if (undo) toast(STATUS_LABEL[s] || s, {
      type: 'success', ms: 6000,
      action: { label: 'Undo', fn: () => void setStatus({ ...v, status: s }, prev, false) },
    });
  };

  const feedback = (v: VideoRow & Local, uv: 'up' | 'down') => {
    const next = v.user_verdict === uv ? null : uv;
    patch(v.id, { user_verdict: next });
    void save(v.id, { user_verdict: next }, { user_verdict: v.user_verdict });
  };

  const toggleWatched = (v: VideoRow & Local) => {
    const on = !v.watched_at;
    patch(v.id, { watched_at: on ? new Date().toISOString() : null });
    void save(v.id, { watched: on }, { watched_at: v.watched_at });
  };

  const toggleSave = (v: VideoRow & Local) => {
    const s: Status = v.status === 'saved' ? 'new' : 'saved';
    void setStatus(v, s, !fits(s));
  };

  // keyboard: j/k move · Enter details · o open on YouTube · s save · d done · x hide · w watched
  const navigate = useNavigate();
  const viewRef = useRef(view);
  viewRef.current = view;
  const selRef = useRef(sel);
  selRef.current = sel;
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const t = e.target as HTMLElement;
      if (e.metaKey || e.ctrlKey || e.altKey || t.closest('input, textarea, select, [contenteditable]')) return;
      if (document.querySelector('dialog[open]')) return;
      const list = viewRef.current;
      const i = selRef.current;
      const cur = list[i];
      const move = (n: number) => {
        const next = Math.max(0, Math.min(list.length - 1, n));
        setSel(next);
        document.getElementById(`v-${list[next]?.id}`)?.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
      };
      const actions: Record<string, () => void> = {
        j: () => move(i + 1),
        k: () => move(i < 0 ? 0 : i - 1),
        Enter: () => cur && navigate(`/video/${cur.id}`),
        o: () => {
          if (!cur) return;
          window.open(`/out/${cur.id}`, '_blank', 'noopener');
          if (cur.status === 'new' || cur.status === 'saved') void setStatus(cur, 'done');
        },
        s: () => cur && toggleSave(cur),
        d: () => cur && void setStatus(cur, 'done'),
        x: () => cur && void setStatus(cur, 'hidden'),
        w: () => cur && toggleWatched(cur),
      };
      const fn = actions[e.key];
      if (fn) {
        e.preventDefault();
        fn();
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  });

  return (
    <div className={stale ? 'fetching' : undefined}>
      {view.length > 0 && (
        <p className="muted small keys">
          Keys: <kbd>j</kbd>/<kbd>k</kbd> move · <kbd>Enter</kbd> details · <kbd>o</kbd> watch · <kbd>s</kbd> save ·
          {' '}<kbd>d</kbd> done · <kbd>x</kbd> hide · <kbd>w</kbd> watched
        </p>
      )}
      {view.map((v, i) => (
        <VideoCard key={v.id} v={v} selected={i === sel} thumbs={thumbs} filters={filters} plTitle={plTitle}
          onSelect={() => setSel(i)} onStatus={(s) => void setStatus(v, s)} onSave={() => toggleSave(v)}
          onFeedback={(uv) => feedback(v, uv)} onWatched={() => toggleWatched(v)} />
      ))}
    </div>
  );
}

function VideoCard({ v, selected, thumbs, filters, plTitle, onSelect, onStatus, onSave, onFeedback, onWatched }: {
  v: VideoRow & Local;
  selected: boolean;
  thumbs: boolean;
  filters: VideoFilters;
  plTitle: Record<string, string>;
  onSelect: () => void;
  onStatus: (s: Status) => void;
  onSave: () => void;
  onFeedback: (uv: 'up' | 'down') => void;
  onWatched: () => void;
}) {
  const dimmed = v.status === 'done' || v.status === 'hidden';
  const cls = ['vid', dimmed && 'done', v.leaving && 'leaving', selected && 'sel'].filter(Boolean).join(' ');
  return (
    <div className={cls} id={`v-${v.id}`} onClick={onSelect}>
      <Link className="thumb" to={`/video/${v.id}`} tabIndex={-1}>
        {thumbs && <img loading="lazy" src={ytThumb(v.id)} alt="" />}
        {v.watched_at && <span className="w">WATCHED</span>}
        {v.duration_s ? <span className="len">{dur(v.duration_s)}</span> : null}
        {v.watched_at && <span className="bar-s" title="Watched" />}
      </Link>
      <div className="body">
        <h3>
          <Link to={`/video/${v.id}`} title={v.title ?? ''}>{v.title || v.id}</Link>
        </h3>
        <div className="meta">
          <VerdictBadge v={v.verdict} /> <Score s={v.score} title="triage score" />
          {v.duration_s ? <span className="len-meta"><span className="sep" />{dur(v.duration_s)}</span> : null}
          {v.published_at && <><span className="sep" /><span title={v.published_at.slice(0, 10)}>{ago(v.published_at)}</span></>}
          {v.sources.map((src) => {
            const label = src === 'sub' ? 'Subscription' : plTitle[src] ?? src;
            return (
              <span key={src}>
                <span className="sep" />
                <Link className="src" title={`Only show videos from ${label}`}
                  to={`/?verdict=${filters.verdict}&status=${filters.status}&source=${encodeURIComponent(src)}`}>
                  <Icon name={src === 'sub' ? 'sub' : src === 'WL' ? 'wl' : 'pl'} className="" />{label}
                </Link>
              </span>
            );
          })}
          {v.has_summary && <><span className="sep" />summary ready</>}
          {v.status === 'saved' && <span className="saved-mark"><span className="sep" /><BookmarkIcon /> Saved</span>}
          {dimmed && <><span className="sep" />{v.status}</>}
        </div>
        <div className="chan">
          <Avatar src={v.channel_thumb} name={v.channel_title} />
          <span>{v.channel_title}</span>
          <span className="tags">{v.topics.map((t) => <span key={t} className="badge">{t}</span>)}</span>
        </div>
        {v.reason && <div className="why">{v.reason}</div>}
        <div className="actions">
          <a className="btn watch-btn" href={`/out/${v.id}`} target="_blank" rel="noopener"
            title="Opens YouTube and marks it done" onClick={() => !dimmed && onStatus('done')}>
            <PlayIcon />Watch
          </a>
          <Link className="btn" to={`/video/${v.id}`}>{v.has_summary ? 'Read summary' : 'Details'}</Link>
          <span className="likes">
            <button className={`ghost ${v.user_verdict === 'up' ? 'cur' : ''}`} onClick={() => onFeedback('up')}
              title="Good call (teaches triage)">👍</button>
            <button className={`ghost ${v.user_verdict === 'down' ? 'cur' : ''}`} onClick={() => onFeedback('down')}
              title="Wrong call (teaches triage)">👎</button>
          </span>
          <button className={`ghost ${v.watched_at ? 'cur' : ''}`} onClick={onWatched}
            title="I watched this (just a flag, changes nothing else)">{v.watched_at ? '✓ Watched' : 'Watched'}</button>
          <button className={`ghost save-btn ${v.status === 'saved' ? 'cur' : ''}`} onClick={onSave}
            title="Keep it for later: pinned to the top (Saved list in the sidebar)">
            {v.status === 'saved' ? '✓ Saved' : 'Save'}
          </button>
          <button className="ghost" onClick={() => onStatus('done')}
            title="Finished with it: drops out of the default view">Done</button>
          <button className="ghost" onClick={() => onStatus('hidden')}
            title="Not interested: drops out of the default view">Hide</button>
        </div>
      </div>
    </div>
  );
}
