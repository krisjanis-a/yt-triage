// Configuration: config.toml values the app may override. Changes are stored in the DB and laid over the file on
// every read, so they apply without a restart; config.toml itself is never written. Reset returns to the file's value.
// The AI provider is a choice between fixed presets (keys from .env); model fields list what that provider offers.
import { useEffect, useMemo, useState } from 'react';
import { Link } from 'react-router';

import { get, post } from '../api/client';
import { keys, queryClient, useAction, useConfig, useLlm } from '../api/queries';
import type { ConfigData, ConfigField, ConfigValue, LlmData, LlmModel, LlmProvider, ModelCost } from '../api/types';
import { Async, useTitle } from '../components/ui';
import { HelpTip } from '../guidance/HelpTip';
import { toast } from '../lib/toast';
import '../styles/settings.css';

/** Draft value per key: what the input shows (lists as "en, de"); null = reset to config.toml. */
type Draft = Record<string, string | boolean | null>;

const PROVIDER_NAMES: Record<string, string> = { anthropic: 'Anthropic', openai: 'OpenAI', ollama: 'Ollama' };
const MODEL_KEYS = ['llm.triage_model', 'llm.summary_model', 'llm.chat_model', 'llm.help_model'];
const OTHER = '\u0000other';

const show = (v: ConfigValue): string | boolean => (Array.isArray(v) ? v.join(', ') : typeof v === 'boolean' ? v : String(v ?? ''));
const same = (a: string | boolean, b: string | boolean) =>
  typeof a === 'boolean' || typeof b === 'boolean' ? a === b : a.replace(/\s+/g, '') === b.replace(/\s+/g, '');

const usd = (n: number) => `$${n < 1 ? n.toFixed(2) : n % 1 ? n.toFixed(1) : n}`;
const TIER: Record<ModelCost['tier'], string> = { low: 'low cost', mid: 'mid cost', high: 'high cost', free: 'local, free' };

/** "low cost · $0.10 / $0.50" ; guessed tiers are marked "≈". */
function costText(c: ModelCost): string {
  const price = c.price ? ` · ${usd(c.price[0])} / ${usd(c.price[1])}` : '';
  return `${c.source === 'guess' ? '≈ ' : ''}${TIER[c.tier]}${price}`;
}
function costTitle(c: ModelCost): string {
  if (c.source === 'local') return 'Runs on your own machine: no per-token cost';
  const per = c.price ? `${usd(c.price[0])} input / ${usd(c.price[1])} output per million tokens` : '';
  return c.source === 'config' ? `${per}, from [usage.prices] in config.toml`
    : c.source === 'list' ? `${per}: list price (snapshot); set [usage.prices] for your own numbers`
    : 'Guessed from the model name; add the model to [usage.prices] in config.toml for exact prices';
}

export function ConfigPage() {
  useTitle('Configuration');
  const q = useConfig();
  return <Async q={q}>{(d) => <ConfigEditor d={d} />}</Async>;
}

function ConfigEditor({ d }: { d: ConfigData }) {
  const [draft, setDraft] = useState<Draft>({});
  const llmQ = useLlm();
  const fields = useMemo(() => new Map(d.groups.flatMap((g) => g.fields).map((f) => [f.key, f])), [d]);
  const changed = Object.keys(draft).length;
  const overridden = [...fields.values()].filter((f) => f.overridden).length;

  const save = useAction(
    (values: Draft) => post<ConfigData>('/api/settings/config', { values }),
    {
      onSuccess: (data) => {
        queryClient.setQueryData(keys.config, data);
        setDraft({});
        toast('Configuration saved. It applies from the next run.', { type: 'success' });
      },
      invalidate: [keys.settings],
    },
  );

  useEffect(() => {  // Ctrl/Cmd+S saves; warn before closing the tab with unsaved changes
    const onKey = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key === 's') { e.preventDefault(); if (changed && !save.isPending) save.mutate(draft); }
    };
    const onUnload = (e: BeforeUnloadEvent) => { if (changed) e.preventDefault(); };
    window.addEventListener('keydown', onKey);
    window.addEventListener('beforeunload', onUnload);
    return () => { window.removeEventListener('keydown', onKey); window.removeEventListener('beforeunload', onUnload); };
  }, [changed, draft, save]);

  const current = (f: ConfigField) => (f.key in draft ? draft[f.key] ?? show(f.file_value) : show(f.value));
  const setKey = (rest: Draft, f: ConfigField, v: string | boolean): Draft =>
    same(v, show(f.value)) ? rest : { ...rest, [f.key]: v };
  const edit = (f: ConfigField, v: string | boolean) =>
    setDraft(({ [f.key]: _, ...rest }) => setKey(rest, f, v));
  const reset = (f: ConfigField) =>
    setDraft(({ [f.key]: _, ...rest }) => (f.overridden ? { ...rest, [f.key]: null } : rest));

  const providerField = fields.get('llm.provider');
  const providerId = providerField ? String(current(providerField)) : '';
  const provider = llmQ.data?.providers.find((p) => p.id === providerId);

  /** Changing provider also moves model fields that the new provider doesn't offer to its suggested models. */
  const changeProvider = (f: ConfigField, id: string, isReset = false) => {
    const next = llmQ.data?.providers.find((p) => p.id === id);
    let moved = 0;
    const { [f.key]: _, ...rest0 } = draft;
    let out: Draft = isReset ? (f.overridden ? { ...rest0, [f.key]: null } : rest0) : setKey(rest0, f, id);
    const ids = new Set(next?.models.map((m) => m.id));
    for (const k of next?.models.length ? MODEL_KEYS : []) {
      const mf = fields.get(k);
      const sug = next?.suggested[k];
      if (!mf || sug === undefined) continue;
      const cur = String(k in out ? out[k] ?? show(mf.file_value) : show(mf.value));
      if (cur === '' || ids.has(cur)) continue;
      const { [k]: __, ...rest } = out;
      out = setKey(rest, mf, sug);
      moved++;
    }
    setDraft(out);
    if (moved) toast(`Models changed to ${next?.label ?? id} defaults. Check them before saving.`, { type: 'info' });
  };

  return (
    <div className="p-settings">
      <div className="crumb"><Link to="/settings">← Settings</Link></div>
      <div className="page-h">
        <h1>Configuration <HelpTip id="config" label="How do app changes and config.toml work together?" /></h1>
        <span className="sub">
          Changes here override <code>config.toml</code> and apply without a restart. The file itself is not changed.
        </span>
        <span className="spacer" />
        <div className="pf-actions">
          <span className={`save-pill ${changed ? 'dirty' : 'clean'}`} role="status">
            <span className="dot" />
            {changed ? `Unsaved · ${changed} ${changed === 1 ? 'change' : 'changes'}`
              : overridden ? `${overridden} changed in the app` : 'All from config.toml'}
          </span>
          <button className="ghost" disabled={!changed} onClick={() => setDraft({})}>Revert</button>
          <button className="primary" disabled={!changed || save.isPending} onClick={() => save.mutate(draft)}>
            {save.isPending ? 'Saving…' : 'Save'}
          </button>
        </div>
      </div>

      <div className="cfg-groups">
        {d.groups.map((g) => (
          <section key={g.title} className="card cfg-group">
            <h3>{g.title}</h3>
            {g.fields.map((f) => {
              const v = current(f);
              const isReset = draft[f.key] === null;
              const fromApp = (f.overridden && !isReset) || (f.key in draft && !isReset && !same(v, show(f.file_value)));
              const only = f.only ? ([] as string[]).concat(f.only) : [];
              const off = only.length > 0 && providerId && !only.includes(providerId);
              const onlyText = `Only used with ${only.map((p) => PROVIDER_NAMES[p] ?? p).join(' and ')}.`;
              let input;
              if (f.key === 'llm.provider') {
                input = <ProviderSelect f={f} v={String(v)} llm={llmQ.data} loading={llmQ.isLoading}
                  onChange={(id) => changeProvider(f, id)} />;
              } else if (MODEL_KEYS.includes(f.key)) {
                input = <ModelSelect f={f} v={String(v)} provider={provider} loading={llmQ.isLoading}
                  onChange={(x) => edit(f, x)} />;
              } else {
                input = <Input f={f} v={v} disabled={!!off} onChange={(x) => edit(f, x)} />;
              }
              return (
                <div key={f.key} className={`cfg-row${f.key in draft ? ' edited' : ''}${off ? ' off' : ''}`}
                  title={off ? onlyText : undefined}>
                  <label htmlFor={`cfg-${f.key}`} className="cfg-l">
                    <span>{f.label}</span>
                    {f.help && <span className="muted small">{f.help}</span>}
                    {off && <span className="muted small">{onlyText}</span>}
                  </label>
                  <div className="cfg-in">
                    {input}
                    {f.unit && <span className="muted small">{f.unit}</span>}
                  </div>
                  <div className="cfg-src small">
                    {fromApp ? (
                      <>
                        <span className="cfg-tag" title={`config.toml: ${show(f.file_value) || '(empty)'}`}>changed here</span>
                        <button className="ghost small"
                          onClick={() => (f.key === 'llm.provider' ? changeProvider(f, String(f.file_value), true) : reset(f))}
                          title={`Back to config.toml: ${show(f.file_value) || '(empty)'}`}>Reset</button>
                      </>
                    ) : <span className="muted" title={f.key}>config.toml</span>}
                  </div>
                </div>
              );
            })}
            {g.fields.some((f) => f.key === 'llm.provider') && (
              <ProviderNotes llm={llmQ.data} providerId={providerId} />
            )}
          </section>
        ))}
      </div>
      <p className="muted small">
        Only in <code>{d.file}</code>: address and port, database path, cookies file, custom AI endpoints, embedding
        model and prices. API keys stay in <code>.env</code> (restart after changing it).
      </p>
    </div>
  );
}

function ProviderSelect({ f, v, llm, loading, onChange }: {
  f: ConfigField; v: string; llm?: LlmData; loading: boolean; onChange: (id: string) => void;
}) {
  if (!llm) {
    return <select id={`cfg-${f.key}`} disabled><option>{loading ? 'Checking providers…' : v}</option></select>;
  }
  return (
    <select id={`cfg-${f.key}`} value={v} onChange={(e) => onChange(e.target.value)} className="cfg-text">
      {llm.providers.map((p) => (
        <option key={p.id} value={p.id} disabled={!p.available && p.id !== v} title={p.reason ?? undefined}>
          {p.label}{p.available ? '' : ` (unavailable: ${p.reason})`}
        </option>
      ))}
    </select>
  );
}

/** Why providers are unavailable (disabled options can't show a tooltip in every browser), plus a re-check. */
function ProviderNotes({ llm, providerId }: { llm?: LlmData; providerId: string }) {
  const [busy, setBusy] = useState(false);
  if (!llm) return null;
  const off = llm.providers.filter((p) => !p.available);
  const cur = llm.providers.find((p) => p.id === providerId);
  const recheck = async () => {
    setBusy(true);
    try {
      queryClient.setQueryData(keys.llm, await get<LlmData>('/api/settings/llm', { refresh: true }));
    } catch (e) {
      toast((e as Error).message, { type: 'error' });
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className="cfg-notes small">
      {off.map((p) => <div key={p.id} className="muted"><b>{p.label}</b> unavailable: {p.reason}</div>)}
      {cur?.models_error && <div className="warn">{cur.models_error}. You can still type a model name.</div>}
      <button className="ghost small" disabled={busy} onClick={() => void recheck()}>
        {busy ? 'Checking…' : 'Check providers again'}
      </button>
    </div>
  );
}

function ModelSelect({ f, v, provider, loading, onChange }: {
  f: ConfigField; v: string; provider?: LlmProvider; loading: boolean; onChange: (v: string) => void;
}) {
  const id = `cfg-${f.key}`;
  const models = provider?.models ?? [];
  const known = models.find((m) => m.id === v);
  const [typing, setTyping] = useState(false);
  const free = typing || !models.length;
  const badge = known ? <CostBadge m={known} /> : null;
  if (free) {
    return (
      <span className="cfg-model">
        <input id={id} type="text" className="cfg-text" value={v} onChange={(e) => onChange(e.target.value)}
          placeholder={f.optional ? '(default)' : loading ? 'Loading models…' : 'model name'} />
        {models.length > 0 && <button className="ghost small" onClick={() => setTyping(false)}>List</button>}
        {badge}
      </span>
    );
  }
  return (
    <span className="cfg-model">
      <select id={id} className="cfg-text" value={v}
        onChange={(e) => (e.target.value === OTHER ? setTyping(true) : onChange(e.target.value))}>
        {f.optional && <option value="">(default)</option>}
        {v && !known && <option value={v}>{v} (not offered by {provider?.label ?? 'this provider'})</option>}
        {models.map((m) => <option key={m.id} value={m.id} title={costTitle(m.cost)}>{m.label} · {costText(m.cost)}</option>)}
        <option value={OTHER}>Other…</option>
      </select>
      {badge}
    </span>
  );
}

function CostBadge({ m }: { m: LlmModel }) {
  return <span className={`cfg-cost c-${m.cost.tier}`} title={costTitle(m.cost)}>{m.cost.source === 'guess' ? '≈ ' : ''}{m.cost.tier === 'free' ? 'free' : m.cost.tier}</span>;
}

function Input({ f, v, disabled, onChange }: {
  f: ConfigField; v: string | boolean; disabled?: boolean; onChange: (v: string | boolean) => void;
}) {
  const id = `cfg-${f.key}`;
  if (f.type === 'bool') {
    return (
      <label className="cfg-switch">
        <input id={id} type="checkbox" checked={v === true} disabled={disabled} onChange={(e) => onChange(e.target.checked)} />
        <span>{v ? 'On' : 'Off'}</span>
      </label>
    );
  }
  if (f.type === 'choice') {
    return (
      <select id={id} value={String(v)} disabled={disabled} onChange={(e) => onChange(e.target.value)}>
        {f.options?.map((o) => <option key={o} value={o}>{o}</option>)}
      </select>
    );
  }
  const num = f.type === 'int' || f.type === 'float';
  return (
    <input id={id} type={num ? 'number' : 'text'} value={String(v)} min={f.min} max={f.max} disabled={disabled}
      step={f.type === 'float' ? 'any' : 1} className={num ? 'cfg-num' : 'cfg-text'}
      placeholder={f.optional ? '(default)' : undefined} onChange={(e) => onChange(e.target.value)} />
  );
}
