import { useState } from 'react';
import { Link } from 'react-router';

import { post } from '../api/client';
import { keys, useAction, useSettings } from '../api/queries';
import type { SettingsData } from '../api/types';
import { Async, useTitle } from '../components/ui';
import { confirm } from '../lib/dialog';
import { localtime } from '../lib/format';
import { kick } from '../lib/jobs';
import { toast } from '../lib/toast';

export function SettingsPage() {
  useTitle('Settings');
  const q = useSettings();
  return <Async q={q}>{(d) => <SettingsView d={d} />}</Async>;
}

function SettingsView({ d }: { d: SettingsData }) {
  const [profile, setProfile] = useState(d.profile);
  const save = useAction(() => post('/api/settings/profile', { profile }), {
    onSuccess: () => toast('Profile saved', { type: 'success' }),
    invalidate: [keys.settings],
  });
  const retriage = async () => {
    if (!(await confirm({ title: 'Re-triage all unwatched videos?', ok: 'Re-triage',
      message: 'Clears AI verdicts on unwatched videos (your 👍/👎 stay) and triages them again. Costs about 1 LLM call per 15 videos.' }))) return;
    try {
      const r = await post<{ cleared: number; started: boolean }>('/api/retriage', { start: true });
      kick();
      toast(`Cleared ${r.cleared} verdicts; triage started.`, { type: 'success' });
    } catch (e) {
      toast((e as Error).message, { type: 'error' });
    }
  };
  const dirty = profile !== d.profile;
  return (
    <>
      <div className="card">
        <strong>Interest profile</strong>
        <p className="muted small">
          The triage model reads this for every batch. Be concrete about what deserves "watch", what a summary covers, and what
          to skip. Your 👍/👎 feedback is added automatically.
        </p>
        <textarea rows={18} value={profile} onChange={(e) => setProfile(e.target.value)} />
        <p className="bar">
          <button className="primary" disabled={!dirty || save.isPending} onClick={() => save.mutate()}>
            {save.isPending ? 'Saving…' : dirty ? 'Save profile' : 'Saved'}
          </button>
          <button onClick={() => void retriage()}
            title="Clears model verdicts on unwatched videos (keeps manual ones) and triages again">
            Re-triage unwatched with new profile
          </button>
        </p>
      </div>
      <div className="card">
        <strong>Status</strong>
        <table className="list small"><tbody>
          <tr><td>YouTube API key</td><td>{d.has_api_key ? <span className="ok">set</span>
            : <span className="muted">not set: no comments, slower metadata via yt-dlp</span>}</td></tr>
          <tr><td>Cookies file</td><td>{d.has_cookies ? <span className="ok">found</span>
            : <span className="muted">none: Watch Later / private playlists unavailable</span>} <code>{d.cookies_file}</code></td></tr>
          <tr><td>LLM</td><td>{d.llm.provider} · triage {d.llm.triage_model} ({d.llm.triage_effort}) · summaries {d.llm.summary_model}</td></tr>
          <tr><td>Polling</td><td>every {d.poll_interval_minutes} min · auto-triage {d.auto_triage ? 'on' : 'off'}</td></tr>
        </tbody></table>
        <p className="muted small">Change these in <code>config.toml</code> and <code>.env</code>.</p>
      </div>
      <div className="card">
        <strong>AI usage</strong>
        <p className="muted small">Tokens, estimated costs and the log of every LLM call: prompt, response, model and where it came from.</p>
        <Link to="/settings/usage">Open AI usage →</Link>
      </div>
      <div className="card">
        <strong>Recent runs</strong>
        <table className="list small"><tbody>
          {d.runs.map((r, i) => (
            <tr key={i}>
              <td>{r.kind}</td>
              <td className="muted">{localtime(r.started)}</td>
              <td>{r.ok ? <span className="ok">ok</span> : r.ok === null ? 'running' : <span className="err">failed</span>}</td>
              <td style={{ overflowWrap: 'anywhere' }}>{r.error || r.detail}</td>
            </tr>
          ))}
        </tbody></table>
      </div>
    </>
  );
}

export function NotFoundPage() {
  useTitle('Not found');
  return <div className="empty">This page doesn't exist. <Link to="/">Back to Videos</Link></div>;
}
