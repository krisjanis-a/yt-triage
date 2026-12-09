import { useEffect, useState } from 'react';
import { Link, useLocation } from 'react-router';

import { Spinner } from '../components/ui';
import { HelpAsk } from './HelpAsk';
import { HelpHtml } from './HelpHtml';
import { entriesFor, searchEntries, useHelp, type HelpEntry } from './api';
import { useGuidance } from './GuidanceProvider';
import { chapterForPath } from './tour/chapters';
import '../styles/help.css';

/** The ? panel: help for the current page, a search over all help and the help assistant. */
export function HelpPanel() {
  const { panel, openPanel, closePanel } = useGuidance();
  const { pathname } = useLocation();
  useEffect(() => {
    if (!panel) return;
    const key = (e: KeyboardEvent) => e.key === 'Escape' && closePanel();
    document.addEventListener('keydown', key);
    return () => document.removeEventListener('keydown', key);
  }, [panel, closePanel]);
  if (!panel) return null;
  return (
    <aside className="help-panel" aria-label="Help">
      <header>
        <nav className="help-tabs" role="tablist">
          <button role="tab" aria-selected={panel === 'page'} className={panel === 'page' ? 'on' : ''}
            onClick={() => openPanel('page')}>This page</button>
          <button role="tab" aria-selected={panel === 'ask'} className={panel === 'ask' ? 'on' : ''}
            onClick={() => openPanel('ask')}>Ask</button>
        </nav>
        <button className="ghost x" onClick={closePanel} title="Close (Esc)" aria-label="Close help">✕</button>
      </header>
      <div className="help-body">
        {panel === 'page' ? <PageHelp path={pathname} /> : <HelpAsk />}
      </div>
    </aside>
  );
}

function PageHelp({ path }: { path: string }) {
  const { closePanel, focus } = useGuidance();
  const q = useHelp();
  const [query, setQuery] = useState('');
  if (q.isPending) return <Spinner />;
  if (q.isError) return <p className="err">{(q.error as Error).message}</p>;
  let list = query.trim() ? searchEntries(q.data, query) : entriesFor(q.data, path);
  const focused = !query.trim() && focus ? q.data.topics.flatMap((t) => t.entries).find((e) => e.id === focus) : undefined;
  if (focused) list = [focused, ...list.filter((e) => e.id !== focused.id)];
  return (
    <>
      <input type="search" placeholder="Search all help" value={query} onChange={(e) => setQuery(e.target.value)}
        aria-label="Search all help" />
      <PanelExtras path={path} />
      {list.map((e) => <PanelEntry key={`${focus}:${e.id}`} e={e} open={e === focused} onNavigate={closePanel} />)}
      {!list.length && <p className="muted small">{query.trim() ? 'Nothing found.' : 'No help for this page yet.'}</p>}
      <p className="small"><Link to="/help" onClick={closePanel}>All help topics →</Link></p>
    </>
  );
}

function PanelEntry({ e, open, onNavigate }: { e: HelpEntry; open?: boolean; onNavigate: () => void }) {
  return (
    <details className="help-entry" open={open}>
      <summary>{e.question}</summary>
      <HelpHtml html={e.html} onNavigate={onNavigate} />
    </details>
  );
}

/** "Tour this page" when a tour chapter covers it. */
function PanelExtras({ path }: { path: string }) {
  const { startTour } = useGuidance();
  const hit = chapterForPath(path);
  if (!hit) return null;
  return (
    <div className="help-extras">
      <button className="small" onClick={() => startTour(hit.chapter.id, hit.segment)}>▶ Tour this page</button>
    </div>
  );
}
