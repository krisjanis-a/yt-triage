import { useMemo, useState } from 'react';
import { Link } from 'react-router';

import { post } from '../api/client';
import { keys, queryClient, useLibrary, usePlaylists } from '../api/queries';
import type { LibraryPlaylist } from '../api/types';
import { Loading, useTitle } from '../components/ui';
import { HelpTip } from '../guidance/HelpTip';
import { num, plural } from '../lib/format';
import { kick, useLiveState } from '../lib/jobs';
import { toast } from '../lib/toast';
import '../styles/playlists.css';
import '../styles/playlist-browser.css';

type Show = 'all' | 'own' | 'saved' | 'new';
const SHOW: [Show, string][] = [['all', 'All'], ['own', 'Yours'], ['saved', 'Saved'], ['new', 'Not imported']];
const LIST_SVG = <path d="M4 6h12M4 11h12M4 16h7M15 14.5v5l4-2.5z" />;

export function PlaylistBrowserPage() {
  useTitle('Playlist browser');
  const lib = useLibrary();
  const pls = usePlaylists();
  return (
    <div className="p-playlists p-plbrowse">
      <div className="crumb"><Link to="/apps">← Apps</Link> · <Link to="/playlists">Playlists</Link></div>
      {lib.error ? (
        <div className="empty err">
          {(lib.error as Error).message}
          <div className="small" style={{ marginTop: 8 }}>
            The playlist browser reads your library with the cookies file: <Link to="/help#cookies">how to create it</Link>.
          </div>
          <button style={{ marginTop: 12 }} onClick={() => void lib.refetch()}>Try again</button>
        </div>
      ) : lib.data && pls.data ? (
        <Browser rows={lib.data.rows} imported={new Set(pls.data.rows.map((p) => p.id))}
          reloading={lib.isFetching} reload={() => void lib.refetch()} />
      ) : (
        <Loading label="Reading your playlists from YouTube…" />
      )}
    </div>
  );
}

function Browser({ rows, imported, reloading, reload }: {
  rows: LibraryPlaylist[];
  imported: Set<string>;
  reloading: boolean;
  reload: () => void;
}) {
  const [q, setQ] = useState('');
  const [show, setShow] = useState<Show>('all');
  const [sel, setSel] = useState<Set<string>>(new Set());
  const state = useLiveState();
  const running = state.data?.jobs.some((j) => j.key === 'import:many' && j.state === 'running');

  const visible = useMemo(() => {
    const needle = q.trim().toLowerCase();
    return rows.filter((p) =>
      (show === 'all' || (show === 'own' && p.kind !== 'saved') || (show === 'saved' && p.kind === 'saved')
        || (show === 'new' && !imported.has(p.id)))
      && (!needle || p.title.toLowerCase().includes(needle) || p.owner.toLowerCase().includes(needle)));
  }, [rows, q, show, imported]);

  const toggle = (id: string) => setSel((s) => {
    const n = new Set(s);
    if (n.has(id)) n.delete(id); else n.add(id);
    return n;
  });
  const selectVisible = () => setSel((s) => new Set([...s, ...visible.filter((p) => !imported.has(p.id)).map((p) => p.id)]));
  const chosen = rows.filter((p) => sel.has(p.id));
  const videos = chosen.reduce((n, p) => n + (p.count ?? 0), 0);

  const importSelected = async () => {
    try {
      const r = await post<{ started: boolean }>('/api/playlists/import-many', {
        playlists: chosen.map((p) => ({ id: p.id, title: p.title })),
      });
      if (!r.started) {
        toast('An import from the playlist browser is already running', { type: 'warning' });
        return;
      }
      toast(`Importing ${chosen.length} ${plural(chosen.length, 'playlist')}. They show up on Playlists and in your Feed as each one finishes.`);
      setSel(new Set());
      kick();
      void queryClient.invalidateQueries({ queryKey: keys.playlists });
    } catch (e) {
      toast((e as Error).message, { type: 'error' });
    }
  };

  const nImported = rows.filter((p) => imported.has(p.id)).length;
  return (
    <>
      <div className="page-h">
        <h1>Playlist browser</h1>
        <span className="sub">{rows.length} in your YouTube library · {nImported} imported</span>
        <HelpTip id="playlist-browser" label="How does the playlist browser work?" />
      </div>
      <div className="bar">
        <input type="search" placeholder="Filter by title or channel" value={q} onChange={(e) => setQ(e.target.value)} />
        <div className="seg">
          {SHOW.map(([k, label]) => (
            <button key={k} className={k === show ? 'primary' : ''} onClick={() => setShow(k)}>{label}</button>
          ))}
        </div>
        <button className="ghost" onClick={selectVisible}>Select all</button>
        <button className="ghost" disabled={!sel.size} onClick={() => setSel(new Set())}>Clear</button>
        <button className="ghost" disabled={reloading} onClick={reload}>{reloading ? 'Reloading…' : 'Reload from YouTube'}</button>
        <span className="spacer" />
        <button className="primary" disabled={!sel.size || running} onClick={() => void importSelected()}
          title={running ? 'An import is running' : undefined}>
          {sel.size ? `Import ${sel.size} ${plural(sel.size, 'playlist')}` : 'Import'}
        </button>
      </div>
      <p className="muted small note">
        Tick playlists and press <b>Import</b>: their videos join your Feed. Ticking one that is already imported refreshes it.
        {!!sel.size && <> Selected: about {num(videos)} videos.</>} Importing never changes anything on YouTube; new videos are
        not triaged automatically.
      </p>
      <div className="grid">
        {visible.map((p) => (
          <Card key={p.id} p={p} on={sel.has(p.id)} imported={imported.has(p.id)} toggle={() => toggle(p.id)} />
        ))}
        {visible.length === 0 && <div className="empty" style={{ gridColumn: '1/-1' }}>No playlists match.</div>}
      </div>
    </>
  );
}

function Card({ p, on, imported, toggle }: { p: LibraryPlaylist; on: boolean; imported: boolean; toggle: () => void }) {
  return (
    <label className={`pl pick ${on ? 'on' : ''}`}>
      <span className="cover">
        <span className="img">
          {p.thumb && <img loading="lazy" src={p.thumb} alt="" onError={(e) => e.currentTarget.removeAttribute('src')} />}
          <span className="ph"><svg viewBox="0 0 24 24" width="44" height="44">{LIST_SVG}</svg></span>
        </span>
        <input type="checkbox" checked={on} onChange={toggle} aria-label={`Select ${p.title}`} />
        {imported && <span className="done">Imported</span>}
        {p.count !== null && (
          <span className="count"><svg viewBox="0 0 24 24" width="14" height="14">{LIST_SVG}</svg>{num(p.count)} videos</span>
        )}
      </span>
      <h3>{p.title}</h3>
      <div className="meta">
        {p.kind === 'saved' && <><span className="kind saved">Saved</span><span className="sep" /></>}
        {p.owner || p.privacy}
        <span className="sep" />
        <a href={`https://www.youtube.com/playlist?list=${encodeURIComponent(p.id)}`} target="_blank" rel="noreferrer"
          onClick={(e) => e.stopPropagation()}>YouTube ↗</a>
      </div>
    </label>
  );
}
