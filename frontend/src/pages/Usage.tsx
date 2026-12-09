// Settings -> AI usage: token totals, estimated costs and the log of every LLM call (read-only).
import { useState, type ReactNode } from 'react';
import { Link, useParams, useSearchParams } from 'react-router';

import { useUsageCall, useUsageCalls, useUsageStats } from '../api/queries';
import type { UsageCall, UsageCallDetail, UsageStats, UsageTokens, UsageTotal } from '../api/types';
import { Async, Spinner, useTitle } from '../components/ui';
import { localdate, num } from '../lib/format';
import '../styles/usage.css';

const LOG_FILTERS = ['feature', 'model', 'status', 'trigger', 'ref', 'since', 'until'] as const;

/** 1234 -> "1.2k", 2_500_000 -> "2.5M". */
const tok = (n: number) => (n >= 1e6 ? `${(n / 1e6).toFixed(1)}M` : n >= 1e3 ? `${(n / 1e3).toFixed(1)}k` : String(n));
const usd = (c: number | null | undefined) =>
  c === null || c === undefined ? '—' : c === 0 ? '$0' : c < 0.01 ? `$${c.toFixed(4)}` : `$${c.toFixed(2)}`;
const secs = (ms: number) => (ms >= 1000 ? `${(ms / 1000).toFixed(1)} s` : `${Math.round(ms)} ms`);
const inTokens = (t: UsageTokens) => t.input_tokens + t.cache_read_tokens + t.cache_write_tokens;

export function UsagePage() {
  useTitle('AI usage');
  const [days, setDays] = useState(30);
  const q = useUsageStats(days);
  return (
    <>
      <p className="bar usage-head">
        <Link to="/settings">← Settings</Link>
        <strong>AI usage</strong>
        <span className="spacer" />
        <label className="small muted">
          Breakdown period{' '}
          <select value={days} onChange={(e) => setDays(Number(e.target.value))}>
            {[7, 30, 90, 365].map((d) => <option key={d} value={d}>{d} days</option>)}
          </select>
        </label>
      </p>
      <Async q={q}>{(d) => <Stats d={d} />}</Async>
      <Log filters={q.data?.filters} />
    </>
  );
}

function Stats({ d }: { d: UsageStats }) {
  const maxDay = Math.max(1, ...d.daily.map((x) => inTokens(x) + x.output_tokens));
  return (
    <>
      <div className="usage-tiles">
        <Tile label="Today" t={d.totals.today} />
        <Tile label="Last 7 days" t={d.totals.d7} />
        <Tile label="Last 30 days" t={d.totals.d30} />
        <Tile label="All time" t={d.totals.all} />
      </div>
      {d.unpriced_models.length > 0 && (
        <p className="card small">
          No price for: {d.unpriced_models.map((m) => <code key={m}>{m}</code>).reduce<ReactNode[]>((a, c) => (a.length ? [...a, ', ', c] : [c]), [])}.
          Their calls show tokens but no cost; add them under <code>[usage.prices]</code> in <code>config.toml</code>.
        </p>
      )}
      <div className="card">
        <strong>By feature and model</strong> <span className="muted small">last {d.days} days</span>
        {d.breakdown.length === 0 ? <p className="muted small">No calls in this period.</p> : (
          <div className="usage-scroll">
            <table className="list small usage-num"><thead><tr>
              <th>Feature</th><th>Provider</th><th>Model</th><th>Calls</th><th>Errors</th><th>Input</th>
              <th title="input tokens served from the prompt cache (cheaper)">Cached</th><th>Output</th>
              <th>Avg time</th><th>Cost</th>
            </tr></thead><tbody>
              {d.breakdown.map((r) => (
                <tr key={`${r.feature}|${r.provider}|${r.model}`}>
                  <td>{r.feature}</td><td>{r.provider}</td><td><code>{r.model}</code></td><td>{num(r.calls)}</td>
                  <td className={r.errors ? 'err' : 'muted'}>{r.errors}</td>
                  <td>{tok(r.input_tokens + r.cache_write_tokens)}</td><td>{tok(r.cache_read_tokens)}</td>
                  <td>{tok(r.output_tokens)}</td><td>{secs(r.avg_ms)}</td><td>{usd(r.cost)}</td>
                </tr>
              ))}
            </tbody></table>
          </div>
        )}
      </div>
      <div className="card">
        <strong>Per day</strong> <span className="muted small">last {d.days} days, local time</span>
        {d.daily.length === 0 ? <p className="muted small">No calls in this period.</p> : (
          <table className="list small usage-num usage-daily"><tbody>
            {d.daily.map((x) => (
              <tr key={x.day}>
                <td>{x.day}</td>
                <td className="usage-barcell">
                  <span className="usage-bar" style={{ width: `${((inTokens(x) + x.output_tokens) / maxDay) * 100}%` }} />
                </td>
                <td>{num(x.calls)} calls{x.errors ? <span className="err"> · {x.errors} failed</span> : null}</td>
                <td>{tok(inTokens(x))} in · {tok(x.output_tokens)} out</td>
                <td>{usd(x.cost)}{x.unpriced_calls ? <span className="muted"> +{x.unpriced_calls} unpriced</span> : null}</td>
              </tr>
            ))}
          </tbody></table>
        )}
      </div>
      <p className="muted small">
        Log: {num(d.storage.calls)} calls, prompt/response text kept for {num(d.storage.calls_with_text)} of them
        ({d.storage.text_mb} MB compressed, {d.storage.text_raw_mb} MB raw). Text is pruned after {d.storage.keep_text_days} days
        or above {d.storage.max_text_mb} MB; token counts are kept. Costs are estimates from <code>[usage.prices]</code>.
        Clear with <code>yttriage usage prune</code> / <code>clear</code>.
      </p>
    </>
  );
}

function Tile({ label, t }: { label: string; t: UsageTotal }) {
  return (
    <div className="card usage-tile">
      <div className="muted small">{label}</div>
      <div className="usage-cost">{usd(t.cost)}</div>
      <div className="small">
        {num(t.calls)} calls{t.errors ? <span className="err"> · {t.errors} failed</span> : null}
      </div>
      <div className="small muted">{tok(inTokens(t))} in · {tok(t.output_tokens)} out</div>
      {t.unpriced_calls > 0 && <div className="small muted">{num(t.unpriced_calls)} calls without a price</div>}
    </div>
  );
}

function Log({ filters }: { filters: UsageStats['filters'] | undefined }) {
  const [params, setParams] = useSearchParams();
  const search = new URLSearchParams(LOG_FILTERS.flatMap((k) => (params.get(k) ? [[k, params.get(k)!]] : []))).toString();
  const q = useUsageCalls(search);
  const set = (k: string, v: string) => {
    const p = new URLSearchParams(params);
    if (v) p.set(k, v); else p.delete(k);
    setParams(p, { replace: true });
  };
  const select = (k: string, label: string, opts: string[]) => (
    <select value={params.get(k) ?? ''} onChange={(e) => set(k, e.target.value)}>
      <option value="">{label}: all</option>
      {opts.map((o) => <option key={o} value={o}>{o}</option>)}
    </select>
  );
  const calls = q.data?.pages.flatMap((p) => p.calls) ?? [];
  return (
    <div className="card">
      <div className="bar">
        <strong>Call log</strong>
        <span className="spacer" />
        {select('feature', 'Feature', filters?.features ?? [])}
        {select('model', 'Model', filters?.models ?? [])}
        {select('status', 'Status', ['ok', 'error'])}
        {select('trigger', 'Trigger', filters?.triggers ?? [])}
        <input placeholder="video / chat id" size={14} defaultValue={params.get('ref') ?? ''}
          onKeyDown={(e) => e.key === 'Enter' && set('ref', e.currentTarget.value.trim())}
          onBlur={(e) => set('ref', e.currentTarget.value.trim())} />
        <input type="date" title="from" value={params.get('since') ?? ''} onChange={(e) => set('since', e.target.value)} />
        <input type="date" title="until" value={params.get('until') ?? ''} onChange={(e) => set('until', e.target.value)} />
        {search && <button className="ghost" onClick={() => setParams(new URLSearchParams(), { replace: true })}>Reset</button>}
      </div>
      {q.error ? <p className="err small">{(q.error as Error).message}</p> : !q.data ? <Spinner /> : calls.length === 0 ? (
        <p className="muted small">{search ? 'No calls match these filters.' : 'No LLM calls logged yet.'}</p>
      ) : (
        <div className="usage-scroll">
          <table className="list small usage-num usage-log"><thead><tr>
            <th>Time</th><th>Feature</th><th>About</th><th>Trigger</th><th>Model</th><th>In</th><th>Out</th>
            <th>Time</th><th>Cost</th><th>Status</th>
          </tr></thead><tbody>
            {calls.map((c) => <LogRow key={c.id} c={c} />)}
          </tbody></table>
        </div>
      )}
      {q.hasNextPage && (
        <p className="bar"><button disabled={q.isFetchingNextPage} onClick={() => void q.fetchNextPage()}>
          {q.isFetchingNextPage ? 'Loading…' : 'Load older'}
        </button></p>
      )}
    </div>
  );
}

function LogRow({ c }: { c: UsageCall }) {
  return (
    <tr>
      <td><Link to={`/settings/usage/${c.id}`}>{localdate(c.created_at)}</Link></td>
      <td>{c.feature}</td>
      <td><Ref feature={c.feature} r={c.ref} /></td>
      <td className="muted" title={c.job ? `job: ${c.job}` : undefined}>{c.trigger}</td>
      <td><code>{c.model}</code></td>
      <td title={`uncached ${num(c.input_tokens)} · cached ${num(c.cache_read_tokens)} · cache write ${num(c.cache_write_tokens)}`}>
        {tok(inTokens(c))}
      </td>
      <td title={c.reasoning_tokens ? `incl. ${num(c.reasoning_tokens)} reasoning` : undefined}>{tok(c.output_tokens)}</td>
      <td>{secs(c.duration_ms)}</td>
      <td>{usd(c.cost)}</td>
      <td>{c.status === 'ok' ? <span className="ok">ok</span> : <span className="err" title={c.error ?? ''}>error</span>}</td>
    </tr>
  );
}

/** What a call was about: video ids link to the video, chat:N to the conversation. */
function Ref({ feature, r }: { feature: string; r: string }) {
  if (!r) return <span className="muted">—</span>;
  if (r.startsWith('chat:')) return <Link to={`/chat/${r.slice(5)}`}>chat #{r.slice(5)}</Link>;
  if (['triage', 'curate', 'summary'].includes(feature)) {
    const ids = r.split(',');
    return (
      <span title={ids.length > 1 ? ids.join(', ') : undefined}>
        <Link to={`/video/${ids[0]}`}>{ids[0]}</Link>
        {ids.length > 1 && <span className="muted"> +{ids.length - 1}</span>}
      </span>
    );
  }
  return <span>{r}</span>;
}

export function UsageCallPage() {
  const id = Number(useParams().id);
  useTitle(`LLM call #${id}`);
  const q = useUsageCall(id);
  return (
    <>
      <p className="bar usage-head"><Link to="/settings/usage">← AI usage</Link><strong>Call #{id}</strong></p>
      <Async q={q}>{(d) => <CallDetail d={d} />}</Async>
    </>
  );
}

function CallDetail({ d }: { d: UsageCallDetail }) {
  const rows: [string, ReactNode][] = [
    ['Time', `${localdate(d.created_at)} · took ${secs(d.duration_ms)}`],
    ['Origin', <>{d.feature} · <Ref feature={d.feature} r={d.ref} /> · {d.trigger}{d.job && <span className="muted"> (job {d.job})</span>}</>],
    ['Model', <><code>{d.model}</code> <span className="muted">via {d.provider}</span></>],
    ['Tokens', <>
      {num(d.input_tokens)} input · {num(d.cache_read_tokens)} cached · {num(d.cache_write_tokens)} cache write ·{' '}
      {num(d.output_tokens)} output{d.reasoning_tokens ? ` (incl. ${num(d.reasoning_tokens)} reasoning)` : ''}
    </>],
    ['Cost', d.price ? `${usd(d.cost)} (per 1M: ${Object.entries(d.price).map(([k, v]) => `${k} $${v}`).join(', ')})`
      : <span className="muted">no price for this model in [usage.prices]</span>],
    ['Status', d.status === 'ok' ? <span className="ok">ok</span> : <span className="err">{d.error}</span>],
    ['Request settings', <code className="usage-params">{JSON.stringify(d.params)}</code>],
  ];
  return (
    <>
      <div className="card">
        <table className="list small"><tbody>
          {rows.map(([k, v]) => <tr key={k}><td className="muted usage-k">{k}</td><td>{v}</td></tr>)}
        </tbody></table>
      </div>
      {!d.has_text ? (
        <p className="card muted small">Prompt and response text of this call were pruned (older than the retention limit).</p>
      ) : (
        d.parts.map((p, i) => <Part key={i} role={p.role} content={p.content} size={p.size} />)
      )}
    </>
  );
}

function Part({ role, content, size }: { role: string; content: unknown; size: number }) {
  // tool definitions and the JSON schema are long and the same on every call: collapsed by default
  const [open, setOpen] = useState(role !== 'tools' && role !== 'format');
  const text = typeof content === 'string' ? content : JSON.stringify(content, null, 2);
  return (
    <div className={`card usage-part role-${role}`}>
      <button className="ghost usage-part-head" onClick={() => setOpen(!open)}>
        <strong>{role}</strong> <span className="muted small">{num(size)} bytes {open ? '▾' : '▸'}</span>
      </button>
      {open && <pre className="usage-pre">{text}</pre>}
    </div>
  );
}
