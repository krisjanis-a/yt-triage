import { useEffect, useMemo, useRef, useState } from 'react';
import { Link, useSearchParams } from 'react-router';

import { post, upload } from '../api/client';
import { keys, queryClient, useAction, useChannels } from '../api/queries';
import type { ChannelRow, ChannelsData } from '../api/types';
import { LayoutToggle } from '../components/LayoutToggle';
import { RatingSelect } from '../components/RatingSelect';
import { Async, Avatar, useTitle } from '../components/ui';
import { confirm } from '../lib/dialog';
import { localtime } from '../lib/format';
import { kick } from '../lib/jobs';
import { LAYOUTS, usePref } from '../lib/prefs';
import { toast } from '../lib/toast';
import { HelpTip } from '../guidance/HelpTip';
import '../styles/channels.css';

const invalidate = () => void queryClient.invalidateQueries({ queryKey: keys.channels });

export function ChannelsPage() {
  useTitle('Channels');
  const q = useChannels();
  useOAuthResult();
  return <div className="p-channels"><Async q={q}>{(d) => <ChannelsView d={d} />}</Async></div>;
}

/** /channels?google_connected=1 | ?google_error=… after the OAuth round trip: toast once, then clean the URL. */
function useOAuthResult() {
  const [params, setParams] = useSearchParams();
  useEffect(() => {
    if (params.get('google_connected')) {
      toast('Syncing your subscriptions now…', { type: 'success', title: 'YouTube account connected' });
      kick();
    }
    const err = params.get('google_error');
    if (err) toast(err, { type: 'error', title: 'Could not connect' });
    if (params.has('google_connected') || params.has('google_error')) setParams({}, { replace: true });
  }, [params, setParams]);
}

const SORTS = {
  name: { label: 'Name', desc: false, key: (c: ChannelRow) => (c.title || c.id).toLowerCase() },
  rating: { label: 'Rating', desc: true, key: (c: ChannelRow) => c.rating ?? -1 },
  n: { label: 'Videos in library', desc: true, key: (c: ChannelRow) => c.n },
  n_watch: { label: 'Watch verdicts', desc: true, key: (c: ChannelRow) => c.n_watch },
  n_wl: { label: 'In Watch Later', desc: true, key: (c: ChannelRow) => c.n_wl },
  last_polled: { label: 'Last checked', desc: true, key: (c: ChannelRow) => c.last_polled ?? '' },
} as const;
type SortKey = keyof typeof SORTS;
const SORT_KEYS = Object.keys(SORTS) as SortKey[];

const RATING_FILTERS = {
  all: ['All ratings', () => true],
  rated: ['Rated', (r) => r !== null],
  unrated: ['Unrated', (r) => r === null],
  always: ['10 · always watch', (r) => r === 10],
  mid: ['1–9 · AI weighs it', (r) => r !== null && r >= 1 && r <= 9],
  muted: ['0 · muted', (r) => r === 0],
} as const satisfies Record<string, readonly [string, (r: number | null) => boolean]>;
type RatingFilter = keyof typeof RATING_FILTERS;

function ChannelsView({ d }: { d: ChannelsData }) {
  const [filter, setFilter] = useState('');
  const [rf, setRf] = useState<RatingFilter>('all');
  const [sort, setSort] = usePref<SortKey>('channels.sort', 'name', SORT_KEYS);
  const [dir, setDir] = usePref<'asc' | 'desc' | ''>('channels.dir', '', ['asc', 'desc', '']);
  const [layout, setLayout] = usePref('channels.layout', 'list', LAYOUTS);
  const desc = dir ? dir === 'desc' : SORTS[sort].desc;
  const shown = useMemo(() => {
    const needle = filter.trim().toLowerCase();
    const keep = RATING_FILTERS[rf][1] as (r: number | null) => boolean;
    const key = SORTS[sort].key as (c: ChannelRow) => string | number;
    const name = SORTS.name.key;
    return d.rows
      .filter((c) => keep(c.rating) && (!needle || (c.title || c.id).toLowerCase().includes(needle)))
      .sort((x, y) => {
        const a = key(x), b = key(y);
        const o = a < b ? -1 : a > b ? 1 : 0;
        return (desc ? -o : o) || name(x).localeCompare(name(y));
      });
  }, [d.rows, filter, rf, sort, desc]);
  return (
    <>
      <div className="page-h"><h1>Channels</h1><span className="sub">{d.rows.length} followed</span></div>
      <Account d={d} />
      {!d.google.connected && <TakeoutImport />}
      <p className="muted small legend" data-tour="channels.legend">
        Channel rating: <b>10</b> = every new video goes to Watch without an LLM call ·{' '}
        <b>1–9</b> = triaged by the AI, which weighs your rating · <b>Unrated</b> = triaged by the AI alone ·{' '}
        <b>0</b> = still collected, auto-skipped. You can also rate channels you don't follow from a video's page.
        <HelpTip id="channel-ratings" label="What do channel ratings do?" />
      </p>
      {d.rows.length > 0 && (
        <div className="ctools">
          <input type="search" placeholder="Filter channels" value={filter} onChange={(e) => setFilter(e.target.value)} />
          <select value={rf} title="Rating" onChange={(e) => setRf(e.target.value as RatingFilter)}>
            {Object.entries(RATING_FILTERS).map(([k, [label]]) => <option key={k} value={k}>{label}</option>)}
          </select>
          <select value={sort} title="Sort" onChange={(e) => { setSort(e.target.value as SortKey); setDir(''); }}>
            {SORT_KEYS.map((k) => <option key={k} value={k}>Sort: {SORTS[k].label}</option>)}
          </select>
          <button className="ghost dir" title={desc ? 'Descending' : 'Ascending'} aria-label="Reverse sort order"
            onClick={() => setDir(desc ? 'asc' : 'desc')}>{desc ? '↓' : '↑'}</button>
          <span className="muted small count">{shown.length === d.rows.length ? `${d.rows.length}` : `${shown.length} of ${d.rows.length}`}</span>
          <span className="spacer" />
          <span className="muted small"
            title={`Videos from this channel stored in yt-triage: recent ones found by subscription checks (last ${d.max_age_days} days), plus any in Watch Later or imported playlists. Not the channel's total on YouTube.`}>
            Counts are videos stored here ⓘ
          </span>
          <LayoutToggle value={layout} onChange={setLayout} />
        </div>
      )}
      <div className={`chlist ${layout}`}>
        {shown.map((c) => <ChannelItem key={c.id} c={c} />)}
      </div>
      {d.rows.length === 0 && (
        <div className="empty">
          No channels yet. {d.google.connected
            ? 'They appear after the next subscription sync.'
            : 'Connect your YouTube account above or import a Takeout file.'}
        </div>
      )}
      {d.rows.length > 0 && shown.length === 0 && <div className="empty">No channel matches these filters.</div>}
    </>
  );
}

function Account({ d }: { d: ChannelsData }) {
  const g = d.google;
  const s = d.last_sync;
  const sync = useAction(() => post<{ started: boolean }>('/api/subscriptions/sync'), {
    onSuccess: (r) => {
      if (!r.started) toast('A sync is already running');
      kick();
    },
  });
  const disconnect = async () => {
    if (!(await confirm({
      title: 'Disconnect YouTube account?', ok: 'Disconnect', danger: true,
      message: "Revokes yt-triage's access at Google and deletes the stored sign-in. Your channels here stay; they just stop syncing.",
    }))) return;
    try {
      await post('/api/google/disconnect');
      toast('YouTube account disconnected', { type: 'success' });
      invalidate();
    } catch (e) {
      toast((e as Error).message, { type: 'error' });
    }
  };
  return (
    <div className="acct" data-tour="channels.account">
      {g.connected ? (
        <>
          <span className={`dot ${g.error ? 'bad' : 'on'}`} />
          <div className="who">
            <strong>YouTube account connected</strong>{g.channel_title && ` · ${g.channel_title}`}
            <div className={`small ${g.error || (s && !s.ok) ? 'err' : 'muted'}`}>
              {g.error ? g.error : s ? (
                <>Last sync {localtime(s.started)}{!s.ok && ` failed: ${(s.error ?? '').slice(0, 160)}`} · syncs every {Math.trunc(d.sync_hours)} h</>
              ) : 'Not synced yet'}
            </div>
          </div>
          {g.error
            ? <a className="btn primary" href="/oauth/start">Reconnect</a>
            : <button className="primary" disabled={sync.isPending} onClick={() => sync.mutate()}>Sync now</button>}
          <button className="ghost" onClick={() => void disconnect()}>Disconnect</button>
          <p className="muted small shared">Shares the Google app “yt-triage” with the history export (History page): removing the app in your Google account ends both.</p>
        </>
      ) : (
        <>
          <span className="dot" />
          <div className="who">
            <strong>Sync subscriptions automatically</strong>
            <div className="small muted">
              Connect your YouTube account (read-only) and your subscription list stays in sync, checked every{' '}
              {Math.trunc(d.sync_hours)} h. New subscriptions are added, unsubscribed ones removed.
            </div>
          </div>
          {g.configured
            ? <a className="btn red" href="/oauth/start">Connect YouTube account</a>
            : <button className="red" disabled title="Set up the Google client first (see below)">Connect YouTube account</button>}
        </>
      )}
      {!g.configured && (
        <details className="setup">
          <summary>One-time setup (about 5 minutes)</summary>
          <ol>
            <li>In <a href="https://console.cloud.google.com/auth/overview" target="_blank" rel="noopener">Google Cloud → Google Auth Platform</a>{' '}
              (same project as your API key): <b>Branding</b> → app name + your email; <b>Audience</b> → External.</li>
            <li><b>Audience → Publish app</b> ("In production"). In "Testing" mode Google ends the sign-in after 7 days.
              Google will show "app not verified" when you connect: that's expected for a personal app (Advanced → continue).</li>
            <li><b>Data access</b> → add scope <code>.../auth/youtube.readonly</code>.</li>
            <li><b>Clients → Create client</b> → Web application → Authorized redirect URI <code>{g.redirect_uri}</code>.</li>
            <li>Put the client ID and secret in <code>.env</code> as <code>GOOGLE_OAUTH_CLIENT_ID</code> and{' '}
              <code>GOOGLE_OAUTH_CLIENT_SECRET</code>, then <code>make service-restart</code>.</li>
          </ol>
        </details>
      )}
    </div>
  );
}

/** Without a connected account, the subscription list comes from your own Takeout/OPML export. */
function TakeoutImport() {
  const file = useRef<HTMLInputElement>(null);
  const imp = async () => {
    const f = file.current?.files?.[0];
    if (!f) return toast('Choose a subscriptions.csv or OPML file first', { type: 'warning' });
    try {
      const r = await upload<{ added: number }>('/api/channels/import', f);
      toast('Press "Check now" to fetch their latest videos.', { type: 'success', title: `Added ${r.added} channels` });
      invalidate();
    } catch (e) {
      toast((e as Error).message, { type: 'error', title: 'Import failed' });
    } finally {
      if (file.current) file.current.value = '';
    }
  };
  return (
    <div className="addbar">
      <label className="muted"
        title="Google Takeout: takeout.google.com → deselect all → YouTube and YouTube Music → only subscriptions → export; the zip contains subscriptions.csv">
        Or import your subscriptions.csv (Takeout) / OPML:{' '}
        <input type="file" ref={file} accept=".csv,.opml,.xml" onChange={() => void imp()} />
      </label>
    </div>
  );
}

function ChannelItem({ c }: { c: ChannelRow }) {
  const [muted, setMuted] = useState(c.rating === 0);
  const [removed, setRemoved] = useState(false);
  const tot = c.n_watch + c.n_summary + c.n_skip;
  const del = async () => {
    if (!(await confirm({
      title: 'Stop following this channel?', ok: 'Unfollow', danger: true,
      message: 'Only in yt-triage; your YouTube subscription is unchanged. Videos already stored stay.',
    }))) return;
    setRemoved(true);
    try {
      await post(`/api/channels/${encodeURIComponent(c.id)}`, { delete: true });
      queryClient.setQueryData<ChannelsData>(keys.channels, (d) => d && { ...d, rows: d.rows.filter((x) => x.id !== c.id) });
    } catch (e) {
      setRemoved(false);
      toast((e as Error).message, { type: 'error' });
    }
  };
  if (removed) return null;
  const yt = `https://www.youtube.com/channel/${c.id}`;
  const page = `/channel/${encodeURIComponent(c.id)}`;
  return (
    <div className={`ch ${muted ? 'muted-ch' : ''}`}>
      <Link to={page} tabIndex={-1}><Avatar src={c.thumb} name={c.title} /></Link>
      <div className="info">
        <Link className="name" to={page}>{c.title || c.id}</Link>
        <a className="yt" href={yt} target="_blank" rel="noopener" title="Open on YouTube">YouTube ↗</a>
        <div className="stats">
          <span>{c.n} in library</span>
          {!!c.n_wl && <><span className="sep" />{c.n_wl} in Watch Later</>}
          {!!c.n_watch && <><span className="sep" /><span style={{ color: 'var(--watch)' }}>{c.n_watch} watch</span></>}
          {!!c.n_summary && <><span className="sep" /><span style={{ color: 'var(--summary)' }}>{c.n_summary} summary</span></>}
          {!!c.n_skip && <><span className="sep" />{c.n_skip} skip</>}
          <span className="sep" />checked {c.last_polled ? localtime(c.last_polled) : 'never'}
        </div>
        {tot > 0 && (
          <div className="vbar" title="verdict mix">
            <i style={{ width: `${(100 * c.n_watch) / tot}%`, background: 'var(--watch)' }} />
            <i style={{ width: `${(100 * c.n_summary) / tot}%`, background: 'var(--summary)' }} />
            <i style={{ width: `${(100 * c.n_skip) / tot}%`, background: 'var(--skip)' }} />
          </div>
        )}
        {c.note && <div className="note small" title={c.note}>“{c.note}”</div>}
        {c.last_error && <div className="err">{c.last_error.slice(0, 120)}</div>}
      </div>
      <div className="ctrl">
        <RatingSelect channelId={c.id} rating={c.rating} onChange={(r) => setMuted(r === 0)} />
        {c.origin === 'youtube' ? (
          <span className="synced"
            title="Synced from your YouTube subscriptions. To stop following, unsubscribe on YouTube (the next sync removes it) or rate it 0 here.">
            <svg viewBox="0 0 24 24"><path d="M20 11a8 8 0 1 0-2.3 5.7" /><path d="M20 4v7h-7" /></svg>Synced
          </span>
        ) : (
          <button className="ghost" onClick={() => void del()}>Remove</button>
        )}
      </div>
    </div>
  );
}
