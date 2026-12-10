import { useState } from 'react';
import { Link } from 'react-router';

import { post } from '../api/client';
import { keys, queryClient, usePlaylists } from '../api/queries';
import type { PlaylistRow, PlaylistsData } from '../api/types';
import { Async, useTitle } from '../components/ui';
import { confirm } from '../lib/dialog';
import { localtime, num, ytThumb } from '../lib/format';
import { kick } from '../lib/jobs';
import { toast } from '../lib/toast';
import { HelpTip } from '../guidance/HelpTip';
import '../styles/playlists.css';

const LIST_SVG = <path d="M4 6h12M4 11h12M4 16h7M15 14.5v5l4-2.5z" />;
const WL_SVG = <><circle cx="12" cy="12" r="8.5" /><path d="M12 7.5V12l3 2" /></>;

async function startImport(url: string) {
  try {
    const r = await post<{ started: boolean }>('/api/playlists/import', { url });
    if (!r.started) toast('That import is already running', { type: 'warning' });
    kick();
    return true;
  } catch (e) {
    toast((e as Error).message, { type: 'error' });
    return false;
  }
}

export function PlaylistsPage() {
  useTitle('Playlists');
  const q = usePlaylists();
  return <div className="p-playlists"><Async q={q}>{(d) => <PlaylistsView d={d} />}</Async></div>;
}

function PlaylistsView({ d }: { d: PlaylistsData }) {
  const [url, setUrl] = useState('');
  const imp = async () => {
    if (url.trim() && (await startImport(url.trim()))) setUrl('');
  };
  return (
    <>
      <div className="page-h"><h1>Playlists</h1><span className="sub">{d.rows.length} imported</span></div>
      <div className="addbar" data-tour="playlists.import">
        <button className="red" disabled={!d.has_cookies} onClick={() => void startImport('WL')}>Import Watch Later</button>
        <HelpTip id={d.has_cookies ? 'import-wl' : 'cookies'} label={d.has_cookies ? 'How does the import work?' : 'Why is this greyed out?'} />
        <input id="url" placeholder="Playlist URL (public, unlisted, or private with cookies)" value={url}
          onChange={(e) => setUrl(e.target.value)} onKeyDown={(e) => e.key === 'Enter' && void imp()} />
        <button className="primary" disabled={!url.trim()} onClick={() => void imp()}>Import playlist</button>
        <Link className="btn" to="/playlists/browse" title={d.has_cookies ? undefined : 'Needs the cookies file'}>
          Browse my playlists
        </Link>
      </div>
      {!d.has_cookies && (
        <p className="err small">
          No cookies file at <code>{d.cookies_file}</code>. Watch Later and private playlists need one; see README → "Cookies".
        </p>
      )}
      <p className="muted small note">
        Re-importing updates positions and drops videos you removed on YouTube. Importing never changes anything on YouTube.
        New videos are not triaged automatically: use "Triage" (one LLM call per 15 videos or so).
      </p>
      <div className="grid">
        {d.rows.map((p) => <PlaylistCard key={p.id} p={p} />)}
        {d.rows.length === 0 && (
          <div className="empty" style={{ gridColumn: '1/-1' }}>No playlists imported yet. Start with your Watch Later.</div>
        )}
      </div>
    </>
  );
}

function PlaylistCard({ p }: { p: PlaylistRow }) {
  const href = `/feed?verdict=all&show=all&source=${encodeURIComponent(p.id)}&order=position`;
  const triage = async () => {
    const n = p.untriaged;
    if (!(await confirm({
      title: `Triage ${n ? `${n.toLocaleString()} ` : ''}untriaged videos?`, ok: 'Start triage',
      message: `Uses about ${n ? Math.ceil(n / 15).toLocaleString() : '1 per 15 videos'} LLM calls. Rules (muted channels, Shorts, length) are applied first for free.`,
    }))) return;
    try {
      await post('/api/triage', { source: p.id });
      kick();
    } catch (e) {
      toast((e as Error).message, { type: 'error' });
    }
  };
  const del = async () => {
    if (!(await confirm({
      title: 'Remove this playlist?', ok: 'Remove', danger: true,
      message: 'Removes it from yt-triage only. Nothing changes on YouTube, and you can import it again any time. '
        + 'Its videos that are in no other source are forgotten too, unless you rated, commented on, watched, hid or summarised them.',
    }))) return;
    try {
      await post(`/api/playlists/${encodeURIComponent(p.id)}/delete`);
      queryClient.setQueryData<PlaylistsData>(keys.playlists, (d) => d && { ...d, rows: d.rows.filter((x) => x.id !== p.id) });
      void queryClient.invalidateQueries({ queryKey: keys.sources });
    } catch (e) {
      toast((e as Error).message, { type: 'error' });
    }
  };
  const svgProps = { viewBox: '0 0 24 24' };
  return (
    <div className="pl">
      <Link className="cover" to={href}>
        <span className="img">
          {p.cover && <img loading="lazy" src={ytThumb(p.cover)} alt="" />}
          <span className="ph"><svg {...svgProps} width="44" height="44">{p.id === 'WL' ? WL_SVG : LIST_SVG}</svg></span>
        </span>
        <span className="count"><svg {...svgProps} width="14" height="14">{LIST_SVG}</svg>{num(p.item_count)} videos</span>
      </Link>
      <h3><Link to={href}>{p.title}</Link></h3>
      <div className="meta">
        {!!p.n_watch && <><span style={{ color: 'var(--watch)' }}>{num(p.n_watch)} worth watching</span><span className="sep" /></>}
        {!!p.untriaged && <>{num(p.untriaged)} not triaged<span className="sep" /></>}
        {!!p.secs && <>{num(Math.round(p.secs / 3600))} h<span className="sep" /></>}
        imported {localtime(p.imported_at)}
      </div>
      <div className="acts" data-tour="playlists.acts">
        <button className="ghost" onClick={() => void startImport(p.url?.includes('list=WL') ? 'WL' : p.url)}>Refresh</button>
        {!!p.untriaged && <button onClick={() => void triage()}>Triage</button>}
        {p.id === 'WL'
          ? <Link className="btn ghost" to="/curate">Curate</Link>
          : <Link className="btn ghost" to={`/apps/learning_plan?playlist=${encodeURIComponent(p.id)}`}>Learning plan</Link>}
        <button className="ghost" onClick={() => void del()}>Remove</button>
      </div>
    </div>
  );
}
