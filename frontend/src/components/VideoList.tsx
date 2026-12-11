// The video cards shared by the Feed and the channel page: local (optimistic) edits on top of the fetched rows,
// and keyboard navigation.
import { useEffect, useRef, useState } from 'react';
import { Link, useNavigate } from 'react-router';

import { post } from '../api/client';
import { keys, leftOf, queryClient, type VideoFilters } from '../api/queries';
import type { Status, VideoRow } from '../api/types';
import { ago, dur, ytThumb } from '../lib/format';
import { toast } from '../lib/toast';
import { Icon, PlayIcon } from './Icon';
import { ListenBadge, listenTitle } from './Listen';
import { CommentButton } from './CommentBox';
import { VideoRatingSelect } from './RatingSelect';
import { WatchedButton } from './WatchedButton';
import { Avatar, Score, VerdictBadge } from './ui';
import '../styles/videolist.css';
import type { Layout } from '../lib/prefs';

type Local = Partial<Pick<VideoRow, 'status' | 'watched_at' | 'watched_pct' | 'user_rating' | 'listen' | 'listen_by'>> & { leaving?: boolean; gone?: boolean };
type Row = VideoRow & Local;

/** Whether a video with this status / watched flag belongs in the list for the "show" filter. */
const fits = (show: string, status: Status, watched: boolean) =>
  show === 'all' || (show === 'watched' ? watched : show === 'hidden' ? status === 'hidden' : status === 'new' && !watched);

const SHORTCUTS: [string, string][] = [
  ['j / k', 'next / previous video'], ['Enter', 'details'], ['o', 'watch on YouTube (marks watched)'],
  ['w', 'toggle watched'], ['x', 'hide / unhide'],
];

/** The "Keyboard shortcuts" button; the list opens under it. */
export function KeyboardHelp() {
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLSpanElement>(null);
  useEffect(() => {  // close on a click outside or Esc
    if (!open) return;
    const click = (e: MouseEvent) => !ref.current?.contains(e.target as Node) && setOpen(false);
    const key = (e: KeyboardEvent) => e.key === 'Escape' && setOpen(false);
    document.addEventListener('mousedown', click);
    document.addEventListener('keydown', key);
    return () => {
      document.removeEventListener('mousedown', click);
      document.removeEventListener('keydown', key);
    };
  }, [open]);
  return (
    <span className="kbd-help" ref={ref} data-tour="feed.shortcuts">
      <button className={`ghost icon small ${open ? 'cur' : ''}`} onClick={() => setOpen(!open)} aria-expanded={open}>
        <Icon name="keyboard" /> Keyboard shortcuts
      </button>
      {open && (
        <span className="kbd-pop" role="note">
          {SHORTCUTS.map(([k, label]) => (
            <span key={k}><kbd>{k}</kbd> {label}</span>
          ))}
        </span>
      )}
    </span>
  );
}

export function VideoList({ rows, filters, plTitle, stale, layout = 'list' }: {
  rows: VideoRow[];
  filters: VideoFilters;
  plTitle: Record<string, string>;
  stale: boolean;
  layout?: Layout;
}) {
  const [local, setLocal] = useState<Record<string, Local>>({});
  const [sel, setSel] = useState(-1);
  const timers = useRef<Record<string, number>>({});
  const view: Row[] = rows.map((r) => ({ ...r, ...local[r.id] })).filter((r) => !r.gone);

  const patch = (id: string, p: Local) => setLocal((l) => ({ ...l, [id]: { ...l[id], ...p } }));

  const save = async (id: string, body: Record<string, unknown>, revert: Local) => {
    try {
      await post(`/api/video/${encodeURIComponent(id)}`, body);
      void queryClient.invalidateQueries({ queryKey: keys.state });  // badge counts
      return true;
    } catch (e) {
      leftOf(filters).delete(id);
      patch(id, { ...revert, leaving: false, gone: false });
      toast((e as Error).message, { type: 'error', title: 'Not saved' });
      return false;
    }
  };

  /** Show the new state; if it no longer belongs in this list, collapse the card out (Undo brings it back). */
  const place = (v: Row, p: Local) => {
    clearTimeout(timers.current[v.id]);
    const status = p.status ?? v.status;
    const watched = !!('watched_at' in p ? p.watched_at : v.watched_at);
    const listen = 'listen' in p ? p.listen : v.listen;
    if (fits(filters.show, status, watched) && (!filters.listen || listen === 1)) {
      leftOf(filters).delete(v.id);
      patch(v.id, { ...p, leaving: false, gone: false });
    } else {
      leftOf(filters).add(v.id);  // the next page starts one row earlier
      patch(v.id, { ...p, leaving: true });
      timers.current[v.id] = window.setTimeout(() => patch(v.id, { gone: true }), 420);
    }
  };

  /** saved: false when the server already did it (opening /out/ marks the video watched). */
  const setWatched = async (v: Row, on: boolean, { undo = true, saved = false } = {}) => {
    const prev = { watched_at: v.watched_at ?? null, watched_pct: v.watched_pct ?? null };
    const next = on ? new Date().toISOString() : null;
    place(v, { watched_at: next, watched_pct: null });
    if (!saved && !(await save(v.id, { watched: on }, prev))) return;
    if (undo) toast(on ? 'Marked watched' : 'Marked not watched', {
      type: 'success', ms: 6000,
      action: { label: 'Undo', fn: () => void restore({ ...v, watched_at: next, watched_pct: null }, prev) },
    });
  };

  /** How much of it you watched (null = unknown); marks it watched too. */
  const setPct = async (v: Row, pct: number | null) => {
    const prev = { watched_at: v.watched_at ?? null, watched_pct: v.watched_pct ?? null };
    const next = { watched_at: v.watched_at ?? new Date().toISOString(), watched_pct: pct };
    place(v, next);
    if (!(await save(v.id, { watched_pct: pct ?? '' }, prev))) return;
    toast(pct === null ? 'Watched, amount unknown' : `Watched ${pct}%`, {
      type: 'success', ms: 6000, action: { label: 'Undo', fn: () => void restore({ ...v, ...next }, prev) },
    });
  };

  /** Undo: put the watched state back as it was. */
  const restore = async (v: Row, prev: Pick<Row, 'watched_at' | 'watched_pct'>) => {
    if (!prev.watched_at) return setWatched(v, false, { undo: false });
    place(v, prev);
    await save(v.id, { watched_pct: prev.watched_pct ?? '' }, { watched_at: v.watched_at, watched_pct: v.watched_pct });
  };

  const toggleHidden = async (v: Row, undo = true) => {
    const prev = v.status;
    const s: Status = prev === 'hidden' ? 'new' : 'hidden';
    place(v, { status: s });
    if (!(await save(v.id, { status: s }, { status: prev }))) return;
    if (undo) toast(s === 'hidden' ? 'Hidden' : 'Back in the Feed', {
      type: 'success', ms: 6000,
      action: { label: 'Undo', fn: () => void toggleHidden({ ...v, status: s }, false) },
    });
  };

  /** Your own listenable toggle: flips what the card shows now (AI guess, channel default or your earlier choice). */
  const toggleListen = async (v: Row) => {
    const prev = { listen: v.listen, listen_by: v.listen_by };
    const on = v.listen !== 1;
    place(v, { listen: on ? 1 : 0, listen_by: 'you' });  // leaves a Listenable-only list when switched off
    if (await save(v.id, { listenable: on }, prev)) {
      toast(on ? 'Marked listenable' : 'Marked as needing the screen', { type: 'success', ms: 3000 });
    }
  };

  const watch = (v: Row) => {
    window.open(`/out/${v.id}`, '_blank', 'noopener');
    if (!v.watched_at) void setWatched(v, true, { saved: true });
  };

  // keyboard: j/k move · Enter details · o watch · w watched · x hide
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
        o: () => cur && watch(cur),
        w: () => cur && void setWatched(cur, !cur.watched_at),
        x: () => cur && void toggleHidden(cur),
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
    <div className={`vlist ${layout} ${stale ? 'fetching' : ''}`}>
      {view.map((v, i) => (
        <VideoCard key={v.id} v={v} selected={i === sel} filters={filters} plTitle={plTitle}
          onSelect={() => setSel(i)} onWatch={() => watch(v)} onWatched={() => void setWatched(v, !v.watched_at)}
          onPct={(p) => void setPct(v, p)}
          onHide={() => void toggleHidden(v)} onRated={(r) => patch(v.id, { user_rating: r })}
          onListen={() => void toggleListen(v)} />
      ))}
    </div>
  );
}

function VideoCard({ v, selected, filters, plTitle, onSelect, onWatch, onWatched, onPct, onHide, onRated, onListen }: {
  v: Row;
  selected: boolean;
  filters: VideoFilters;
  plTitle: Record<string, string>;
  onSelect: () => void;
  onWatch: () => void;
  onWatched: () => void;
  onPct: (pct: number | null) => void;
  onHide: () => void;
  onRated: (r: number | null) => void;
  onListen: () => void;
}) {
  const hidden = v.status === 'hidden';
  const cls = ['vid', hidden && 'dim', v.leaving && 'leaving', selected && 'sel'].filter(Boolean).join(' ');
  return (
    <div className={cls} id={`v-${v.id}`} onClick={onSelect}>
      <Link className="thumb" to={`/video/${v.id}`} tabIndex={-1}>
        <img loading="lazy" src={ytThumb(v.id)} alt="" />
        {v.watched_at && <span className="w">WATCHED</span>}
        {v.duration_s ? <span className="len">{dur(v.duration_s)}</span> : null}
        {v.watched_at && <span className="bar-s" style={{ width: `${v.watched_pct ?? 100}%` }}
          title={v.watched_pct ? `Watched ${v.watched_pct}%` : 'Watched'} />}
      </Link>
      <div className="body">
        <h3>
          <Link to={`/video/${v.id}`} title={v.title ?? ''}>{v.title || v.id}</Link>
        </h3>
        <div className="meta">
          <VerdictBadge v={v.verdict} /> <Score s={v.score} title="triage score" />
          <ListenBadge listen={v.listen} by={v.listen_by} />
          {v.published_at && <><span className="sep" /><span title={v.published_at.slice(0, 10)}>{ago(v.published_at)}</span></>}
          {v.sources.map((src) => {
            const label = src === 'sub' ? 'Subscription' : src === 'history' ? 'Watch History' : plTitle[src] ?? src;
            return (
              <span key={src}>
                <span className="sep" />
                <Link className="src" title={`Only show videos from ${label}`}
                  to={`/feed?verdict=${filters.verdict}&show=${filters.show}&source=${encodeURIComponent(src)}`}>
                  <Icon name={src === 'sub' ? 'sub' : src === 'WL' ? 'wl' : src === 'history' ? 'history' : 'pl'} className="" />{label}
                </Link>
              </span>
            );
          })}
          {v.has_summary && <><span className="sep" />summary ready</>}
          {hidden && <><span className="sep" />hidden</>}
        </div>
        <div className="chan">
          {v.channel_id ? (
            <Link className="chan-link" to={`/channel/${encodeURIComponent(v.channel_id)}`} title="Channel page">
              <Avatar src={v.channel_thumb} name={v.channel_title} />
              <span>{v.channel_title}</span>
            </Link>
          ) : (
            <><Avatar src={v.channel_thumb} name={v.channel_title} /><span>{v.channel_title}</span></>
          )}
          <span className="tags">{v.topics.map((t) => <span key={t} className="badge">{t}</span>)}</span>
        </div>
        {v.reason && <div className="why" data-tour="video.why">{v.reason}</div>}
        <div className="actions" data-tour="video.actions">
          <a className="btn watch-btn" href={`/out/${v.id}`} target="_blank" rel="noopener"
            title="Opens YouTube and marks it watched" onClick={(e) => { e.preventDefault(); onWatch(); }}>
            <PlayIcon />Watch
          </a>
          <Link className="btn" to={`/video/${v.id}`}>{v.has_summary ? 'Read summary' : 'Details'}</Link>
          <VideoRatingSelect videoId={v.id} rating={v.user_rating} onSaved={onRated} />
          <CommentButton videoId={v.id} title={v.title} />
          <button className={`ghost listen-btn ${v.listen === 1 ? 'cur' : ''}`} onClick={onListen} aria-pressed={v.listen === 1}
            title={`${listenTitle(v.listen, v.listen_by)}. Click to mark it ${v.listen === 1 ? 'as needing the screen' : 'listenable'}`}>
            🎧
          </button>
          <WatchedButton watched={!!v.watched_at} pct={v.watched_pct ?? null} onToggle={onWatched} onPct={onPct} />
          <button className={`ghost ${hidden ? 'cur' : ''}`} onClick={onHide}
            title={hidden ? 'Put it back in the Feed' : 'Not interested: it leaves the Feed'}>
            {hidden ? 'Unhide' : 'Hide'}
          </button>
        </div>
      </div>
    </div>
  );
}
