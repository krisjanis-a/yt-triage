// Small presentational pieces used across pages.
import { useEffect, useRef, useState, type ReactNode } from 'react';

import type { Verdict } from '../api/types';
import { avatarColor, scoreTier } from '../lib/format';
import { useLocation } from 'react-router';
import { rememberTitle } from '../lib/navTrail';

export function useTitle(title: string | undefined) {
  const { pathname, search } = useLocation();
  useEffect(() => {
    document.title = title ? `${title} · yt-triage` : 'yt-triage';
    if (title) rememberTitle(pathname + search, title); // names this page in the Back / Forward bar
  }, [title, pathname, search]);
}

export const Spinner = ({ inline }: { inline?: boolean }) => (
  <span className="spin" style={inline ? { display: 'inline-block', verticalAlign: '-1px' } : undefined} />
);

export function Loading({ label = 'Loading…' }: { label?: string }) {
  // shown only if loading takes a moment, so fast pages don't flash it
  const [show, setShow] = useState(false);
  useEffect(() => {
    const t = setTimeout(() => setShow(true), 150);
    return () => clearTimeout(t);
  }, []);
  return show ? (
    <div className="loading">
      <Spinner /> {label}
    </div>
  ) : null;
}

export function ErrorBox({ error }: { error: unknown }) {
  return <div className="empty err">{error instanceof Error ? error.message : 'Could not load this page.'}</div>;
}

/** Query-state switch: spinner while the first load runs, the error if it failed, else children(data). */
export function Async<T>({
  q,
  children,
}: {
  q: { data: T | undefined; error: unknown; isPending: boolean };
  children: (data: T) => ReactNode;
}) {
  if (q.data !== undefined) return <>{children(q.data)}</>;
  if (q.error) return <ErrorBox error={q.error} />;
  return <Loading />;
}

/** Infinite scroll: loads the next page when this end-of-list marker comes near the viewport (also after rows
 *  leave the list and pull it up), and again after each page while it is still in view. The button is the fallback. */
export function LoadMore({ q }: {
  q: { hasNextPage: boolean; isFetchingNextPage: boolean; isFetchNextPageError: boolean; fetchNextPage: () => Promise<unknown> };
}) {
  const ref = useRef<HTMLDivElement>(null);
  const fetchNext = useRef(q.fetchNextPage);
  fetchNext.current = q.fetchNextPage;
  const { hasNextPage, isFetchingNextPage, isFetchNextPageError: failed } = q;
  useEffect(() => {
    const el = ref.current;
    if (!el || !hasNextPage || isFetchingNextPage || failed) return;  // after an error: the button only
    const io = new IntersectionObserver((es) => {
      if (es.some((e) => e.isIntersecting)) void fetchNext.current();
    }, { rootMargin: '0px 0px 900px 0px' });
    io.observe(el);
    return () => io.disconnect();
  }, [hasNextPage, isFetchingNextPage, failed]);
  if (!hasNextPage) return null;
  return (
    <div ref={ref} className="pager">
      <button className="ghost" disabled={isFetchingNextPage} onClick={() => void fetchNext.current()}>
        {isFetchingNextPage ? 'Loading…' : failed ? 'Retry loading more' : 'Load more'}
      </button>
    </div>
  );
}

export const VerdictBadge = ({ v }: { v: Verdict | null | undefined }) =>
  v ? <span className={`badge v-${v}`}>{v}</span> : null;

export const Score = ({ s, title }: { s: number | null | undefined; title?: string }) =>
  s === null || s === undefined ? null : (
    <span className={`score ${scoreTier(s)}`} title={title}>
      {s}
    </span>
  );

/** Channel avatar: the image if known, else a coloured initial. */
export function Avatar({ src, name, className = 'av' }: { src?: string | null; name?: string | null; className?: string }) {
  return src ? (
    <img className={className} src={src} alt="" loading="lazy" referrerPolicy="no-referrer" />
  ) : (
    <span className={className} style={{ background: avatarColor(name) }}>
      {(name || '?').slice(0, 1).toUpperCase()}
    </span>
  );
}

/** "•" separators between the present items of a meta line. */
export function Dots({ children }: { children: ReactNode[] }) {
  const items = children.filter((c) => c !== null && c !== undefined && c !== false && c !== '');
  return (
    <>
      {items.map((c, i) => (
        <span key={i}>
          {i > 0 && <span className="sep" />}
          {c}
        </span>
      ))}
    </>
  );
}

