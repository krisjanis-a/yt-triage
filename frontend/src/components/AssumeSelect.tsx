import { useState } from 'react';
import { post } from '../api/client';
import { keys, queryClient } from '../api/queries';
import type { AssumeInfo, AssumeMode } from '../api/types';
import { num } from '../lib/format';
import { toast } from '../lib/toast';

const LABELS: Record<AssumeMode, string> = {
  full: '100%',
  config: 'config.toml',
  average: 'Average',
  median: 'Median',
};

/** What a watch without a known percent counts as in watch time. One app setting, shown on Settings and History;
 *  computed per request, so a switch applies at once. */
export function AssumeSelect({ a }: { a: AssumeInfo }) {
  const [busy, setBusy] = useState(false);
  const change = async (mode: AssumeMode) => {
    setBusy(true);
    try {
      await post('/api/settings/watch-assume', { mode });
      await Promise.all([queryClient.invalidateQueries({ queryKey: keys.settings }),
                         queryClient.invalidateQueries({ queryKey: ['history'] })]);
    } catch (e) {
      toast((e as Error).message, { type: 'error', title: 'Not saved' });
    } finally {
      setBusy(false);
    }
  };
  const label = (m: AssumeMode) =>
    m === 'config' ? `config.toml (${a.config_pct}%)` : m === a.mode && m !== 'full' ? `${LABELS[m]} (${a.pct}%)` : LABELS[m];
  const fallback = (a.mode === 'average' || a.mode === 'median') && !a.n;
  return (
    <label className="assume-select"
      title={'What a watch without a known percent (yours or YouTube\'s progress bar) counts as. '
        + `Average/median use the ${num(a.n)} known percents${fallback ? ' (none yet, so 100% is used)' : ''}.`}>
      <span className="muted small">Unknown counts as</span>
      <select value={a.mode} disabled={busy} onChange={(e) => void change(e.target.value as AssumeMode)}>
        {(Object.keys(LABELS) as AssumeMode[]).map((m) => <option key={m} value={m}>{label(m)}</option>)}
      </select>
    </label>
  );
}
