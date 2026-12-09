import { createStore } from './store';

export type ToastType = 'info' | 'success' | 'warning' | 'error';

export interface ToastItem {
  id: number;
  message: string;
  title?: string;
  type: ToastType;
  action?: { label: string; fn: () => void };
  leaving?: boolean;
}

export interface ToastOptions {
  type?: ToastType;
  title?: string;
  /** How long it stays; errors default to 10 s, everything else to 4 s. */
  ms?: number;
  action?: { label: string; fn: () => void };
}

export const toasts = createStore<ToastItem[]>([]);
let nextId = 1;

export function dismissToast(id: number) {
  toasts.set((list) => list.map((t) => (t.id === id ? { ...t, leaving: true } : t)));
  setTimeout(() => toasts.set((list) => list.filter((t) => t.id !== id)), 200);
}

/** toast('Saved') · toast('Failed', {type: 'error', title: 'Import'}) */
export function toast(message: string, { type = 'info', title, ms, action }: ToastOptions = {}) {
  const id = nextId++;
  toasts.set((list) => [...list.slice(-4), { id, message, title, type, action }]);
  setTimeout(() => dismissToast(id), ms ?? (type === 'error' ? 10000 : 4000));
  return id;
}
