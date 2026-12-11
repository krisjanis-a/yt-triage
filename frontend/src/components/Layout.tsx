import { useIsFetching } from '@tanstack/react-query';
import { useState, type FormEvent } from 'react';
import { Link, NavLink, Outlet, ScrollRestoration, useLocation, useNavigate, useSearchParams } from 'react-router';

import { post } from '../api/client';
import { keys, queryClient, useAction } from '../api/queries';
import type { AppState } from '../api/types';
import { confirm } from '../lib/dialog';
import { kick, useJobWatcher, useLiveState } from '../lib/jobs';
import { toast } from '../lib/toast';
import { GuidanceProvider, useGuidance } from '../guidance/GuidanceProvider';
import { HelpPanel } from '../guidance/HelpPanel';
import { Activity } from './Activity';
import { DialogHost } from './DialogHost';
import { PageNav } from './PageNav';
import { Icon, type IconName } from './Icon';
import { Toaster } from './Toaster';

const NAV: { key: string; to: string; label: string; icon: IconName }[] = [
  { key: 'home', to: '/', label: 'Home', icon: 'home' },
  { key: 'inbox', to: '/feed', label: 'Feed', icon: 'inbox' },
  { key: 'channels', to: '/channels', label: 'Channels', icon: 'channels' },
  { key: 'playlists', to: '/playlists', label: 'Playlists', icon: 'playlists' },
  { key: 'history', to: '/history', label: 'History', icon: 'history' },
];
const NAV2: typeof NAV = [
  { key: 'apps', to: '/apps', label: 'Apps', icon: 'apps' },
  { key: 'chat', to: '/chat', label: 'Chat', icon: 'chat' },
  { key: 'help', to: '/help', label: 'Help', icon: 'help' },
  { key: 'settings', to: '/settings', label: 'Settings', icon: 'settings' },
];
// pages under Apps (curator, outputs) highlight the Apps entry
const APP_PATHS = ['/apps', '/curate', '/outputs'];

export function Layout() {
  useJobWatcher();
  const { data: st } = useLiveState();
  const fetching = useIsFetching({ predicate: (q) => q.queryKey[0] !== 'state' });
  return (
    <GuidanceProvider>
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
            <PageNav />
            <Outlet />
          </main>
        </div>
      </div>
      <HelpPanel />
      <Toaster />
      <DialogHost />
      <ScrollRestoration />
    </GuidanceProvider>
  );
}

function Masthead({ st }: { st: AppState | undefined }) {
  const navigate = useNavigate();
  const { pathname } = useLocation();
  const [params] = useSearchParams();
  const guidance = useGuidance();
  const onInbox = pathname === '/feed';
  const [q, setQ] = useState(onInbox ? (params.get('q') ?? '') : '');
  const [lastQ, setLastQ] = useState(params.get('q'));
  if (onInbox && params.get('q') !== lastQ) {  // keep the box in step with back/forward navigation
    setLastQ(params.get('q'));
    setQ(params.get('q') ?? '');
  }

  const search = (e: FormEvent) => {
    e.preventDefault();
    // on the Feed keep its filters; elsewhere search everything
    const next = onInbox ? new URLSearchParams(params) : new URLSearchParams({ verdict: 'all', show: 'all' });
    next.delete('page');
    if (q.trim()) next.set('q', q.trim());
    else next.delete('q');
    navigate(`/feed?${next}`);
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
      <form className="search" role="search" onSubmit={search} data-tour="mast.search">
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
        <button id="runbtn" data-tour="mast.check" className="icon" disabled={run.isPending} onClick={() => run.mutate()}
          title="Check subscriptions for new videos, then triage them">
          <Icon name="refresh" />
          <span>Check now</span>
        </button>
        <button id="ai" data-tour="mast.ai" className={!st || st.ai_on ? 'on' : 'off'} onClick={() => void toggleAI()}
          title="AI kill switch: one click stops all AI (triage, summaries, apps, chat, MCP) on its next request">
          {!st || st.ai_on ? 'AI on' : 'AI OFF'}
        </button>
        <button id="helpbtn" data-tour="mast.help" className={`icon ${guidance.panel ? 'cur' : ''}`} aria-expanded={!!guidance.panel}
          onClick={() => (guidance.panel ? guidance.closePanel() : guidance.openPanel())} title="Help for this page"
          aria-label="Help for this page">?</button>
      </div>
    </header>
  );
}

function Sidebar({ st }: { st: AppState | undefined }) {
  const { pathname } = useLocation();
  const { hasUpdates } = useGuidance();
  const counts = st?.counts;
  const active = (key: string) => {
    if (key === 'home') return pathname === '/';
    if (key === 'inbox') return pathname === '/feed';
    if (key === 'channels') return pathname.startsWith('/channel');
    if (key === 'apps') return APP_PATHS.some((p) => pathname.startsWith(p));
    return pathname.startsWith(`/${key}`);
  };
  const item = (n: (typeof NAV)[number]) => (
    <NavLink key={n.key} to={n.to} className={() => (active(n.key) ? 'on' : '')} end>
      <Icon name={n.icon} />
      <span>{n.label}</span>
      {n.key === 'inbox' && !!counts?.verdicts.watch && <span className="n">{counts.verdicts.watch}</span>}
      {n.key === 'help' && hasUpdates && <span className="upd-dot" title="Tour updated since you took it" />}
    </NavLink>
  );
  return (
    <nav className="guide" aria-label="Main" data-tour="nav.main">
      {NAV.map(item)}
      <hr className="full" />
      {NAV2.map(item)}
      <hr className="full" />
      <div className="foot full">
        Changes YouTube only when you approve it.
        <br />
        Your library stays on this machine.
      </div>
    </nav>
  );
}
