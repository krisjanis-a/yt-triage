// Query keys, the shared QueryClient and one hook per API read.
import {
  keepPreviousData,
  useInfiniteQuery,
  MutationCache,
  QueryClient,
  useMutation,
  useQuery,
  type UseMutationOptions,
} from '@tanstack/react-query';

import { toast } from '../lib/toast';
import { get } from './client';
import type {
  ChannelDetail,
  ChannelsData,
  CurateResults,
  CurateSummary,
  HistoryData,
  HistoryRows,
  HomeData,
  LibraryPlaylist,
  MiniApp,
  Output,
  OutputRow,
  PendingChange,
  PlaylistsData,
  LearnedProfile,
  ProfileSuggestions,
  ConfigData,
  LlmData,
  RunRow,
  SettingsData,
  Source,
  UsageCall,
  UsageCallDetail,
  UsageStats,
  VideoDetail,
  VideoList,
} from './types';

export const queryClient = new QueryClient({
  defaultOptions: {
    queries: { staleTime: 15_000, refetchOnWindowFocus: true, retry: 1 },
  },
  // every failed mutation shows its error once, unless the mutation opts out with meta.silent
  mutationCache: new MutationCache({
    onError: (err, _vars, _ctx, mutation) => {
      if (!mutation.meta?.silent) toast(err.message, { type: 'error', title: 'Something went wrong' });
    },
  }),
});

/** Queries with meta.manual are not refetched when a background job finishes (the inbox list: it would reorder
 *  cards under the cursor); the user refreshes them from a toast instead. */
export const MANUAL = { manual: true } as const;

export type VideoFilters = {
  verdict: string;
  source: string;
  show: string;  // unwatched (default) | watched | hidden | all
  q: string;
  order: string;
  max_min: number;
  channel: string;
  listen: string;  // '' (any) | yes (fine as audio only)
};

export const keys = {
  state: ['state'] as const,
  home: (period: string, seed: number) => ['home', period, seed] as const,
  videos: (f: VideoFilters) => ['videos', f] as const,
  sources: ['sources'] as const,
  video: (id: string) => ['video', id] as const,
  channels: ['channels'] as const,
  channel: (id: string) => ['channel', id] as const,
  playlists: ['playlists'] as const,
  library: ['library'] as const,
  history: (search: string) => ['history', search] as const,
  apps: ['apps'] as const,
  app: (name: string) => ['app', name] as const,
  outputs: ['outputs'] as const,
  output: (id: number) => ['output', id] as const,
  curateSummary: ['curate', 'summary'] as const,
  curateResults: (search: string) => ['curate', 'results', search] as const,
  curatePending: ['curate', 'pending'] as const,
  curateDone: ['curate', 'done'] as const,
  settings: ['settings'] as const,
  runs: (kind: string) => ['settings', 'runs', kind] as const,
  profileSuggestions: ['settings', 'profile-suggestions'] as const,
  learned: ['settings', 'profile-learned'] as const,
  config: ['settings', 'config'] as const,
  llm: ['settings', 'llm'] as const,
  chats: ['chats'] as const,
  chat: (id: number) => ['chat', id] as const,
  usageStats: (days: number) => ['usage', 'stats', days] as const,
  usageCalls: (search: string) => ['usage', 'calls', search] as const,
  usageCall: (id: number) => ['usage', 'call', id] as const,
};

// Ids of videos that left a list after it was fetched (hidden / marked watched), per list. The server no longer
// counts them, so the next page starts that many rows earlier: offset = loaded rows that still match.
const leftLists = new Map<string, Set<string>>();
export const leftOf = (f: VideoFilters) => {
  const k = JSON.stringify(f);
  let s = leftLists.get(k);
  if (!s) leftLists.set(k, (s = new Set()));
  return s;
};

/** Infinite list (offset paging). A refetch rebuilds every page from the server, where the videos that left are
 *  already gone, so they only shift the offset while they are still in the loaded pages. */
export const useVideos = (f: VideoFilters) =>
  useInfiniteQuery({
    queryKey: keys.videos(f),
    queryFn: ({ pageParam }) => get<VideoList>('/api/videos', { ...f, offset: pageParam }),
    initialPageParam: 0,
    getNextPageParam: (last, all) => {
      if (!last.more) return undefined;
      const left = leftOf(f);
      return all.reduce((n, p) => n + p.rows.filter((r) => !left.has(r.id)).length, 0);
    },
    placeholderData: keepPreviousData,
    meta: MANUAL,
  });

/** Rows of all loaded pages, without repeats (a video can shift into the next page when the list changes). */
export function flatRows<R>(pages: { rows: R[] }[], id: (r: R) => string): R[] {
  const seen = new Set<string>();
  return pages.flatMap((p) => p.rows).filter((r) => !seen.has(id(r)) && !!seen.add(id(r)));
}

/** Home dashboard; seed picks which videos and facts show (see Home.tsx). */
export const useHome = (period: string, seed: number) =>
  useQuery({
    queryKey: keys.home(period, seed),
    queryFn: () => get<HomeData>('/api/home', { period, seed, tz: -new Date().getTimezoneOffset() }),
    placeholderData: keepPreviousData,
  });

export const useSources = () => useQuery({ queryKey: keys.sources, queryFn: () => get<Source[]>('/api/sources') });

export const useVideo = (id: string) =>
  useQuery({ queryKey: keys.video(id), queryFn: () => get<VideoDetail>(`/api/video/${encodeURIComponent(id)}`) });

export const useChannels = () =>
  useQuery({ queryKey: keys.channels, queryFn: () => get<ChannelsData>('/api/channels') });

export const useChannel = (id: string) =>
  useQuery({ queryKey: keys.channel(id), queryFn: () => get<ChannelDetail>(`/api/channels/${encodeURIComponent(id)}`) });

export const usePlaylists = () =>
  useQuery({ queryKey: keys.playlists, queryFn: () => get<PlaylistsData>('/api/playlists') });

/** Your YouTube library's playlists. Read from YouTube (a few seconds), so not refetched after every job. */
export const useLibrary = () =>
  useQuery({
    queryKey: keys.library,
    queryFn: () => get<{ rows: LibraryPlaylist[] }>('/api/playlists/library'),
    staleTime: Infinity,
    retry: false,
    meta: MANUAL,
  });

/** search: the page's query string (without "?"), passed through as-is. The first page carries the timeline,
 *  side panel and stats; later pages (rows_only) just the rows. */
export const useHistory = (search: string) =>
  useInfiniteQuery({
    queryKey: keys.history(search),
    queryFn: ({ pageParam }) =>
      get<HistoryData | HistoryRows>(
        `/api/history?${search}${pageParam ? `${search ? '&' : ''}offset=${pageParam}&rows_only=1` : ''}`,
      ),
    initialPageParam: 0,
    getNextPageParam: (last) =>
      last.more ? last.offset + last.days.reduce((n, d) => n + d.rows.length, 0) : undefined,
    placeholderData: keepPreviousData,
  });

export const useApps = () =>
  useQuery({ queryKey: keys.apps, queryFn: () => get<{ apps: MiniApp[]; total_outputs: number }>('/api/apps') });

export const useMiniApp = (name: string) =>
  useQuery({
    queryKey: keys.app(name),
    queryFn: () =>
      get<{ app: MiniApp; playlists: Source[]; outputs: Pick<OutputRow, 'id' | 'title' | 'created_at'>[] }>(
        `/api/apps/${encodeURIComponent(name)}`,
      ),
  });

export const useOutputs = () => useQuery({ queryKey: keys.outputs, queryFn: () => get<OutputRow[]>('/api/outputs') });

export const useOutput = (id: number) =>
  useQuery({ queryKey: keys.output(id), queryFn: () => get<Output>(`/api/outputs/${id}`) });

export const useCurateSummary = () =>
  useQuery({ queryKey: keys.curateSummary, queryFn: () => get<CurateSummary>('/api/curate/summary') });

export const useCurateResults = (search: string) =>
  useQuery({
    queryKey: keys.curateResults(search),
    queryFn: () => get<CurateResults>(`/api/curate/results${search ? `?${search}` : ''}`),
    placeholderData: keepPreviousData,
  });

export const useCuratePending = () =>
  useQuery({ queryKey: keys.curatePending, queryFn: () => get<PendingChange[]>('/api/curate/pending') });

export const useCurateDone = () =>
  useQuery({ queryKey: keys.curateDone, queryFn: () => get<PendingChange[]>('/api/curate/done') });

export const useSettings = () =>
  useQuery({ queryKey: keys.settings, queryFn: () => get<SettingsData>('/api/settings') });

export const useConfig = () =>
  useQuery({ queryKey: keys.config, queryFn: () => get<ConfigData>('/api/settings/config') });

/** Provider choices and their models; listing hits the providers, so it is cached on the server and kept 5 min here. */
export const useLlm = () =>
  useQuery({ queryKey: keys.llm, queryFn: () => get<LlmData>('/api/settings/llm'), staleTime: 300_000 });

export const useProfileSuggestions = () =>
  useQuery({ queryKey: keys.profileSuggestions,
    queryFn: () => get<ProfileSuggestions>('/api/settings/profile/suggestions') });

export const useLearnedProfile = () =>
  useQuery({ queryKey: keys.learned, queryFn: () => get<LearnedProfile>('/api/settings/profile/learned') });

export const useRuns = (kind: string) =>
  useQuery({
    queryKey: keys.runs(kind),
    queryFn: () => get<{ runs: RunRow[]; kinds: string[] }>('/api/settings/runs', kind ? { kind } : {}),
    placeholderData: keepPreviousData,
  });

export const useUsageStats = (days: number) =>
  useQuery({
    queryKey: keys.usageStats(days),
    queryFn: () => get<UsageStats>('/api/usage/stats', { days }),
    placeholderData: keepPreviousData,
  });

/** search: the log filters as a query string (without "?"); pages are fetched with before=<last id>. */
export const useUsageCalls = (search: string) =>
  useInfiniteQuery({
    queryKey: keys.usageCalls(search),
    queryFn: ({ pageParam }) =>
      get<{ calls: UsageCall[]; more: boolean }>(
        `/api/usage/calls?${search}${pageParam ? `${search ? '&' : ''}before=${pageParam}` : ''}`,
      ),
    initialPageParam: 0,
    getNextPageParam: (last) => (last.more ? last.calls[last.calls.length - 1].id : undefined),
    placeholderData: keepPreviousData,
  });

export const useUsageCall = (id: number) =>
  useQuery({ queryKey: keys.usageCall(id), queryFn: () => get<UsageCallDetail>(`/api/usage/calls/${id}`) });

/** useMutation with the shared error toast; pass `invalidate` to refetch those keys after success. */
export function useAction<TData, TVars = void>(
  fn: (vars: TVars) => Promise<TData>,
  opts: Omit<UseMutationOptions<TData, Error, TVars>, 'mutationFn'> & { invalidate?: readonly (readonly unknown[])[] } = {},
) {
  const { invalidate, onSuccess, ...rest } = opts;
  return useMutation<TData, Error, TVars>({
    mutationFn: fn,
    ...rest,
    onSuccess: async (data, vars, ctx, mctx) => {
      await onSuccess?.(data, vars, ctx, mctx);
      invalidate?.forEach((k) => void queryClient.invalidateQueries({ queryKey: k }));
    },
  });
}
