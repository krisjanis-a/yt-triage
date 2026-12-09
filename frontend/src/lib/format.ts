// Display formatting shared by all pages (same output as the old Jinja filters).

const pad = (n: number) => String(n).padStart(2, '0');

function parse(iso: string | null | undefined): Date | null {
  if (!iso) return null;
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? null : d;
}

/** 3725 -> "1:02:05", 125 -> "2:05"; '' for empty. */
export function dur(s: number | null | undefined): string {
  if (!s) return '';
  const t = Math.floor(s);
  const h = Math.floor(t / 3600), m = Math.floor((t % 3600) / 60), sec = t % 60;
  return h ? `${h}:${pad(m)}:${pad(sec)}` : `${m}:${pad(sec)}`;
}

/** "08.12 14:05" (local time). */
export function localtime(iso: string | null | undefined): string {
  const d = parse(iso);
  return d ? `${pad(d.getDate())}.${pad(d.getMonth() + 1)} ${pad(d.getHours())}:${pad(d.getMinutes())}` : iso ?? '';
}

/** "08.12.2026 14:05" (local time). */
export function localdate(iso: string | null | undefined): string {
  const d = parse(iso);
  return d
    ? `${pad(d.getDate())}.${pad(d.getMonth() + 1)}.${d.getFullYear()} ${pad(d.getHours())}:${pad(d.getMinutes())}`
    : iso ?? '';
}

/** "3 weeks ago", "today". */
export function ago(iso: string | null | undefined): string {
  const d = parse(iso);
  if (!d) return (iso ?? '').slice(0, 10);
  const days = (Date.now() - d.getTime()) / 86400000;
  for (const [n, unit] of [[365, 'year'], [30, 'month'], [7, 'week'], [1, 'day']] as const) {
    if (days >= n) {
      const k = Math.floor(days / n);
      return `${k} ${unit}${k > 1 ? 's' : ''} ago`;
    }
  }
  return 'today';
}

/** Seconds since a unix time, as "42s" / "3m 5s". */
export function since(t: number, until?: number | null): string {
  const s = Math.max(0, Math.round((until ?? Date.now() / 1000) - t));
  return s < 60 ? `${s}s` : `${Math.floor(s / 60)}m ${s % 60}s`;
}

/** Relative "just now" / "5 min ago" / "2 h ago" for unix times. */
export function agoUnix(t: number): string {
  const s = Math.max(0, Math.round(Date.now() / 1000 - t));
  return s < 60 ? 'just now' : s < 3600 ? `${Math.floor(s / 60)} min ago` : `${Math.floor(s / 3600)} h ago`;
}

export const num = (n: number | null | undefined) => (n ?? 0).toLocaleString('en-US');
export const plural = (n: number, word: string, many = `${word}s`) => (n === 1 ? word : many);

/** Placeholder avatar colour derived from a name (same formula as before). */
export const avatarColor = (name: string | null | undefined) => `hsl(${((name || '?').length * 47) % 360} 45% 45%)`;

export const scoreTier = (s: number | null) => (s === null ? 'lo' : s >= 70 ? 'hi' : s >= 40 ? 'mid' : 'lo');

export const ytThumb = (id: string, q: 'mqdefault' | 'hqdefault' = 'mqdefault') => `https://i.ytimg.com/vi/${id}/${q}.jpg`;
