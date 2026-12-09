// Help content from /api/help (yttriage/help/*.md): fetched once, filtered here per page and per search.
import { useQuery } from '@tanstack/react-query';

import { get } from '../api/client';

export type HelpEntry = { id: string; question: string; text: string; html: string; pages: string[] };
export type HelpTopic = { slug: string; title: string; intro: string; entries: HelpEntry[] };
export type HelpData = { topics: HelpTopic[] };

export function useHelp() {
  return useQuery({ queryKey: ['help'], queryFn: () => get<HelpData>('/api/help'), staleTime: Infinity });
}

/** Same rule as helpdocs.matches: "/x/" covers every path under /x/, anything else must match exactly. */
export function matches(pattern: string, path: string): boolean {
  return pattern.endsWith('/') && pattern !== '/' ? path.startsWith(pattern) : path === pattern;
}

export function entriesFor(data: HelpData | undefined, path: string): HelpEntry[] {
  const p = path !== '/' && path.endsWith('/') ? path.slice(0, -1) : path;
  return (data?.topics ?? []).flatMap((t) => t.entries).filter((e) => e.pages.some((x) => matches(x, p)));
}

/** Every word of the query must appear in the question or the text. */
export function searchEntries(data: HelpData | undefined, query: string): HelpEntry[] {
  const words = query.toLowerCase().split(/\s+/).filter(Boolean);
  if (!words.length) return [];
  return (data?.topics ?? []).flatMap((t) => t.entries).filter((e) => {
    const hay = `${e.question}\n${e.text}`.toLowerCase();
    return words.every((w) => hay.includes(w));
  });
}
