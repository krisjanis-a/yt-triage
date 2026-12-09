import { useEffect } from 'react';

import { createStore, useStore } from './store';

// Thumbnails on/off (on unless switched off); pages show images only when on. Kept as a body class so the
// existing CSS (body.thumbs …) keeps working.
const thumbs = createStore(localStorage.getItem('thumbs') !== '');

export function useThumbs(): [boolean, (on: boolean) => void] {
  const on = useStore(thumbs);
  useEffect(() => {
    document.body.classList.toggle('thumbs', on);
  }, [on]);
  return [
    on,
    (v: boolean) => {
      localStorage.setItem('thumbs', v ? '1' : '');
      thumbs.set(v);
    },
  ];
}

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
