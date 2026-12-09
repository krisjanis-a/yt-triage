import { useIsFetching } from '@tanstack/react-query';
import { useState, type FormEvent } from 'react';
import { Link, NavLink, Outlet, ScrollRestoration, useLocation, useNavigate, useSearchParams } from 'react-router';

import { post } from '../api/client';
import { keys, queryClient, useAction } from '../api/queries';
import type { AppState } from '../api/types';
import { confirm } from '../lib/dialog';
import { kick, useJobWatcher, useLiveState } from '../lib/jobs';
import { useThumbs } from '../lib/prefs';
import { toast } from '../lib/toast';
import { Activity } from './Activity';
import { DialogHost } from './DialogHost';
import { Icon, type IconName } from './Icon';
import { Toaster } from './Toaster';

const NAV: { key: string; to: string; label: string; icon: IconName }[] = [
  { key: 'inbox', to: '/', label: 'Videos', icon: 'inbox' },
  { key: 'saved', to: '/?verdict=all&status=saved', label: 'Saved', icon: 'saved' },
  { key: 'channels', to: '/channels', label: 'Channels', icon: 'channels' },
  { key: 'playlists', to: '/playlists', label: 'Playlists', icon: 'playlists' },
  { key: 'history', to: '/history', label: 'History', icon: 'history' },
];
const NAV2: typeof NAV = [
  { key: 'apps', to: '/apps', label: 'Apps', icon: 'apps' },
  { key: 'chat', to: '/chat', label: 'Chat', icon: 'chat' },
  { key: 'settings', to: '/settings', label: 'Settings', icon: 'settings' },
];
const VERDICTS = [
  ['watch', 'Watch', 'var(--watch)'],
  ['summary', 'Summary', 'var(--summary)'],
  ['skip', 'Skip', 'var(--skip)'],
  ['untriaged', 'Not triaged', 'transparent'],
] as const;
// pages under Apps (curator, outputs) highlight the Apps entry
const APP_PATHS = ['/apps', '/curate', '/outputs'];

export function Layout() {
  useThumbs();
  useJobWatcher();
  const { data: st } = useLiveState();
  const fetching = useIsFetching({ predicate: (q) => q.queryKey[0] !== 'state' });
  return (
    <>
      {fetching > 0 && <div className="topbar-progress" />}
      <Masthead st={st} />
      <div className="shell">
        <Sidebar st={st} />
        <div className="content">
          <div id="ai-banner" hidden={!st || st.ai_on}>
            AI is switched off: no model requests, no MCP access. Rules, polling and imports keep running.
            {st?.ai_forced && ' Forced by YTTRIAGE_AI_OFF.'}
          </div>
          <main>
            <Outlet />
          </main>
        </div>
      </div>
      <Toaster />
      <DialogHost />
      <ScrollRestoration />
    </>
  );
}

function Masthead({ st }: { st: AppState | undefined }) {
  const navigate = useNavigate();
  const { pathname } = useLocation();
  const [params] = useSearchParams();
  const onInbox = pathname === '/';
  const [q, setQ] = useState(onInbox ? (params.get('q') ?? '') : '');
  const [lastQ, setLastQ] = useState(params.get('q'));
  if (onInbox && params.get('q') !== lastQ) {  // keep the box in step with back/forward navigation
    setLastQ(params.get('q'));
    setQ(params.get('q') ?? '');
  }

  const search = (e: FormEvent) => {
    e.preventDefault();
    // on the Videos page keep its filters; elsewhere search everything
    const next = onInbox ? new URLSearchParams(params) : new URLSearchParams({ verdict: 'all', status: 'all' });
    next.delete('page');
    if (q.trim()) next.set('q', q.trim());
    else next.delete('q');
    navigate(`/?${next}`);
  };

  const run = useAction(() => post<{ started: boolean }>('/api/run'), {
    onSuccess: (r) => {
      if (!r.started) toast('A check is already running');
      kick();
    },
  });

  const toggleAI = async () => {
    const want = !st?.ai_on;  // switching off never asks; switching back on does
    if (want && !(await confirm({ title: 'Switch AI back on?', ok: 'Switch on',
        message: 'Triage, summaries, chat and MCP access resume on their next request.' }))) return;
    try {
      const r = await post<{ ai_on: boolean }>('/api/ai', { on: want });
      queryClient.setQueryData<AppState>(keys.state, (s) => (s ? { ...s, ai_on: r.ai_on } : s));
      toast(r.ai_on ? 'AI is on' : 'AI is off: no model requests, no MCP access', { type: r.ai_on ? 'success' : 'warning' });
    } catch (err) {
      toast((err as Error).message, { type: 'error', title: 'Something went wrong' });
    }
  };

  return (
    <header className="mast">
      <Link className="logo" to="/" title="yt-triage home">
        <img src="/favicon.svg" alt="" />
        <span>
          yt-<i>triage</i>
        </span>
      </Link>
      <form className="search" role="search" onSubmit={search}>
        <div className="box">
          <input type="search" value={q} onChange={(e) => setQ(e.target.value)} placeholder="Search title, channel, topic"
            aria-label="Search" />
          <button title="Search" aria-label="Search">
            <Icon name="search" />
          </button>
        </div>
      </form>
      <div className="mast-right">
        <Activity jobs={st?.jobs ?? []} />
        <button id="runbtn" className="icon" disabled={run.isPending} onClick={() => run.mutate()}
          title="Check subscriptions for new videos, then triage them">
          <Icon name="refresh" />
          <span>Check now</span>
        </button>
        <button id="ai" className={!st || st.ai_on ? 'on' : 'off'} onClick={() => void toggleAI()}
          title="AI kill switch: one click stops all AI (triage, summaries, apps, chat, MCP) on its next request">
          {!st || st.ai_on ? 'AI on' : 'AI OFF'}
        </button>
      </div>
    </header>
  );
}

function Sidebar({ st }: { st: AppState | undefined }) {
  const { pathname, search } = useLocation();
  const params = new URLSearchParams(search);
  const counts = st?.counts;
  const isSaved = pathname === '/' && params.get('status') === 'saved';
  const active = (key: string) => {
    if (key === 'saved') return isSaved;
    if (key === 'inbox') return pathname === '/' && !isSaved;
    if (key === 'apps') return APP_PATHS.some((p) => pathname.startsWith(p));
    return pathname.startsWith(`/${key}`);
  };
  const item = (n: (typeof NAV)[number]) => (
    <NavLink key={n.key} to={n.to} className={() => (active(n.key) ? 'on' : '')} end>
      <Icon name={n.icon} />
      <span>{n.label}</span>
      {n.key === 'inbox' && !!counts?.verdicts.watch && <span className="n">{counts.verdicts.watch}</span>}
      {n.key === 'saved' && !!counts?.saved && <span className="n">{counts.saved}</span>}
    </NavLink>
  );
  return (
    <nav className="guide" aria-label="Main">
      {NAV.map(item)}
      <hr className="full" />
      {NAV2.map(item)}
      <hr className="full" />
      <h4 className="full">Verdicts</h4>
      {VERDICTS.map(([v, label, color]) => (
        <Link key={v} to={`/?verdict=${v}`}
          className={`full ${pathname === '/' && params.get('verdict') === v ? 'on' : ''}`}>
          <span className="dot"
            style={{ background: color, ...(v === 'untriaged' ? { border: '2px solid var(--muted)' } : {}) }} />
          {label}
          {!!counts?.verdicts[v] && <span className="n">{counts.verdicts[v]}</span>}
        </Link>
      ))}
      <div className="foot full">
        Changes YouTube only when you approve it.
        <br />
        Your library stays on this machine.
      </div>
    </nav>
  );
}
