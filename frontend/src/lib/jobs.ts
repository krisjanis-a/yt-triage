// Background jobs: fast polling while something runs, a toast when a job finishes, and fresh data afterwards.
import { useEffect, useRef } from 'react';

import { useQuery } from '@tanstack/react-query';

import { get } from '../api/client';
import { queryClient, keys } from '../api/queries';
import type { AppState, Job } from '../api/types';
import { createStore } from './store';
import { toast } from './toast';

const PAGE_LOADED = Date.now() / 1000;
const fastUntil = createStore(0);

/** Call after starting a job: shows it right away and polls fast until it ends. */
export function kick() {
  fastUntil.set(Date.now() + 6000);
  void queryClient.invalidateQueries({ queryKey: keys.state });
}

/** Listeners for "a job just finished" (pages that react to a specific job, e.g. the mini-app page). */
const finishListeners = new Set<(job: Job) => void>();
export function onJobFinished(fn: (job: Job) => void) {
  finishListeners.add(fn);
  return () => void finishListeners.delete(fn);
}

/** Pages with a manual-refresh list register what to do when jobs change data under them. */
const manualRefresh = createStore<(() => void) | null>(null);
export function useManualRefreshPrompt(fn: () => void) {
  useEffect(() => {
    manualRefresh.set(() => fn);
    return () => manualRefresh.set(null);
  }, [fn]);
}

/** App state with job-aware polling: 2 s while a job runs (or just after kick()), otherwise 8 s. */
export function useLiveState() {
  return useQuery({
    queryKey: keys.state,
    queryFn: () => get<AppState>('/api/state'),
    staleTime: 0,
    refetchInterval: (q) =>
      q.state.data?.jobs.some((j) => j.state === 'running') || Date.now() < fastUntil.get() ? 2000 : 8000,
  });
}

/** Mounted once in the layout: compares each poll with the previous one and reacts to finished jobs. */
export function useJobWatcher() {
  const { data } = useLiveState();
  const seen = useRef<Record<string, string> | null>(null);

  useEffect(() => {
    if (!data) return;
    const prev = seen.current;
    seen.current = Object.fromEntries(data.jobs.map((j) => [j.key + j.started, j.state]));
    if (!prev) return;
    const finished = data.jobs.filter((j) => {
      if (j.state === 'running') return false;
      const k = j.key + j.started;
      // finished since the last poll: either we saw it running, or it started and ended between two polls
      return prev[k] === 'running' || (!(k in prev) && (j.finished ?? 0) > PAGE_LOADED);
    });
    if (!finished.length) return;
    for (const j of finished) {
      toast(j.error || j.summary || 'Done', {
        title: j.label + (j.state === 'error' ? ' failed' : j.state === 'warning' ? ': needs attention' : ' finished'),
        type: j.state === 'error' ? 'error' : j.state === 'warning' ? 'warning' : 'success',
      });
      finishListeners.forEach((f) => f(j));
    }
    // jobs change data anywhere: refetch what is on screen, except lists that refresh on request
    void queryClient.invalidateQueries({ predicate: (q) => q.queryKey[0] !== 'state' && !q.meta?.manual });
    const refresh = manualRefresh.get();
    if (refresh) {
      void queryClient.invalidateQueries({ predicate: (q) => !!q.meta?.manual, refetchType: 'none' });
      toast('New or re-triaged videos', { ms: 15000, action: { label: 'Show', fn: refresh } });
    }
  }, [data]);
}
