import { createStore } from './store';

export interface DialogOptions {
  title: string;
  message?: string;
  ok?: string;
  cancel?: string;
  /** Red confirm button; focus starts on Cancel so Enter never confirms a destructive action. */
  danger?: boolean;
}

/** '' = dismissed with Esc. */
export type DialogChoice = 'ok' | 'cancel' | '';

interface Pending extends DialogOptions {
  resolve: (v: DialogChoice) => void;
}

export const dialogs = createStore<Pending | null>(null);

/** Resolves 'ok', 'cancel' or '' (Esc) — for when Cancel is a real choice, not just "back out". */
export function choose(opts: DialogOptions): Promise<DialogChoice> {
  dialogs.get()?.resolve('');
  return new Promise((resolve) => dialogs.set({ ...opts, resolve }));
}

/** if (!(await confirm({title, message, ok: 'Delete', danger: true}))) return; */
export async function confirm(opts: DialogOptions): Promise<boolean> {
  return (await choose(opts)) === 'ok';
}
