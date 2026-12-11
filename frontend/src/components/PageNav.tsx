// Back / forward bar above every page. Walks this tab's in-app history (lib/navTrail); with nothing to go back to
// (page opened directly), Back leads to the page's parent section instead.
import { useLayoutEffect, useState } from 'react';
import { Link, useLocation, useNavigate, useNavigationType } from 'react-router';
import { historyIdx, neighbour, record, titleOf } from '../lib/navTrail';
import { Icon } from './Icon';

const SECTIONS: Record<string, string> = {
  '/': 'Home', '/feed': 'Feed', '/channels': 'Channels', '/playlists': 'Playlists', '/history': 'History',
  '/apps': 'Apps', '/outputs': 'Outputs', '/chat': 'Chat', '/help': 'Help', '/settings': 'Settings',
  '/settings/usage': 'Usage', '/curate': 'Curate',
};
// Detail pages whose parent is not simply the path minus its last part.
const PARENT: [RegExp, string][] = [[/^\/video\//, '/feed'], [/^\/channel\//, '/channels'], [/^\/curate$/, '/apps']];

function parentOf(path: string): string | null {
  for (const [re, to] of PARENT) if (re.test(path)) return to;
  const cut = path.replace(/\/[^/]+\/?$/, '') || '/';
  return cut !== path && path !== '/' && SECTIONS[cut] ? cut : null;
}

const label = (path: string) => titleOf(path) ?? SECTIONS[path.split(/[?#]/)[0]] ?? 'previous page';

export function PageNav() {
  const loc = useLocation();
  const navType = useNavigationType();
  const navigate = useNavigate();
  const [trail, setTrail] = useState<ReturnType<typeof record> | null>(null);
  const [idx, setIdx] = useState(0);

  useLayoutEffect(() => {
    const i = historyIdx();
    setIdx(i);
    setTrail(record(i, loc.pathname + loc.search, navType === 'PUSH'));
  }, [loc.key, loc.pathname, loc.search, navType]);

  const back = trail && neighbour(trail, idx, -1);
  const fwd = trail && neighbour(trail, idx, 1);
  const parent = back ? null : parentOf(loc.pathname);

  return (
    <nav className="pagenav" aria-label="Page history">
      {back ? (
        <button className="pn-back" onClick={() => void navigate(back.delta)} title="Back (Alt+←)">
          <Icon name="back" /><span>{label(back.path)}</span>
        </button>
      ) : parent ? (
        <Link className="pn-back" to={parent} title={`Up to ${label(parent)}`}>
          <Icon name="back" /><span>{label(parent)}</span>
        </Link>
      ) : (
        <button className="pn-back" disabled aria-label="Back"><Icon name="back" /></button>
      )}
      {fwd ? (
        <button className="pn-fwd" onClick={() => void navigate(fwd.delta)} title="Forward (Alt+→)">
          <span>{label(fwd.path)}</span><Icon name="forward" />
        </button>
      ) : (
        <button className="pn-fwd" disabled aria-label="Forward"><Icon name="forward" /></button>
      )}
    </nav>
  );
}
