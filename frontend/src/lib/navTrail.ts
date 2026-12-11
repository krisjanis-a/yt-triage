// In-app back/forward: remembers which page sits at each browser-history position of this tab (sessionStorage),
// so the page nav can name the previous and next page and know whether forward is possible.
// React Router keeps the position in history.state.idx; a new page opened mid-trail drops the forward part.

const KEY = 'yt-triage:nav-trail';
const TITLES = 'yt-triage:nav-titles';

type Trail = { paths: Record<number, string>; max: number };

// Read before the router stamps the entry: no idx means a fresh page load on a new history entry (typed URL,
// link from outside), where the router restarts at 0, so an old trail of this tab no longer matches.
if (typeof (window.history.state as { idx?: number } | null)?.idx !== 'number') {
  try {
    sessionStorage.removeItem('yt-triage:nav-trail');
  } catch {
    /* blocked storage */
  }
}

const read = <T,>(key: string, empty: T): T => {
  try {
    return (JSON.parse(sessionStorage.getItem(key) || 'null') as T) ?? empty;
  } catch {
    return empty;
  }
};
const write = (key: string, v: unknown) => {
  try {
    sessionStorage.setItem(key, JSON.stringify(v));
  } catch {
    /* storage full or blocked: the nav falls back to the parent link */
  }
};

export const historyIdx = (): number => {
  const i = (window.history.state as { idx?: number } | null)?.idx;
  return typeof i === 'number' ? i : 0;
};

/** Record the page now at `idx`. A push drops every entry after it, like the browser does. */
export function record(idx: number, path: string, push: boolean): Trail {
  const t = read<Trail>(KEY, { paths: {}, max: -1 });
  if (push) {
    for (const k of Object.keys(t.paths)) if (Number(k) > idx) delete t.paths[Number(k)];
    t.max = idx;
  }
  t.paths[idx] = path;
  t.max = Math.max(t.max, idx);
  write(KEY, t);
  return t;
}

export function rememberTitle(path: string, title: string) {
  const m = read<Record<string, string>>(TITLES, {});
  if (m[path] === title) return;
  m[path] = title;
  const keys = Object.keys(m);
  if (keys.length > 300) for (const k of keys.slice(0, keys.length - 300)) delete m[k];
  write(TITLES, m);
}

export const titleOf = (path: string): string | undefined => read<Record<string, string>>(TITLES, {})[path];

const pathname = (p: string) => p.split(/[?#]/)[0];

/** Nearest entry in direction `dir` that is a different page (a filter or search change is not a step). */
export function neighbour(t: Trail, idx: number, dir: -1 | 1): { delta: number; path: string } | null {
  const here = pathname(t.paths[idx] ?? '');
  for (let i = idx + dir; i >= 0 && i <= t.max; i += dir) {
    const p = t.paths[i];
    if (p === undefined) return null;
    if (pathname(p) !== here) return { delta: i - idx, path: p };
  }
  return null;
}
