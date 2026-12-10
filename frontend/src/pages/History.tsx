import { useEffect, useRef, useState, type FormEvent, type ReactNode } from 'react';
import { Link, useLocation, useNavigate, useSearchParams } from 'react-router';

import { post, upload } from '../api/client';
import { keys, queryClient, useHistory } from '../api/queries';
import type { HistoryData, HistoryDay, HistoryExport, HistoryRow, HistoryRows, WatchTotals } from '../api/types';
import { AssumeSelect } from '../components/AssumeSelect';
import { CommentButton } from '../components/CommentBox';
import { LayoutToggle } from '../components/LayoutToggle';
import { VideoRatingSelect } from '../components/RatingSelect';
import { WatchedButton } from '../components/WatchedButton';
import { Async, LoadMore, Score, useTitle, VerdictBadge } from '../components/ui';
import { confirm } from '../lib/dialog';
import { dur, localdate, localtime, num, ytThumb } from '../lib/format';
import { kick } from '../lib/jobs';
import { LAYOUTS, usePref } from '../lib/prefs';
import { toast } from '../lib/toast';
import '../styles/history.css';

const LN: Record<string, string> = { u1: '< 1 min', '1-4': '1–4 min', '4-20': '4–20 min', '20-60': '20–60 min', '60+': '1 h +' };
/** Estimated watch time as "3 h 20 min" / "45 min". */
export const hm = (s: number) => {
  const m = Math.round(s / 60);
  return m >= 60 ? `${Math.floor(m / 60)} h${m % 60 ? ` ${m % 60} min` : ''}` : `${m} min`;
};
/** One row's estimated seconds: length (capped) x your % (else YouTube's, else the assumed one), once per listed watch. */
const rowSecs = (r: HistoryRow, w: WatchTotals) =>
  Math.min(r.duration_s ?? 0, w.max_s) * ((r.watched_pct ?? r.yt_pct ?? w.assumed_pct) / 100);

const MN = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];

type UrlState = { q: string; channel: string; start: string; end: string; length: string[]; mode: string; order: string };

/** The page's own URL builder (same rules as before: defaults left out). */
function makeUrl(d: HistoryData) {
  const state: UrlState = {
    ...d.filters, mode: d.mode === 'meaning' ? 'meaning' : '',
    order: d.order !== (d.filters.q ? 'relevance' : 'newest') ? d.order : '',
  };
  return (change: Partial<UrlState>) => {
    const s = { ...state, ...change };
    const p = new URLSearchParams();
    for (const [k, v] of Object.entries(s)) {
      if (Array.isArray(v)) v.forEach((x) => p.append(k, x));
      else if (v) p.set(k, String(v));
    }
    const qs = p.toString();
    return `/history${qs ? `?${qs}` : ''}`;
  };
}

export function HistoryPage() {
  useTitle('History');
  useOAuthResult();
  const { search } = useLocation();
  const q = useHistory(search.replace(/^\?/, ''));
  return (
    <div className="p-history">
      <Async q={q}>
        {({ pages }) => <HistoryView d={merged(pages)} stale={q.isPlaceholderData} more={<LoadMore q={q} />} />}
      </Async>
    </div>
  );
}

/** All loaded pages as one: the first page's panels, with the days joined (a day split across two pages becomes
 *  one group again) and no video listed twice. */
function merged(pages: (HistoryData | HistoryRows)[]): HistoryData {
  const seen = new Set<string>();
  const days: HistoryDay[] = [];
  for (const g of pages.flatMap((p) => p.days)) {
    const rows = g.rows.filter((r) => !seen.has(r.video_id) && !!seen.add(r.video_id));
    if (!rows.length) continue;
    const last = days[days.length - 1];
    if (last && last.day === g.day) last.rows = [...last.rows, ...rows];
    else days.push({ day: g.day, rows });
  }
  return { ...(pages[0] as HistoryData), days };
}

function HistoryView({ d, stale, more }: { d: HistoryData; stale: boolean; more: ReactNode }) {
  const url = makeUrl(d);
  const f = d.filters;
  const filtered = !!(f.q || f.channel || f.start || f.end || f.length.length);
  const toggleLength = (k: string) => Object.keys(LN).filter((x) => f.length.includes(x) !== (x === k));
  const d0 = f.start ? new Date(`${f.start}T00:00`) : null;
  const d1 = f.end ? new Date(`${f.end}T00:00`) : null;
  const dmy = (x: Date | null) => (x ? x.toLocaleDateString('en-GB').replace(/\//g, '.') : '…');
  const [layout, setLayout] = usePref('history.layout', 'list', LAYOUTS);

  return (
    <>
      <div className="page-h">
        <h1>History</h1>
        <span className="sub">
          {!!d.stats.entries && <>{num(d.stats.videos)} videos {d.stats.first && `· exact times ${d.stats.first.slice(0, 10)} – ${d.stats.last?.slice(0, 10)}`}</>}
        </span>
      </div>
      <div className="layout">
        <div className={stale ? 'fetching' : undefined}>
          <SearchBar key={`${f.q}|${d.mode}|${f.start}|${f.end}|${d.order}`} d={d} url={url} />
          <div className="lens small">
            <span className="muted">Length</span>
            {Object.entries(LN).map(([k, l]) => (
              <Link key={k} to={url({ length: toggleLength(k) })} className={f.length.includes(k) ? 'on' : ''}>{l}</Link>
            ))}
            <span className="spacer" />
            <LayoutToggle value={layout} onChange={setLayout} />
          </div>
          {d.note && <p className="err small">{d.note}</p>}
          {d.watch.entries > 0 && <WatchTime w={d.watch} filtered={filtered} />}
          {filtered && (
            <div className="chips2 small">
              <span className="muted">{num(d.total)} video{d.total !== 1 && 's'}</span>
              {f.q && <span className="badge">“{f.q}”<Link to={url({ q: '', order: '' })} title="Clear search">✕</Link></span>}
              {f.channel && <span className="badge">{d.channel_title || f.channel}<Link to={url({ channel: '' })} title="Clear channel">✕</Link></span>}
              {f.length.length > 0 && (
                <span className="badge">{f.length.map((k) => LN[k]).join(', ')}<Link to={url({ length: [] })} title="Clear length">✕</Link></span>
              )}
              {(f.start || f.end) && (
                <span className="badge">{dmy(d0)} – {dmy(d1)}<Link to={url({ start: '', end: '' })} title="Clear dates">✕</Link></span>
              )}
              {d.mode === 'meaning' && f.q && (
                <span className="muted">closest {d.meaning_k} by meaning{(f.channel || f.start || f.end || f.length.length) && ' within the filters'}</span>
              )}
              {d.fuzzy && <span className="muted">no whole-word match, showing text containing “{f.q}”</span>}
              <Link className="muted" to="/history">clear all</Link>
            </div>
          )}
          <Timeline d={d} url={url} filtered={filtered} />
          {d.days.map((g, i) => (
            <div key={`${g.day}-${i}`}>
              {g.day && (
                <h2 className="day">{g.day}
                  <span className="muted small day-time" title="Estimated watch time of the videos listed for this day">
                    ≈ {hm(g.rows.reduce((a, r) => a + rowSecs(r, d.watch), 0))}
                  </span>
                </h2>
              )}
              <div className={`hlist ${layout}`}>
                {g.rows.map((r) => <HistoryItem key={r.video_id} r={r} url={url} />)}
              </div>
            </div>
          ))}
          {d.days.length === 0 && (
            <div className="empty">
              {filtered ? 'Nothing in your history matches.' : 'No history yet. Sync it or import a Takeout export (right).'}
            </div>
          )}
          {more}
        </div>
        <Side d={d} url={url} />
      </div>
    </>
  );
}

function SearchBar({ d, url }: { d: HistoryData; url: ReturnType<typeof makeUrl> }) {
  const navigate = useNavigate();
  const [mode, setMode] = useState(d.mode === 'meaning' ? 'meaning' : '');
  const [q, setQ] = useState(d.filters.q);
  const [start, setStart] = useState(d.filters.start);
  const [end, setEnd] = useState(d.filters.end);
  const submit = (e?: FormEvent, order: string = d.order) => {
    e?.preventDefault();
    const text = q.trim();
    navigate(url({ q: text, mode, start, end, order: order === (text ? 'relevance' : 'newest') ? '' : order }));
  };
  return (
    <form className="bar" onSubmit={submit} data-tour="history.search">
      <span className="seg"
        title="Text: the words must appear (title, channel, tags, description). Meaning: finds videos about it, even with other words.">
        <label><input type="radio" checked={mode === ''} onChange={() => setMode('')} /><span>Text</span></label>
        <label><input type="radio" checked={mode === 'meaning'} onChange={() => setMode('meaning')} /><span>Meaning</span></label>
      </span>
      <input type="search" value={q} onChange={(e) => setQ(e.target.value)}
        placeholder={mode === 'meaning' ? 'Describe the video, e.g. guy restoring an old boat' : 'Search: words in any order, partial words ok'} />
      <span className="dates">
        <input type="date" value={start} onChange={(e) => setStart(e.target.value)} title="From" /> –
        <input type="date" value={end} onChange={(e) => setEnd(e.target.value)} title="To" />
      </span>
      <select value={d.order} title="Sort" onChange={(e) => submit(undefined, e.target.value)}>
        {d.filters.q && <option value="relevance">Best match</option>}
        <option value="newest">Newest first</option>
        <option value="oldest">Oldest first</option>
      </select>
      <button>Search</button>
    </form>
  );
}

/** Estimated watch time of what's listed, and how much of it rests on your own percentages. */
function WatchTime({ w, filtered }: { w: WatchTotals; filtered: boolean }) {
  const exact = Math.round((100 * w.known) / w.entries);
  return (
    <p className="muted small watch-time"
      title={`Length × how much you watched. Your own percent (Watched on a video) counts first, then YouTube's progress bar from the history sync; watches with neither count as ${w.assumed_pct}%; one watch counts at most ${Math.round(w.max_s / 360) / 10} h. Re-watches count again.`}>
      ≈ <b>{hm(w.s)}</b> watched{filtered ? ' in this view' : ' in total'} · estimated
      {' '}({w.known ? `${exact < 1 ? '<1' : exact}% with a real percent` : `unknown amounts count as ${w.assumed_pct}%`}
      {w.no_length ? `; ${num(w.no_length)} without a known length not counted` : ''})
      {' '}<AssumeSelect a={w.assume} />
    </p>
  );
}

function Timeline({ d, url, filtered }: { d: HistoryData; url: ReturnType<typeof makeUrl>; filtered: boolean }) {
  const [unit, setUnit] = usePref('history.timeline', 'n', ['n', 'h'] as const);
  if (d.timeline.length <= 1) return null;
  const f = d.filters;
  const hours = unit === 'h';
  const peak = hours ? d.peak_h : d.peak;
  const tip = (n: number, h: number) => `${num(n)} watch${n !== 1 ? 'es' : ''} · ≈ ${hm(h * 3600)}`;
  return (
    <>
      <div className={`tl ${f.start || f.end ? 'has-sel' : ''}`} data-tour="history.timeline">
        <div className="bars">
          {d.timeline.map((t) => (
            <Link key={t.m} to={url({ start: t.m, end: t.m })} className={`${t.sel ? 'sel' : ''} ${t.n ? '' : 'zero'}`}
              title={`${MN[t.mo - 1]} ${t.y} · ${tip(t.n, t.h)}`}>
              <span style={{ ['--h' as string]: `${peak ? Math.round((1000 * (hours ? t.h : t.n)) / peak) / 10 : 0}%` }} />
            </Link>
          ))}
        </div>
        <div className="years">
          {d.years.map((y) => (
            <Link key={y.y} to={url({ start: String(y.y), end: String(y.y) })} style={{ flexGrow: y.months }}
              className={f.start.slice(0, 4) === String(y.y) && f.end.slice(0, 4) === String(y.y) ? 'sel' : ''}
              title={`${y.y} · ${tip(y.n, y.h)}`}>
              {y.months >= 3 ? y.y : ''}
            </Link>
          ))}
        </div>
      </div>
      <p className="muted small tl-note">
        {(f.q || f.channel) && filtered && 'Where your matches are over time. '}Click a month or year to narrow the list.
        <span className="spacer" />
        <span className="seg small" title="Bar height: number of watches or estimated watch time">
          <button className={hours ? '' : 'primary'} onClick={() => setUnit('n')}>Watches</button>
          <button className={hours ? 'primary' : ''} onClick={() => setUnit('h')}>Hours</button>
        </span>
      </p>
    </>
  );
}

/** One watched video. Ratings work on any of them: rating one that isn't in yt-triage yet adds it (source History).
 *  Removed/private videos are not listed (the server leaves them out). */
function HistoryItem({ r, url }: { r: HistoryRow; url: ReturnType<typeof makeUrl> }) {
  const [tracked, setTracked] = useState(r.tracked);
  const [rating, setRating] = useState(r.user_rating);
  const [pct, setPct] = useState(r.watched_pct);
  const [server, setServer] = useState(r);
  if (server !== r) {  // refetched row: take the server's values
    setServer(r);
    setTracked(r.tracked);
    setRating(r.user_rating);
    setPct(r.watched_pct);
  }
  const yt = `https://www.youtube.com/watch?v=${r.video_id}`;
  const path = `/api/history/${encodeURIComponent(r.video_id)}`;

  /** the video is in yt-triage now: the Feed, its counts and the history list are out of date */
  const added = () => {
    setTracked(true);
    void queryClient.invalidateQueries({ queryKey: keys.state });
    void queryClient.invalidateQueries({ queryKey: ['videos'] });
    void queryClient.invalidateQueries({ queryKey: ['history'], refetchType: 'none' });  // no re-render under the cursor
    toast('Added to yt-triage (source: Watch History). It will be triaged with the next batch.', { type: 'success' });
  };
  const track = async () => {
    try {
      if ((await post<{ added: boolean }>(`${path}/track`)).added) added();
      else setTracked(true);
    } catch (e) {
      toast((e as Error).message, { type: 'error' });
    }
  };
  const rate = async (value: string) => {
    const res = await post<{ added: boolean }>(`${path}/rate`, { user_rating: value });
    if (res.added) added();
  };
  const progress = async (value: number | null) => {
    const prev = pct;
    setPct(value);
    try {
      const res = await post<{ added: boolean }>(`${path}/progress`, { watched_pct: value ?? '' });
      if (res.added) added();
      void queryClient.invalidateQueries({ queryKey: ['history'], refetchType: 'none' });  // totals are stale now
      void queryClient.invalidateQueries({ queryKey: keys.settings, refetchType: 'none' });
    } catch (e) {
      setPct(prev);
      toast((e as Error).message, { type: 'error', title: 'Not saved' });
    }
  };
  const comment = async (text: string) => {
    if ((await post<{ added: boolean }>(`${path}/notes`, { notes: text })).added) added();
  };

  const videoLink = (children: ReactNode, className?: string) =>
    tracked
      ? <Link className={className} to={`/video/${r.video_id}`}>{children}</Link>
      : <a className={className} href={yt} target="_blank" rel="noopener">{children}</a>;
  return (
    <div className="row">
      {videoLink(<>
        <img loading="lazy" src={ytThumb(r.video_id)} alt="" />
        {r.duration_s ? <span className="len">{dur(r.duration_s)}</span> : null}
        {pct !== null ? <span className="bar-s" style={{ width: `${pct}%` }} title={`Watched ${pct}%`} />
          : r.yt_pct ? <span className="bar-s" style={{ width: `${r.yt_pct}%` }} title={`Watched ${r.yt_pct}% (YouTube's progress bar)`} />
          : null}
      </>, 'thumb')}
      <div className="body">
        <h3>{videoLink(r.title)}</h3>
        <div className="meta">
          {r.channel_id
            ? <Link to={url({ channel: r.channel_id })} title="Only this channel (keeps search and dates)">{r.channel_title || r.channel_id}</Link>
            : r.channel_title}
          <span className="sep" />
          {r.exact ? localdate(r.at)
            : <span title="Synced via yt-dlp: no exact watch time, this is when the sync first saw it">seen {localdate(r.at)}</span>}
          {r.times > 1 && <><span className="sep" />watched {r.times}×</>}
        </div>
        <div className="acts">
          {tracked && (r.verdict
            ? <span className="verdict"><VerdictBadge v={r.verdict} /> <Score s={r.score} title="triage score" /></span>
            : <span className="badge">not triaged yet</span>)}
          {tracked
            ? <Link className="btn" to={`/video/${r.video_id}`}>Details</Link>
            : <a className="btn" href={yt} target="_blank" rel="noopener" title="Open on YouTube">YouTube</a>}
          <VideoRatingSelect videoId={r.video_id} rating={rating} save={rate} onSaved={setRating} />
          <CommentButton videoId={r.video_id} title={r.title} save={comment} />
          <WatchedButton watched pct={pct} ytPct={r.yt_pct} onPct={(p) => void progress(p)} />
          {!tracked && (
            <button className="ghost" onClick={() => void track()}
              title="Add to yt-triage (untriaged, marked watched, source Watch History) to triage, summarize or search it. Rating it does this too.">
              Add to yt-triage
            </button>
          )}
        </div>
      </div>
    </div>
  );
}

/** /history?google_connected=1 | ?google_error=… after connecting the Google export: toast once, clean the URL. */
function useOAuthResult() {
  const [params, setParams] = useSearchParams();
  useEffect(() => {
    if (params.get('google_connected')) {
      toast('The first export (your whole history) is starting. It can take a while; it imports by itself.',
        { type: 'success', title: 'Google history export connected' });
      kick();
    }
    const err = params.get('google_error');
    if (err) toast(err, { type: 'error', title: 'Could not connect' });
    if (params.has('google_connected') || params.has('google_error')) {
      params.delete('google_connected');
      params.delete('google_error');
      setParams(params, { replace: true });
    }
  }, [params, setParams]);
}

/** Daily Google export (Data Portability API): exact watch times without Takeout by hand. */
function ExportBox({ e, job }: { e: HistoryExport; job: (path: string) => Promise<void> }) {
  const disconnect = async () => {
    if (!(await confirm({ title: 'Disconnect Google export?', ok: 'Disconnect', danger: true,
      message: 'The daily export stops and Google access is revoked. Your history stays.' }))) return;
    try {
      await post('/api/history/export/disconnect');
      void queryClient.invalidateQueries({ queryKey: ['history'] });
    } catch (err) {
      toast((err as Error).message, { type: 'error' });
    }
  };
  if (!e.connected) {
    return (
      <div className="export" data-tour="history.export">
        <div className="cov"><b>Daily Google export</b>: exact watch times, imported every day by itself.</div>
        {e.configured
          ? <a className="btn" href="/oauth/start?for=history">Connect Google export</a>
          : <p className="muted small">Needs the Google client in .env first (README → Google export).</p>}
      </div>
    );
  }
  const last = e.last_import;
  return (
    <div className="export" data-tour="history.export">
      <div className="cov"><b>Daily Google export</b> · every {e.every_hours} h</div>
      <p className={`small ${e.error ? 'err' : 'muted'}`}>
        {e.error || (e.pending_since
          ? `Google is preparing an export (started ${localtime(e.pending_since)}).`
          : last.at ? `Last import ${localtime(last.at)}: ${num(last.watches ?? 0)} watches, ${num(last.new ?? 0)} new.`
            : 'No export yet.')}
      </p>
      {!e.error && e.ends_at && (
        <p className={`small ${e.ends_soon ? 'err' : 'muted'}`}
          title="Google ends the access after the 30 or 180 days you picked when connecting; this assumes 180">
          Access ends around {localdate(e.ends_at)}{e.ends_soon && ': reconnect to keep the daily export'}.
        </p>
      )}
      {e.error || e.ends_soon
        ? <a className="btn" href="/oauth/start?for=history">Reconnect</a>
        : <button onClick={() => void job('/api/history/export')}
            title="Starts an export now, or checks the one Google is preparing">
            {e.pending_since ? 'Check export now' : 'Export now'}
          </button>}
      <button className="ghost" onClick={() => void disconnect()}>Disconnect</button>
      <p className="muted small">Shares the Google app “yt-triage” with the subscription sync (Channels): removing the app in your Google account ends both.</p>
    </div>
  );
}

function Side({ d, url }: { d: HistoryData; url: ReturnType<typeof makeUrl> }) {
  const file = useRef<HTMLInputElement>(null);
  const cover = d.cover;
  const left = cover.videos - cover.looked_up;
  const job = async (path: string) => {
    try {
      const r = await post<{ started: boolean }>(path);
      if (!r.started) toast('That job is already running', { type: 'warning' });
      kick();
    } catch (e) {
      toast((e as Error).message, { type: 'error' });
    }
  };
  const imp = async () => {
    const f = file.current?.files?.[0];
    if (!f) return;
    toast('Importing history…');
    try {
      const r = await upload<{ new: number; marked_watched: number; history: number }>('/api/history/import', f);
      toast(`${num(r.new)} new, ${num(r.marked_watched)} tracked videos marked watched`,
        { type: 'success', title: `History: ${num(r.history)} watches read` });
      kick();
    } catch (e) {
      toast((e as Error).message, { type: 'error', title: 'Import failed' });
    } finally {
      if (file.current) file.current.value = '';
    }
  };
  return (
    <aside className="side">
      {d.top.length > 0 && (
        <section>
          <h4>Most watched channels</h4>
          <ol>
            {d.top.map((t) => (
              <li key={t.channel_id}>
                <Link to={url({ channel: t.channel_id })} className={t.channel_id === d.filters.channel ? 'on' : ''}>
                  {t.title || t.channel_id}
                </Link>
                <span>{t.n}</span>
              </li>
            ))}
          </ol>
        </section>
      )}
      <details className="src" data-tour="history.sources">
        <summary>
          Sources & indexing{(cover.looked_up < cover.videos || !cover.embedded) && <span className="muted"> · setup incomplete</span>}
        </summary>
        <div className="cov">
          Details: <b>{num(cover.looked_up)}</b> of {num(cover.videos)} looked up
          {!!cover.unavailable && ` (${num(cover.unavailable)} unavailable)`}
        </div>
        {left > 0 && (
          <>
            <button onClick={() => void job('/api/history/enrich')} disabled={!d.has_key}
              title="Length, description, tags. Resumes where it stopped.">
              Look up details ({num(left)} left, ≈{num(Math.ceil(left / 50))} API units)
            </button>
            {!d.has_key && <p className="err small">Needs YOUTUBE_API_KEY.</p>}
          </>
        )}
        <div className="cov">Meaning search: <b>{num(cover.embedded)}</b> of {num(cover.videos)} indexed</div>
        <button onClick={() => void job('/api/history/embed')}
          title="Local model, runs on this machine. Best after looking up details (descriptions make it smarter).">
          Index for meaning search
        </button>
        <hr />
        <ExportBox e={d.export} job={job} />
        <hr />
        <button onClick={() => void job('/api/history/sync')} disabled={!d.has_cookies}>Sync recent history</button>
        {!d.has_cookies && <p className="err small">No cookies file at <code>{d.cookies_file}</code>.</p>}
        <label className="small">
          Import Takeout <code>watch-history.json</code> or .zip:<br />
          <input type="file" ref={file} accept=".json,.zip" onChange={() => void imp()} />
        </label>
        <p className="muted small">
          Sync reads the newest 1,000 entries (no exact times). The Google export and Takeout have exact times
          (Takeout by hand: takeout.google.com → YouTube → History, format JSON). Read-only; history is never triaged
          automatically.
        </p>
      </details>
    </aside>
  );
}
