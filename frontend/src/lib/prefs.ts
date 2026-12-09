import { createStore, useStore } from './store';

// Small string preferences kept in localStorage (view layout, sort order …), shared live between components.
const prefs = new Map<string, ReturnType<typeof createStore<string>>>();

export function usePref<T extends string>(key: string, fallback: T, allowed?: readonly T[]): [T, (v: T) => void] {
  let store = prefs.get(key);
  if (!store) {
    store = createStore(localStorage.getItem(key) ?? fallback);
    prefs.set(key, store);
  }
  const raw = useStore(store) as T;
  const value = allowed && !allowed.includes(raw) ? fallback : raw;
  const s = store;
  return [value, (v: T) => {
    localStorage.setItem(key, v);
    s.set(v);
  }];
}

export const LAYOUTS = ['list', 'grid3', 'grid5'] as const;
export type Layout = (typeof LAYOUTS)[number];
