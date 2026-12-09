// Small presentational pieces used across pages.
import { useEffect, useState, type ReactNode } from 'react';

import type { Verdict } from '../api/types';
import { avatarColor, scoreTier } from '../lib/format';

export function useTitle(title: string | undefined) {
  useEffect(() => {
    document.title = title ? `${title} · yt-triage` : 'yt-triage';
  }, [title]);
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
