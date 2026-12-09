// Settings: a read-only dashboard (stats, activity, job health) with one summary card per section.
// Editing happens on dedicated pages: /settings/profile, /settings/usage, /settings/runs.
import { useEffect, useMemo, useState, type ReactNode } from 'react';
import { Link } from 'react-router';

import { post } from '../api/client';
import { keys, useAction, useRuns, useSettings } from '../api/queries';
import type { RunRow, SettingsData, SettingsOverview } from '../api/types';
import { Async, useTitle } from '../components/ui';
import { confirm } from '../lib/dialog';
import { ago, localdate, localtime, num } from '../lib/format';
import { kick } from '../lib/jobs';
import { toast } from '../lib/toast';
import '../styles/settings.css';

const usd = (c: number) => (c === 0 ? '$0' : c < 0.01 ? `$${c.toFixed(4)}` : `$${c.toFixed(2)}`);
const pct = (n: number, of: number) => (of ? Math.round((n / of) * 100) : 0);
const tok = (n: number) => (n >= 1e6 ? `${(n / 1e6).toFixed(1)}M` : n >= 1e3 ? `${(n / 1e3).toFixed(1)}k` : String(n));

/** Short human labels for run kinds. */
const KIND: Record<string, string> = {
  cycle: 'Subscription check', triage: 'Triage', import: 'Playlist import', history: 'History sync',
  history_embed: 'History embeddings', subsync: 'Subscription sync', apply: 'YouTube changes', curate: 'Curate filter',
  app: 'App run',
};
const kindLabel = (k: string) => KIND[k] ?? k;

function runDuration(r: RunRow): string {
  if (!r.finished) return '';
  const s = Math.max(0, (new Date(r.finished).getTime() - new Date(r.started).getTime()) / 1000);
  return s < 60 ? `${Math.round(s)} s` : `${Math.floor(s / 60)} m ${Math.round(s % 60)} s`;
}

/** "{'a': 1, 'b': {'c': 2}}" (Python repr from the runner) -> "a 1 · c 2". */
function runDetail(r: RunRow): string {
  if (r.error) return r.error;
  const d = r.detail ?? '';
  const pairs = [...d.matchAll(/'(\w+)':\s*('?[^,{}']*'?)/g)].map(([, k, v]) => `${k.replace(/_/g, ' ')} ${v.replace(/'/g, '')}`);
  return pairs.length ? pairs.join(' · ') : d;
}

const RunStatus = ({ r }: { r: RunRow }) =>
  r.ok ? <span className="st ok">ok</span> : r.ok === null ? <span className="st run">running</span> : <span className="st bad">failed</span>;

// ───────────────────────── overview ─────────────────────────

export function SettingsPage() {
  useTitle('Settings');
  const q = useSettings();
  return <Async q={q}>{(d) => <Overview d={d} />}</Async>;
}

function Overview({ d }: { d: SettingsData }) {
  const o = d.overview;
  return (
    <div className="p-settings">
      <div className="page-h">
        <h1>Settings</h1>
        <span className="sub">Your library, triage and AI at a glance. Open a section to change it.</span>
      </div>

      <Kpis o={o} />

      <div className="dash-row">
        <VerdictPanel o={o} />
        <ActivityPanel o={o} />
        <HealthPanel o={o} />
      </div>

      <h2 className="dash-h">Sections</h2>
      <div className="sect-grid">
        <ProfileCard profile={d.profile} />
        <UsageCard o={o} llm={d.llm} />
        <ConnectionsCard d={d} />
        <RunsCard runs={d.runs} />
      </div>
    </div>
  );
}

function Kpis({ o }: { o: SettingsOverview }) {
  const open = Object.values(o.open).reduce((a, b) => a + (b ?? 0), 0);
  const untriaged = o.open.untriaged ?? 0;
  return (
    <div className="kpis">
      <Kpi label="Open queue" value={num(open)} ring={pct(open - untriaged, open)} ringTitle="triaged"
        sub={untriaged ? <><b className="warn">{num(untriaged)}</b> waiting for triage</> : 'all triaged'} />
      <Kpi label="Worth watching" value={num(o.open.watch ?? 0)} tone="watch" icon="▶"
        sub={<>{pct(o.open.watch ?? 0, open)}% of the open queue</>} />
      <Kpi label="Channels" value={num(o.channels)} ring={pct(o.rated_channels, o.channels)} ringTitle="rated"
        sub={<>{num(o.rated_channels)} rated · {num(o.playlists)} playlists</>} />
      <Kpi label="Watched" value={num(o.history)} tone="accent" icon="◷"
        sub={<><b className="up">+{num(o.history_7d)}</b> in the last 7 days</>} />
      <Kpi label="AI spend · 30 days" value={usd(o.ai.d30.cost)} tone="summary" icon="$"
        sub={<>{num(o.ai.d30.calls)} calls · today {usd(o.ai.today.cost)}</>} />
      <Kpi label="YouTube changes" value={num(o.changes_done)} tone="brand" icon="✓"
        sub={o.changes_open ? <><b className="warn">{num(o.changes_open)}</b> waiting for approval</> : 'none waiting'} />
    </div>
  );
}

function Kpi({ label, value, sub, ring, ringTitle, tone, icon }: {
  label: string; value: string; sub: ReactNode; ring?: number; ringTitle?: string; tone?: string; icon?: string;
}) {
  return (
    <div className="kpi">
      {ring !== undefined ? <Ring value={ring} title={ringTitle} /> : <span className={`kpi-ico t-${tone}`}>{icon}</span>}
      <div className="kpi-body">
        <div className="kpi-label">{label}</div>
        <div className="kpi-value">{value}</div>
        <div className="kpi-sub">{sub}</div>
      </div>
    </div>
  );
}

function Ring({ value, title }: { value: number; title?: string }) {
  const r = 22, c = 2 * Math.PI * r;
  return (
    <svg className="ring" viewBox="0 0 56 56" role="img" aria-label={`${value}% ${title ?? ''}`}>
      <circle cx="28" cy="28" r={r} className="ring-bg" />
      <circle cx="28" cy="28" r={r} className="ring-fg" strokeDasharray={`${(value / 100) * c} ${c}`} />
      <text x="28" y="27" className="ring-n">{value}%</text>
      <text x="28" y="38" className="ring-t">{title}</text>
    </svg>
  );
}

// ── open queue donut ──

const VERDICTS = [
  { k: 'watch', label: 'Watch', color: 'var(--watch)' },
  { k: 'summary', label: 'Summary', color: 'var(--summary)' },
  { k: 'skip', label: 'Skip', color: 'var(--skip)' },
  { k: 'untriaged', label: 'Not triaged', color: 'var(--accent)' },
] as const;

function VerdictPanel({ o }: { o: SettingsOverview }) {
  const parts = VERDICTS.map((v) => ({ ...v, n: o.open[v.k] ?? 0 })).filter((v) => v.n > 0);
  const total = parts.reduce((a, p) => a + p.n, 0);
  const [hover, setHover] = useState<string | null>(null);
  const r = 46, c = 2 * Math.PI * r, gap = parts.length > 1 ? 3 : 0;
  let off = 0;
  const shown = parts.find((p) => p.k === hover);
  const byRule = o.triaged_by.rule ?? 0, byModel = o.triaged_by.model ?? 0, byYou = (o.triaged_by.user ?? 0) + (o.triaged_by.mcp ?? 0);
  return (
    <section className="panel-card">
      <header><h3>Open queue by verdict</h3><Link to="/" className="small">Feed →</Link></header>
      <div className="donut-wrap">
        <svg className="donut" viewBox="0 0 120 120" role="img" aria-label="Open videos by verdict">
          <circle cx="60" cy="60" r={r} className="donut-bg" />
          {parts.map((p) => {
            const len = (p.n / total) * c;
            const seg = (
              <circle key={p.k} cx="60" cy="60" r={r} stroke={p.color}
                className={`donut-seg${hover && hover !== p.k ? ' dim' : ''}`}
                strokeDasharray={`${Math.max(0, len - gap)} ${c}`} strokeDashoffset={-off}
                onMouseEnter={() => setHover(p.k)} onMouseLeave={() => setHover(null)}>
                <title>{`${p.label}: ${num(p.n)} (${pct(p.n, total)}%)`}</title>
              </circle>
            );
            off += len;
            return seg;
          })}
          <text x="60" y="58" className="donut-n">{shown ? `${pct(shown.n, total)}%` : num(total)}</text>
          <text x="60" y="74" className="donut-t">{shown ? shown.label : 'open videos'}</text>
        </svg>
        <ul className="legend">
          {parts.map((p) => (
            <li key={p.k} className={hover === p.k ? 'on' : ''} onMouseEnter={() => setHover(p.k)} onMouseLeave={() => setHover(null)}>
              <Link to={`/?verdict=${p.k}`}>
                <span className="sw" style={{ background: p.color }} />
                <span className="lg-l">{p.label}</span>
                <span className="lg-n">{num(p.n)}</span>
                <span className="lg-p">{pct(p.n, total)}%</span>
              </Link>
            </li>
          ))}
        </ul>
      </div>
      <p className="panel-foot">
        Decided by: AI {num(byModel)} · channel rule {num(byRule)}{byYou ? ` · you ${num(byYou)}` : ''}
      </p>
    </section>
  );
}

// ── 30-day activity bars ──

const SERIES = {
  viewed: { label: 'Watched', unit: (n: number) => `${num(n)} videos watched`, fmt: num },
  triaged: { label: 'Triaged', unit: (n: number) => `${num(n)} videos triaged`, fmt: num },
  cost: { label: 'AI cost', unit: (n: number) => `${usd(n)} AI cost`, fmt: usd },
} as const;
type SeriesKey = keyof typeof SERIES;

function ActivityPanel({ o }: { o: SettingsOverview }) {
  const [s, setS] = useState<SeriesKey>('viewed');
  const [hover, setHover] = useState<number | null>(null);
  const vals = o.daily.map((d) => d[s]);
  const max = Math.max(...vals, s === 'cost' ? 0.01 : 1);
  const total = vals.reduce((a, b) => a + b, 0);
  const avg = total / (vals.length || 1);
  const peakI = vals.indexOf(Math.max(...vals));
  const W = 600, H = 170, padB = 18, padT = 18, n = vals.length, bw = W / n;
  const y = (v: number) => H - padB - (v / max) * (H - padB - padT);
  const hv = hover !== null ? o.daily[hover] : null;
  const label = (day: string) => { const [, m, dd] = day.split('-'); return `${dd}.${m}`; };
  return (
    <section className="panel-card">
      <header>
        <h3>Activity · last 30 days</h3>
        <span className="spacer" />
        <div className="seg small">
          {(Object.keys(SERIES) as SeriesKey[]).map((k) => (
            <button key={k} className={k === s ? 'primary' : ''} onClick={() => setS(k)}>{SERIES[k].label}</button>
          ))}
        </div>
      </header>
      <div className="act-stats">
        <div><span className="muted small">Total</span><b>{SERIES[s].fmt(total)}</b></div>
        <div><span className="muted small">Daily average</span><b>{s === 'cost' ? usd(avg) : avg.toFixed(1)}</b></div>
        <div><span className="muted small">Peak</span><b>{SERIES[s].fmt(vals[peakI] ?? 0)}</b>
          {vals[peakI] ? <span className="muted small"> on {label(o.daily[peakI].day)}</span> : null}</div>
      </div>
      <div className="bars-wrap" onMouseLeave={() => setHover(null)}>
        <svg className="bars" viewBox={`0 0 ${W} ${H}`} preserveAspectRatio="none" role="img"
          aria-label={`${SERIES[s].label} per day, last 30 days`}>
          {[0.5, 1].map((f) => <line key={f} x1="0" x2={W} y1={y(max * f)} y2={y(max * f)} className="grid" />)}
          <line x1="0" x2={W} y1={H - padB} y2={H - padB} className="axis" />
          {avg > 0 && <line x1="0" x2={W} y1={y(avg)} y2={y(avg)} className="avg" />}
          {o.daily.map((d, i) => {
            const v = d[s], top = y(v), h = H - padB - top;
            return (
              <g key={d.day} onMouseEnter={() => setHover(i)}>
                <rect x={i * bw} y={padT} width={bw} height={H - padT} className="hit" />
                {v > 0 && (
                  <path className={`bar${hover === i ? ' on' : ''}${hover !== null && hover !== i ? ' dim' : ''}`}
                    d={roundedTop(i * bw + 2, top, bw - 4, Math.max(h, 2), 3)} />
                )}
              </g>
            );
          })}
        </svg>
        <div className="bars-x">
          {o.daily.map((d, i) => <span key={d.day}>{i % 5 === 4 || i === n - 1 ? label(d.day) : ''}</span>)}
        </div>
        {hv && hover !== null && (
          <div className="tip" style={{ left: `${((hover + 0.5) / n) * 100}%` }}>
            <b>{localdateOnly(hv.day)}</b>
            {(Object.keys(SERIES) as SeriesKey[]).map((k) => (
              <div key={k} className={k === s ? '' : 'muted'}>{SERIES[k].unit(hv[k])}</div>
            ))}
          </div>
        )}
      </div>
    </section>
  );
}

const localdateOnly = (day: string) =>
  new Date(`${day}T12:00:00`).toLocaleDateString('en-GB', { weekday: 'short', day: 'numeric', month: 'short' });

function roundedTop(x: number, y: number, w: number, h: number, r: number) {
  const rr = Math.min(r, w / 2, h);
  return `M${x},${y + h}V${y + rr}Q${x},${y} ${x + rr},${y}H${x + w - rr}Q${x + w},${y} ${x + w},${y + rr}V${y + h}Z`;
}

// ── job health ──

function HealthPanel({ o }: { o: SettingsOverview }) {
  const failedNow = o.last_runs.filter((r) => r.ok === 0);
  return (
    <section className="panel-card">
      <header><h3>Jobs &amp; alerts</h3><Link to="/settings/runs" className="small">All runs →</Link></header>
      {failedNow.length ? (
        <div className="alert bad">
          <b>⚠ {failedNow.length} job{failedNow.length > 1 ? 's' : ''} failing</b>
          <span>Last run failed: {failedNow.map((r) => kindLabel(r.kind)).join(', ')}</span>
        </div>
      ) : o.failed_24h ? (
        <div className="alert warn">
          <b>✓ All jobs OK on their last run</b>
          <span>{num(o.failed_24h)} failed run{o.failed_24h === 1 ? '' : 's'} earlier in the last 24 h</span>
        </div>
      ) : (
        <div className="alert good"><b>✓ All jobs healthy</b><span>No failures in the last 24 h</span></div>
      )}
      <ul className="jobs">
        {o.last_runs.slice(0, 7).map((r) => (
          <li key={r.id} title={runDetail(r)}>
            <span className={`dot ${r.ok ? 'ok' : r.ok === null ? 'run' : 'bad'}`} />
            <span className="j-k">{kindLabel(r.kind)}</span>
            <span className="j-t muted">{ago(r.started) === 'today' ? localtime(r.started).slice(6) : ago(r.started)}</span>
          </li>
        ))}
      </ul>
    </section>
  );
}

// ── section cards ──

/** "## Watch" headings with their bullet counts, for the profile outline. */
function outline(profile: string) {
  const out: { title: string; items: string[] }[] = [];
  for (const line of profile.split('\n')) {
    const h = line.match(/^#{2,3}\s+(.*)/);
    if (h) out.push({ title: h[1].trim(), items: [] });
    else if (out.length && /^\s*[-*]\s+\S/.test(line)) out[out.length - 1].items.push(line.replace(/^\s*[-*]\s+/, ''));
  }
  return out;
}

const toneOf = (title: string) =>
  /skip/i.test(title) ? 'skip' : /summar/i.test(title) ? 'summary' : /watch/i.test(title) ? 'watch' : 'accent';

function SectCard({ title, to, cta, children }: { title: string; to?: string; cta?: string; children: ReactNode }) {
  return (
    <section className="sect">
      <header>
        <h3>{title}</h3>
        {to && <Link to={to} className="btn sect-cta">{cta ?? 'Open'} →</Link>}
      </header>
      {children}
    </section>
  );
}

function ProfileCard({ profile }: { profile: string }) {
  const sections = outline(profile);
  const words = profile.trim() ? profile.trim().split(/\s+/).length : 0;
  const rules = sections.reduce((a, s) => a + s.items.length, 0);
  return (
    <SectCard title="Interest profile" to="/settings/profile" cta="Edit">
      <p className="muted small">What the triage AI reads before deciding watch, summary or skip.</p>
      <div className="mini-stats">
        <div><b>{sections.length}</b><span>sections</span></div>
        <div><b>{rules}</b><span>rules</span></div>
        <div><b>{num(words)}</b><span>words</span></div>
      </div>
      {sections.length ? (
        <ul className="outline">
          {sections.map((s, i) => (
            <li key={i}>
              <span className={`sw t-${toneOf(s.title)}`} />
              <span className="o-t">{s.title}</span>
              <span className="o-x muted">{s.items[0] ?? ''}</span>
              <span className="o-n">{s.items.length}</span>
            </li>
          ))}
        </ul>
      ) : <p className="muted small">No <code>##</code> sections yet.</p>}
    </SectCard>
  );
}

function UsageCard({ o, llm }: { o: SettingsOverview; llm: SettingsData['llm'] }) {
  const t = o.ai.d30;
  const max = Math.max(...o.daily.map((d) => d.cost), 0.0001);
  const pts = o.daily.map((d, i) => `${(i / (o.daily.length - 1)) * 100},${30 - (d.cost / max) * 28}`).join(' ');
  return (
    <SectCard title="AI usage" to="/settings/usage" cta="Open">
      <p className="muted small">Tokens, estimated cost and the log of every LLM call.</p>
      <div className="mini-stats">
        <div><b>{usd(t.cost)}</b><span>30 days</span></div>
        <div><b>{num(t.calls)}</b><span>calls{t.errors ? ` · ${t.errors} failed` : ''}</span></div>
        <div><b>{tok(t.input_tokens + t.cache_read_tokens + t.cache_write_tokens + t.output_tokens)}</b><span>tokens</span></div>
      </div>
      <svg className="spark" viewBox="0 0 100 32" preserveAspectRatio="none" aria-label="Daily AI cost, last 30 days">
        <polyline points={`0,32 ${pts} 100,32`} className="spark-a" />
        <polyline points={pts} className="spark-l" />
      </svg>
      <p className="muted small">
        {llm.provider} · triage <code>{llm.triage_model}</code> · summaries <code>{llm.summary_model}</code> · all time {usd(o.ai.all.cost)}
      </p>
    </SectCard>
  );
}

function ConnectionsCard({ d }: { d: SettingsData }) {
  const rows: [string, boolean, ReactNode][] = [
    ['YouTube API key', d.has_api_key, d.has_api_key ? 'set' : 'not set: no comments, slower metadata via yt-dlp'],
    ['Cookies file', d.has_cookies, <>{d.has_cookies ? 'found' : 'none: Watch Later / private playlists unavailable'} <code>{d.cookies_file}</code></>],
    ['LLM', true, <>{d.llm.provider} · triage effort {d.llm.triage_effort}</>],
    ['Polling', true, <>every {d.poll_interval_minutes} min · auto-triage {d.auto_triage ? 'on' : 'off'}</>],
  ];
  return (
    <SectCard title="Connections & schedule">
      <ul className="conn">
        {rows.map(([k, ok, v]) => (
          <li key={k}>
            <span className={`dot ${ok ? 'ok' : 'off'}`} />
            <span className="c-k">{k}</span>
            <span className="c-v">{v}</span>
          </li>
        ))}
      </ul>
      <p className="muted small">Read-only here: change these in <code>config.toml</code> and <code>.env</code>.</p>
    </SectCard>
  );
}

function RunsCard({ runs }: { runs: RunRow[] }) {
  return (
    <SectCard title="Recent runs" to="/settings/runs" cta="All runs">
      <ul className="runs-mini">
        {runs.slice(0, 6).map((r) => (
          <li key={r.id}>
            <RunStatus r={r} />
            <span className="r-k">{kindLabel(r.kind)}</span>
            <span className="r-d muted">{runDetail(r)}</span>
            <span className="r-t muted">{localtime(r.started)}</span>
          </li>
        ))}
      </ul>
    </SectCard>
  );
}

// ───────────────────────── profile editor ─────────────────────────

export function ProfilePage() {
  useTitle('Interest profile');
  const q = useSettings();
  return <Async q={q}>{(d) => <ProfileEditor saved={d.profile} />}</Async>;
}

function ProfileEditor({ saved }: { saved: string }) {
  const [profile, setProfile] = useState(saved);
  const dirty = profile !== saved;
  const save = useAction(() => post('/api/settings/profile', { profile }), {
    onSuccess: () => toast('Profile saved', { type: 'success' }),
    invalidate: [keys.settings],
  });
  const sections = useMemo(() => outline(profile), [profile]);

  useEffect(() => {  // Ctrl/Cmd+S saves; warn before closing the tab with unsaved changes
    const onKey = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key === 's') { e.preventDefault(); if (dirty && !save.isPending) save.mutate(); }
    };
    const onUnload = (e: BeforeUnloadEvent) => { if (dirty) e.preventDefault(); };
    window.addEventListener('keydown', onKey);
    window.addEventListener('beforeunload', onUnload);
    return () => { window.removeEventListener('keydown', onKey); window.removeEventListener('beforeunload', onUnload); };
  }, [dirty, save]);

  const retriage = async () => {
    if (!(await confirm({ title: 'Re-triage all unwatched videos?', ok: 'Re-triage',
      message: 'Clears AI verdicts on unwatched videos (your own stay) and triages them again. Costs about 1 LLM call per 15 videos.' }))) return;
    try {
      const r = await post<{ cleared: number; started: boolean }>('/api/retriage', { start: true });
      kick();
      toast(`Cleared ${r.cleared} verdicts; triage started.`, { type: 'success' });
    } catch (e) {
      toast((e as Error).message, { type: 'error' });
    }
  };

  return (
    <div className="p-settings">
      <div className="crumb"><Link to="/settings">← Settings</Link></div>
      <div className="page-h">
        <h1>Interest profile</h1>
        <span className="sub">The triage AI reads this for every batch of videos.</span>
        <span className="spacer" />
        <span className={`save-state small ${dirty ? 'warn' : 'muted'}`}>{dirty ? 'Unsaved changes' : 'Saved'}</span>
        <button className="ghost" disabled={!dirty} onClick={() => setProfile(saved)}>Revert</button>
        <button className="primary" disabled={!dirty || save.isPending} onClick={() => save.mutate()}>
          {save.isPending ? 'Saving…' : 'Save'}
        </button>
      </div>
      <div className="editor-layout">
        <textarea className="profile-ed" spellCheck={false} value={profile} onChange={(e) => setProfile(e.target.value)}
          aria-label="Interest profile (Markdown)" />
        <aside>
          <section className="panel-card">
            <header><h3>Outline</h3><span className="muted small">live</span></header>
            {sections.length ? (
              <ul className="outline">
                {sections.map((s, i) => (
                  <li key={i}>
                    <span className={`sw t-${toneOf(s.title)}`} />
                    <span className="o-t">{s.title}</span>
                    <span className="o-n">{s.items.length}</span>
                  </li>
                ))}
              </ul>
            ) : <p className="muted small">Add <code>## Watch</code>, <code>## Summary</code> and <code>## Skip</code> sections.</p>}
          </section>
          <section className="panel-card tips">
            <header><h3>Tips</h3></header>
            <ul className="small">
              <li>Be concrete: name topics, formats and creators.</li>
              <li><b>Watch</b>: where seeing it matters (visuals, tutorials, performances).</li>
              <li><b>Summary</b>: ideas matter more than visuals (news, talks, opinion).</li>
              <li><b>Skip</b>: what you never want in the feed.</li>
              <li>Your channel ratings and 👍/👎 are added automatically.</li>
              <li><kbd>Ctrl</kbd> + <kbd>S</kbd> saves.</li>
            </ul>
          </section>
          <section className="panel-card">
            <header><h3>Apply to existing videos</h3></header>
            <p className="muted small">New videos use the saved profile automatically. To re-judge the current queue:</p>
            <button disabled={dirty} title={dirty ? 'Save the profile first' : undefined} onClick={() => void retriage()}>
              Re-triage unwatched videos
            </button>
          </section>
        </aside>
      </div>
    </div>
  );
}

// ───────────────────────── run log ─────────────────────────

export function RunsPage() {
  useTitle('Runs');
  const [kind, setKind] = useState('');
  const q = useRuns(kind);
  return (
    <div className="p-settings">
      <div className="crumb"><Link to="/settings">← Settings</Link></div>
      <div className="page-h">
        <h1>Runs</h1>
        <span className="sub">Background jobs: subscription checks, triage, imports and syncs.</span>
        <span className="spacer" />
        <select value={kind} onChange={(e) => setKind(e.target.value)}>
          <option value="">All jobs</option>
          {q.data?.kinds.map((k) => <option key={k} value={k}>{kindLabel(k)}</option>)}
        </select>
      </div>
      <Async q={q}>{(d) => (
        <div className="card">
          {d.runs.length === 0 ? <p className="muted small">No runs yet.</p> : (
            <div className="usage-scroll">
              <table className="list small runs-table"><thead><tr>
                <th>Started</th><th>Job</th><th>Status</th><th>Took</th><th>Result</th>
              </tr></thead><tbody>
                {d.runs.map((r) => (
                  <tr key={r.id}>
                    <td className="nowrap">{localdate(r.started)}</td>
                    <td className="nowrap">{kindLabel(r.kind)}</td>
                    <td><RunStatus r={r} /></td>
                    <td className="nowrap muted">{runDuration(r)}</td>
                    <td className={r.error ? 'err' : ''} style={{ overflowWrap: 'anywhere' }}>{runDetail(r)}</td>
                  </tr>
                ))}
              </tbody></table>
            </div>
          )}
        </div>
      )}</Async>
    </div>
  );
}

export function NotFoundPage() {
  useTitle('Not found');
  return <div className="empty">This page doesn't exist. <Link to="/">Back to Videos</Link></div>;
}
