import { useEffect, useMemo, useState, type FormEvent } from 'react';
import { Link, useLocation, useNavigate, useSearchParams } from 'react-router';

import { get, post } from '../api/client';
import { queryClient, useCurateDone, useCuratePending, useCurateResults, useCurateSummary } from '../api/queries';
import type { CurateFilters, CurateResults, CurateRow, CurateSummary, PendingChange } from '../api/types';
import { CommentButton } from '../components/CommentBox';
import { Async, Spinner, useTitle, VerdictBadge } from '../components/ui';
import { confirm } from '../lib/dialog';
import { ago, dur, localtime, plural, ytThumb } from '../lib/format';
import { kick, onJobFinished } from '../lib/jobs';
import { toast } from '../lib/toast';
import '../styles/curate.css';

const refreshCurate = () => {
  void queryClient.invalidateQueries({ queryKey: ['curate'] });
  void queryClient.invalidateQueries({ queryKey: ['state'] });
};
const fail = (e: unknown) => toast((e as Error).message, { type: 'error', title: 'Something went wrong' });

export function CuratePage() {
  useTitle('Watch Later curator');
  const [params] = useSearchParams();
  const tab = params.get('tab') || 'filter';
  const sum = useCurateSummary();
  return (
    <div className="p-curate">
      <div className="crumb"><Link to="/apps">← Apps</Link></div>
      <h1>Watch Later curator</h1>
      {sum.data && <Head s={sum.data} />}
      <nav className="tabs" data-tour="curate.tabs">
        <Link to="/curate" className={tab === 'filter' ? 'on' : ''}>Filter</Link>
        <Link to="/curate?tab=pending" className={tab === 'pending' ? 'on' : ''}>Pending ({sum.data?.pending ?? '…'})</Link>
        <Link to="/curate?tab=done" className={tab === 'done' ? 'on' : ''}>Done</Link>
      </nav>
      <Async q={sum}>
        {(s) => (tab === 'pending' ? <PendingTab s={s} /> : tab === 'done' ? <DoneTab s={s} /> : <FilterTab s={s} />)}
      </Async>
    </div>
  );
}

function Head({ s }: { s: CurateSummary }) {
  return (
    <>
      <p className="muted" style={{ margin: 0 }}>
        {s.wl_total.toLocaleString('en-US')} videos in Watch Later · {s.wl_gone} unavailable · {s.pending} pending{' '}
        {plural(s.pending, 'change')}. Nothing changes on YouTube until you approve.
      </p>
      {s.applying && (
        <p className="card small"><Spinner inline /> Applying approved changes on YouTube… this page updates when it finishes.</p>
      )}
    </>
  );
}

// ── Filter tab ──

const EMPTY_FORM = {
  kw: '', kw_desc: false, topic: '', similar: '', similar_n: '50', verdict: '', channel: '', rmin: '', rmax: '', older: '',
  longer: '', shorter: '', run: '', unavailable: false, dups: false, cid: '',
};
type Form = typeof EMPTY_FORM;

function formFrom(f: CurateFilters | undefined, p: URLSearchParams): Form {
  if (!f) return { ...EMPTY_FORM, ...Object.fromEntries(p) };
  const s = (v: number | null) => (v === null ? '' : String(v));
  return {
    kw: f.kw, kw_desc: f.kw_desc, topic: f.topic, similar: f.similar, similar_n: String(f.similar_n), verdict: f.verdict,
    channel: f.channel, rmin: s(f.rmin), rmax: s(f.rmax), older: s(f.older), longer: s(f.longer), shorter: s(f.shorter),
    run: s(f.run), unavailable: f.unavailable, dups: f.dups, cid: f.cid,
  };
}

function toParams(form: Form): URLSearchParams {
  const p = new URLSearchParams();
  for (const [k, v] of Object.entries(form)) {
    if (v === true) p.set(k, '1');
    else if (typeof v === 'string' && v.trim() !== '' && !(k === 'similar_n' && (v === '50' || !form.similar))) p.set(k, v.trim());
  }
  return p;
}

function FilterTab({ s }: { s: CurateSummary }) {
  const { search } = useLocation();
  const [params] = useSearchParams();
  const navigate = useNavigate();
  const resultsSearch = useMemo(() => {
    const p = new URLSearchParams(search);
    p.delete('tab');
    return p.toString();
  }, [search]);
  const res = useCurateResults(resultsSearch);
  const [form, setForm] = useState<Form>(() => formFrom(undefined, params));
  const [syncedFor, setSyncedFor] = useState<string | null>(null);
  if (res.data && !res.isPlaceholderData && syncedFor !== resultsSearch) {  // URL changed (link, back): reset the form
    setSyncedFor(resultsSearch);
    setForm(formFrom(res.data.filters, params));
  }
  const set = <K extends keyof Form>(k: K, v: Form[K]) => setForm((f) => ({ ...f, [k]: v }));
  const apply = (e?: FormEvent, next = form) => {
    e?.preventDefault();
    const p = toParams(next);
    navigate(`/curate${p.toString() ? `?${p}` : ''}`);
  };
  const ov = s.overview;
  const filtered = res.data?.filtered ?? false;

  return (
    <>
      <details className="card" open={!filtered && !resultsSearch}>
        <summary style={{ cursor: 'pointer' }}>
          <b>Overview</b> <span className="muted small">· {Math.round(ov.hours)} h of watchable videos
            {!!ov.dups && ` · ${ov.dups} possible duplicates`} · click a row to filter</span>
        </summary>
        <div className="ov" style={{ marginTop: 10 }}>
          <div>
            <h4>By triage verdict</h4>
            <table><tbody>
              {(['watch', 'summary', 'skip', 'untriaged'] as const).map((v) => {
                const d = ov.verdicts[v];
                return d ? (
                  <tr key={v}>
                    <td><Link to={`/curate?verdict=${v}`}>{v !== 'untriaged' ? <span className={`badge v-${v}`}>{v}</span> : 'not triaged'}</Link></td>
                    <td className="r">{d.n} videos</td><td className="r">{d.hours.toFixed(1)} h</td>
                  </tr>
                ) : null;
              })}
              <tr><td><Link to="/curate?dups=1">possible duplicates</Link></td><td className="r">{ov.dups} videos</td><td /></tr>
              <tr><td><Link to="/curate?unavailable=1">unavailable</Link></td><td className="r">{s.wl_gone} videos</td><td /></tr>
            </tbody></table>
            {ov.verdicts.skip && (
              <p className="muted small" style={{ margin: '6px 0 0' }}>
                Removing the skip videos saves {ov.verdicts.skip.hours.toFixed(1)} h; reading summaries instead of watching the
                summary ones saves {(ov.verdicts.summary?.hours ?? 0).toFixed(1)} h.
              </p>
            )}
          </div>
          <div>
            <h4>Most-saved channels</h4>
            <table><tbody>
              {ov.channels.map((ch) => (
                <tr key={ch.channel_id}>
                  <td><Link to={`/curate?cid=${encodeURIComponent(ch.channel_id)}`}>{ch.title || ch.channel_id}</Link></td>
                  <td className="r">{ch.n} videos</td><td className="r">{ch.hours.toFixed(1)} h</td>
                </tr>
              ))}
            </tbody></table>
          </div>
        </div>
      </details>

      <form className="card" onSubmit={apply} data-tour="curate.filters">
        <div className="grid">
          <div className="wide">
            <label htmlFor="kw">Keywords (comma-separated, any matches)</label>
            <input id="kw" value={form.kw} onChange={(e) => set('kw', e.target.value)} placeholder="minecraft, reaction, live stream" />
            <label className="chk"><input type="checkbox" checked={form.kw_desc} onChange={(e) => set('kw_desc', e.target.checked)} /> also search descriptions</label>
          </div>
          <div>
            <label htmlFor="topic">Topic (from triage)</label>
            <select id="topic" value={form.topic.toLowerCase()} onChange={(e) => set('topic', e.target.value)}>
              <option value="">any</option>
              {s.topics.map((t) => <option key={t.topic} value={t.topic}>{t.topic} ({t.n})</option>)}
            </select>
          </div>
          <div className="wide">
            <label htmlFor="similar">Similar to (meaning search)</label>
            <div className="pair">
              <input id="similar" value={form.similar} onChange={(e) => set('similar', e.target.value)} placeholder="home renovation" style={{ flex: 1 }} />
              <input type="number" min={1} max={500} value={form.similar_n} onChange={(e) => set('similar_n', e.target.value)}
                title="how many best matches" style={{ width: 80 }} />
            </div>
          </div>
          <div>
            <label htmlFor="verdict">Triage verdict</label>
            <select id="verdict" value={form.verdict} onChange={(e) => set('verdict', e.target.value)}>
              {[['', 'any'], ['watch', 'watch'], ['summary', 'summary'], ['skip', 'skip'], ['untriaged', 'not triaged']].map(([v, l]) => (
                <option key={v} value={v}>{l}</option>
              ))}
            </select>
          </div>
          <div>
            <label htmlFor="channel">Channel name contains</label>
            <input id="channel" value={form.channel} onChange={(e) => set('channel', e.target.value)} />
          </div>
          <div>
            <label>Channel rating (0–10)</label>
            <div className="pair">
              <input type="number" min={0} max={10} value={form.rmin} onChange={(e) => set('rmin', e.target.value)} placeholder="min" />
              <input type="number" min={0} max={10} value={form.rmax} onChange={(e) => set('rmax', e.target.value)} placeholder="max" />
            </div>
            <div className="hint">Set either to leave out unrated channels.</div>
          </div>
          <div>
            <label htmlFor="older">Published more than</label>
            <select id="older" value={form.older} onChange={(e) => set('older', e.target.value)}>
              <option value="">any time ago</option>
              {[[30, '1 month'], [90, '3 months'], [180, '6 months'], [365, '1 year'], [730, '2 years'], [1825, '5 years']].map(([d, l]) => (
                <option key={d} value={d}>{l} ago</option>
              ))}
            </select>
          </div>
          <div>
            <label>Length in minutes</label>
            <div className="pair">
              <input type="number" min={0} value={form.longer} onChange={(e) => set('longer', e.target.value)} placeholder="longer than" />
              <input type="number" min={0} value={form.shorter} onChange={(e) => set('shorter', e.target.value)} placeholder="shorter than" />
            </div>
          </div>
          <div>
            <label htmlFor="run">Prompt filter result</label>
            <select id="run" value={form.run} onChange={(e) => set('run', e.target.value)}>
              <option value="">none</option>
              {s.runs.map((r) => (
                <option key={r.id} value={r.id}>#{r.id} · {r.matched}/{r.candidates} · {r.prompt.slice(0, 50)}</option>
              ))}
            </select>
          </div>
          <div>
            <label>&nbsp;</label>
            <label className="chk"><input type="checkbox" checked={form.unavailable} onChange={(e) => set('unavailable', e.target.checked)} /> only unavailable (deleted / private)</label>
            <label className="chk"><input type="checkbox" checked={form.dups} onChange={(e) => set('dups', e.target.checked)} /> only possible duplicates (same title, same channel or similar length)</label>
          </div>
          {form.cid && (
            <div>
              <label>Channel</label>
              <span className="badge">{res.data?.cid_title || form.cid}</span>{' '}
              <button type="button" className="link small" onClick={() => apply(undefined, { ...form, cid: '' })}>clear</button>
            </div>
          )}
        </div>
        <div className="bar" style={{ marginTop: 14 }}>
          <button className="primary">Apply filters</button>
          <Link className="btn ghost" to="/curate" onClick={() => setForm(EMPTY_FORM)}>Reset</Link>
          <span className="spacer" />
          <span className="muted small">All filters combine (AND).</span>
        </div>
      </form>

      <PromptCard form={form} />

      <Async q={res}>{(r) => <Results r={r} s={s} stale={res.isPlaceholderData} />}</Async>
    </>
  );
}

function PromptCard({ form }: { form: Form }) {
  const navigate = useNavigate();
  const [prompt, setPrompt] = useState('');
  const [busy, setBusy] = useState(false);
  const aiOn = queryClient.getQueryData<{ ai_on: boolean }>(['state'])?.ai_on ?? true;
  const run = async () => {
    if (!prompt.trim()) return toast('Describe which videos to find', { type: 'warning' });
    const filters = Object.fromEntries([...toParams(form)].filter(([k]) => k !== 'run'));
    setBusy(true);
    try {
      const r = await post<{ started: boolean }>('/api/curate/prompt', { prompt: prompt.trim(), filters });
      if (!r.started) {
        toast('A prompt filter is already running', { type: 'warning' });
        setBusy(false);
        return;
      }
      kick();
      const off = onJobFinished(async (j) => {  // show the result as soon as the job ends
        if (j.key !== 'curate') return;
        off();
        setBusy(false);
        if (j.state === 'error') return;
        const last = await get<{ run: number | null }>('/api/curate/last-run');
        refreshCurate();
        if (last.run) navigate(`/curate?${new URLSearchParams({ ...filters, run: String(last.run) })}`);
      });
    } catch (e) {
      setBusy(false);
      fail(e);
    }
  };
  return (
    <div className="card pcard" data-tour="curate.prompt">
      <label htmlFor="prompt">Ask the LLM to pick videos</label>
      <div className="pair">
        <textarea id="prompt" rows={2} value={prompt} onChange={(e) => setPrompt(e.target.value)}
          placeholder="news, drama or announcements that are probably outdated by now" style={{ flex: 1 }} />
        <button className="primary" disabled={!aiOn || busy} onClick={() => void run()} style={{ alignSelf: 'flex-start' }}>
          {busy ? <><Spinner /> Running</> : 'Run'}
        </button>
      </div>
      <div className="hint">
        Checks the current filter result (up to 600 videos), or the 300 best search matches for your prompt when no filter is
        set. Uses the triage model; titles and metadata only. {!aiOn && <b>AI is switched off.</b>}
      </div>
    </div>
  );
}

function Results({ r, s, stale }: { r: CurateResults; s: CurateSummary; stale: boolean }) {
  const [sel, setSel] = useState<Set<string>>(new Set());
  const [action, setAction] = useState('remove');
  const [target, setTarget] = useState('');
  const [busy, setBusy] = useState(false);
  const rowsKey = r.rows.map((x) => x.id).join();
  useEffect(() => setSel((cur) => new Set([...cur].filter((id) => r.rows.some((x) => x.id === id && !x.pending.length)))),
    [rowsKey]);  // only when the result set changes

  if (!r.filtered) {
    return (
      <div className="empty">
        Set a filter above to list Watch Later videos.
        {!!s.wl_gone && <><br /><Link to="/curate?unavailable=1">Show the {s.wl_gone} unavailable videos</Link></>}
        {!!s.overview.dups && <><br /><Link to="/curate?dups=1">Show the {s.overview.dups} possible duplicates</Link></>}
      </div>
    );
  }

  const selectable = r.rows.filter((x) => !x.pending.length);
  const chosen = r.rows.filter((x) => sel.has(x.id));
  const hours = chosen.reduce((a, x) => a + (x.duration_s ?? 0), 0) / 3600;
  const toggle = (id: string, on: boolean) => setSel((cur) => {
    const n = new Set(cur);
    if (on) n.add(id); else n.delete(id);
    return n;
  });

  const propose = async () => {
    if (action !== 'remove' && !target.trim()) return toast('Name the playlist', { type: 'warning' });
    setBusy(true);
    try {
      const res = await post<{ proposed: number; skipped: { why: string }[] }>('/api/curate/propose', {
        ids: chosen.map((x) => x.id), action, target: target.trim(),
        reasons: Object.fromEntries(chosen.map((x) => [x.id, x.why.join('; ')])),
      });
      toast(`${res.proposed} added to pending` + (res.skipped.length ? `, ${res.skipped.length} skipped (${res.skipped[0].why})` : ''),
        { type: 'success', title: 'Pending changes' });
      setSel(new Set());
      refreshCurate();
    } catch (e) {
      fail(e);
    } finally {
      setBusy(false);
    }
  };

  const notDups = async (ids: string[]) => {
    try {
      await post('/api/curate/not-duplicates', { ids });
      toast(`${ids.length} videos marked as different`, { type: 'success', title: 'Duplicates' });
      refreshCurate();
    } catch (e) {
      fail(e);
    }
  };

  return (
    <div className={stale ? 'fetching' : undefined}>
      {r.note && <p className="muted small">{r.note}</p>}
      {r.rows.length ? (
        <>
          <div className="rbar bar">
            <b>{r.rows.length} {plural(r.rows.length, 'video')}</b><span className="muted">· {r.hours.toFixed(1)} h</span>
            <button className="ghost" onClick={() => setSel(new Set(selectable.map((x) => x.id)))}>Select all</button>
            <button className="ghost" onClick={() => setSel(new Set())}>None</button>
            <span className="spacer" />
            <span className="muted">{chosen.length ? `${chosen.length} selected · ${hours.toFixed(1)} h` : ''}</span>
          </div>
          <table className="list"><tbody>
            {r.rows.map((x, i) => (
              <ResultRow key={x.id} x={x} checked={sel.has(x.id)} onCheck={(on) => toggle(x.id, on)}
                firstOfGroup={!!x.dup_group && (i === 0 || r.rows[i - 1].dup_group?.join() !== x.dup_group.join())}
                onNotDups={() => void notDups(x.dup_group ?? [])} />
            ))}
          </tbody></table>
          <div className="actbar">
            <select value={action} onChange={(e) => {
              setAction(e.target.value);
              if (e.target.value === 'move' && !target) setTarget(s.purgatory);
            }}>
              {Object.entries(s.actions).map(([k, l]) => <option key={k} value={k}>{l}</option>)}
            </select>
            <input list="targets" placeholder="playlist name" hidden={action === 'remove'} value={target}
              onChange={(e) => setTarget(e.target.value)} />
            <datalist id="targets">{s.targets.map((t) => <option key={t} value={t} />)}</datalist>
            <button className="primary" disabled={!chosen.length || busy} onClick={() => void propose()}>
              {chosen.length ? `Add ${chosen.length} to pending` : 'Add to pending'}
            </button>
            <span className="muted small">A missing playlist is created when the change is applied.</span>
          </div>
        </>
      ) : (
        <div className="empty">No Watch Later videos match these filters.</div>
      )}
    </div>
  );
}

function ResultRow({ x, checked, onCheck, firstOfGroup, onNotDups }: {
  x: CurateRow;
  checked: boolean;
  onCheck: (on: boolean) => void;
  firstOfGroup: boolean;
  onNotDups: () => void;
}) {
  const pending = x.pending.length > 0;
  return (
    <tr className={pending ? 'busy' : undefined}>
      <td style={{ width: 28 }}>
        <input type="checkbox" checked={checked} disabled={pending} title={pending ? 'already has a pending change' : undefined}
          onChange={(e) => onCheck(e.target.checked)} aria-label="select" />
      </td>
      <td style={{ width: 128 }}><Link to={`/video/${x.id}`}><img className="th" loading="lazy" alt="" src={ytThumb(x.id)} /></Link></td>
      <td>
        <div className="t"><Link to={`/video/${x.id}`}>{x.title || x.id}</Link></div>
        <div className="muted small">
          {x.channel_title || '?'}{x.rating !== null && ` · channel ★ ${x.rating}`}
          {!!x.duration_s && ` · ${dur(x.duration_s)}`}{x.published_at && ` · ${ago(x.published_at)}`}
          {x.verdict && <> · <VerdictBadge v={x.verdict} /></>}
        </div>
        <div className="why">
          {x.why.map((w, i) => <span key={i} className={`badge ${w === 'unavailable' ? 'gone' : ''}`}>{w}</span>)}
          {firstOfGroup && (
            <button className="small" onClick={onNotDups} title="These are different videos: stop grouping them">not duplicates</button>
          )}
          {x.pending.map(([a, t], i) => <span key={i} className="badge pend">pending: {a}{t && ` → ${t}`}</span>)}
          <CommentButton videoId={x.id} title={x.title} />
        </div>
      </td>
    </tr>
  );
}

// ── Pending tab ──

function groupLabel(p: PendingChange, labels: Record<string, string>) {
  const base = labels[p.action] ?? p.action;
  if (!p.target_title) return base;
  return base + (p.action === 'restore' ? ` (and out of ${p.target_title})` : ` → ${p.target_title}`);
}

function PendingTab({ s }: { s: CurateSummary }) {
  const q = useCuratePending();
  const [sel, setSel] = useState<Set<number>>(new Set());
  return (
    <Async q={q}>
      {(pend) => {
        if (!pend.length) return <div className="empty">No pending changes. Pick videos on the <Link to="/curate">Filter</Link> tab.</div>;
        const groups: { label: string; isNew: boolean; rows: PendingChange[] }[] = [];
        for (const p of pend) {
          const label = groupLabel(p, s.labels);
          if (groups.at(-1)?.label !== label) groups.push({ label, isNew: (p.action === 'move' || p.action === 'copy') && !p.target_id, rows: [] });
          groups.at(-1)!.rows.push(p);
        }
        const nAppr = pend.filter((p) => p.status === 'approved').length;
        const groupOf = (p: PendingChange) => {
          const g = groups.find((x) => x.rows.includes(p))!;
          return g.label + (g.isNew ? ' (new playlist)' : '');
        };

        const discard = async (all: boolean) => {
          const ids = [...sel];
          if (!all && !ids.length) return toast('Select changes to discard', { type: 'warning' });
          if (!(await confirm({ title: all ? 'Discard all pending changes?' : `Discard ${ids.length} change(s)?`,
            message: 'They will not be applied. You can propose them again later.', ok: 'Discard', danger: true }))) return;
          try {
            const r = await post<{ discarded: number }>('/api/curate/discard', all ? { all: true } : { ids });
            toast(`${r.discarded} discarded`, { type: 'success' });
            setSel(new Set());
            refreshCurate();
          } catch (e) {
            fail(e);
          }
        };

        const approve = async (all: boolean) => {
          const rows = all ? pend : pend.filter((p) => sel.has(p.id));
          if (!rows.length) return toast('Select changes to approve', { type: 'warning' });
          const counts: Record<string, number> = {};
          rows.forEach((p) => { counts[groupOf(p)] = (counts[groupOf(p)] ?? 0) + 1; });
          const lines = Object.entries(counts).map(([g, k]) => `• ${g}: ${k}`).join('\n');
          if (!(await confirm({
            title: `Apply ${rows.length} ${plural(rows.length, 'change')} on YouTube?`, ok: 'Apply on YouTube', danger: true,
            message: `${lines}\n\nThis changes your YouTube account now. New playlists are created as private. Removes and moves can be undone from the Done tab.`,
          }))) return;
          try {
            const r = await post<{ approved: number; started: boolean }>('/api/curate/approve',
              all ? { all: true } : { ids: rows.map((p) => p.id) });
            if (r.started) toast(`${r.approved} approved, applying…`, { type: 'success' });
            else toast('Already applying; the new approvals are picked up next run', { type: 'warning' });
            kick();
            setSel(new Set());
            refreshCurate();
          } catch (e) {
            fail(e);
          }
        };

        const resume = async () => {
          try {
            const r = await post<{ started: boolean }>('/api/curate/apply');
            if (r.started) kick();
            refreshCurate();
          } catch (e) {
            fail(e);
          }
        };

        return (
          <>
            <div className="bar">
              <button className="ghost" onClick={() => setSel(new Set(pend.map((p) => p.id)))}>Select all</button>
              <button className="ghost" onClick={() => setSel(new Set())}>None</button>
              <button onClick={() => void discard(false)}>Discard selected</button>
              <button className="ghost" onClick={() => void discard(true)}>Discard all</button>
              <span className="spacer" />
              {nAppr > 0 && !s.applying && <button onClick={() => void resume()}>Resume {nAppr} approved</button>}
              <button className="red" disabled={s.applying} onClick={() => void approve(false)}>Approve selected</button>
              <button className="red" disabled={s.applying} onClick={() => void approve(true)}>Approve all</button>
            </div>
            <p className="muted small">
              Approving applies the changes on your YouTube account right away (about 1 request per 25 videos, 1 s apart).
              Moves add to the playlist first and only then remove from Watch Later. Removed deleted/private videos are also
              dropped from the local library.
            </p>
            {groups.map((g) => (
              <div key={g.label}>
                <h3 className="grp">{g.label}{g.isNew && <> <span className="badge">new playlist</span></>}</h3>
                <table className="list"><tbody>
                  {g.rows.map((p) => (
                    <tr key={p.id}>
                      <td style={{ width: 28 }}>
                        <input type="checkbox" aria-label="select" checked={sel.has(p.id)} onChange={(e) => setSel((cur) => {
                          const n = new Set(cur);
                          if (e.target.checked) n.add(p.id); else n.delete(p.id);
                          return n;
                        })} />
                      </td>
                      <td>
                        <div className="t"><Link to={`/video/${p.video_id}`}>{p.title || p.video_id}</Link></div>
                        <div className="muted small">
                          {p.channel_title || '?'}{!!p.duration_s && ` · ${dur(p.duration_s)}`} · proposed by {p.proposed_by} {ago(p.created_at)}
                          {p.status === 'approved' && <> · <span className="badge">approved, waiting</span></>}
                          {p.status === 'failed' && <> · <span className="badge gone">failed</span></>}
                        </div>
                        {p.reason && <div className="small">{p.reason}</div>}
                        {p.status === 'failed' && p.error && <div className="small err">{p.error}</div>}
                      </td>
                    </tr>
                  ))}
                </tbody></table>
              </div>
            ))}
          </>
        );
      }}
    </Async>
  );
}

// ── Done tab ──

function DoneTab({ s }: { s: CurateSummary }) {
  const q = useCurateDone();
  const [sel, setSel] = useState<Set<number>>(new Set());
  const [busy, setBusy] = useState(false);
  const undo = async () => {
    const ids = [...sel];
    if (!ids.length) return toast('Tick the changes to undo', { type: 'warning' });
    if (!(await confirm({
      title: `Put ${ids.length} ${plural(ids.length, 'video')} back in Watch Later?`, ok: 'Put back on YouTube', danger: true,
      message: 'This changes your YouTube account now. Moved videos are also removed from the playlist they were moved to.',
    }))) return;
    setBusy(true);
    try {
      const r = await post<{ queued: number; started: boolean }>('/api/curate/undo', { ids });
      if (r.started) {
        toast(`${r.queued} queued, applying…`, { type: 'success' });
        kick();
      } else if (r.queued) toast('Already applying; the undo runs next (Pending tab → Resume)', { type: 'warning' });
      else toast('Nothing to undo', { type: 'warning' });
      setSel(new Set());
      refreshCurate();
    } catch (e) {
      fail(e);
    } finally {
      setBusy(false);
    }
  };
  return (
    <Async q={q}>
      {(rows) => rows.length ? (
        <>
          <div className="bar">
            <button className="red" disabled={s.applying || busy} onClick={() => void undo()}>Put back in Watch Later</button>
            <span className="muted small">
              Undoes ticked removes and moves on YouTube: the video goes back into Watch Later (at the position YouTube picks),
              and a moved one also leaves the playlist. Deleted/private videos can't be put back.
            </span>
          </div>
          <table className="list">
            <thead><tr><th /><th>When</th><th>Change</th><th>Video</th></tr></thead>
            <tbody>
              {rows.map((p) => (
                <tr key={p.id}>
                  <td style={{ width: 28 }}>
                    {p.can_undo && (
                      <input type="checkbox" aria-label="select" checked={sel.has(p.id)} onChange={(e) => setSel((cur) => {
                        const n = new Set(cur);
                        if (e.target.checked) n.add(p.id); else n.delete(p.id);
                        return n;
                      })} />
                    )}
                  </td>
                  <td className="small muted" style={{ whiteSpace: 'nowrap' }}>{localtime(p.decided_at)}</td>
                  <td className="small">{groupLabel(p, s.labels)} {p.status === 'undone' && <span className="badge">undone</span>}</td>
                  <td>
                    <a href={`https://www.youtube.com/watch?v=${p.video_id}`} target="_blank" rel="noopener">{p.title || p.video_id}</a>
                    {p.channel_title && <span className="muted small"> · {p.channel_title}</span>}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </>
      ) : <div className="empty">Nothing applied yet.</div>}
    </Async>
  );
}
