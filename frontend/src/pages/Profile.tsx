// Interest profile editor: three buckets of rules plus "About me", saved as the Markdown the triage AI reads.
// A Markdown tab edits the same text directly. The suggestions panel proposes edits from the library; applying one
// only changes the draft, so nothing reaches triage until Save.
import { useEffect, useLayoutEffect, useMemo, useRef, useState, type CSSProperties, type FormEvent } from 'react';
import { Link } from 'react-router';

import { post } from '../api/client';
import { keys, queryClient, useAction, useLearnedProfile, useProfileSuggestions, useSettings } from '../api/queries';
import type { ProfileBucket, ProfileSuggestion, ProfileSuggestions } from '../api/types';
import { Async, Spinner, useTitle } from '../components/ui';
import { confirm } from '../lib/dialog';
import { ago, num } from '../lib/format';
import { kick, useLiveState } from '../lib/jobs';
import {
  applySuggestion, BUCKETS, newRule, normalize, parse, serialize, type BucketModel, type ProfileModel,
} from '../lib/profile';
import { toast } from '../lib/toast';
import { HelpTip } from '../guidance/HelpTip';
import '../styles/settings.css';

const LABEL: Record<ProfileBucket, string> = { watch: 'Watch', summary: 'Summary is enough', skip: 'Skip' };
const SHORT: Record<ProfileBucket, string> = { watch: 'Watch', summary: 'Summary', skip: 'Skip' };

/** What the triage AI does with each bucket, shown under its heading. */
const HINT: Record<ProfileBucket, string> = {
  watch: 'Matches lean towards watch: worth seeing as a video. The AI is strict here, so name what you mean.',
  summary: 'Matches lean towards summary: the information matters, but reading a summary is enough.',
  skip: 'Matches lean towards skip: topics, formats or creators you never want to spend time on.',
};

const EXAMPLES: Record<ProfileBucket, string[]> = {
  watch: ['Hands-on tutorials for what I am learning right now (e.g. Blender)', 'Live music performances and sessions',
    'Craft and build videos where the process is the point'],
  summary: ['Tech news and product announcements', 'Long interviews and podcasts: the ideas, not the faces',
    'Explainers that are mostly someone talking to camera'],
  skip: ['Reaction videos and drama', '"Top 10" lists and compilations', 'Crypto, trading and get-rich content'],
};

const ABOUT_PLACEHOLDER = 'e.g. Product designer, learning modular synths and Blender this year. I prefer deep dives to ' +
  'quick takes, and rarely have more than 40 minutes at a time.';

type Mode = 'form' | 'md';
type Drag = { from: ProfileBucket; id: string } | null;

export function ProfilePage() {
  useTitle('Interest profile');
  const q = useSettings();
  return <Async q={q}>{(d) => <ProfileEditor saved={d.profile} />}</Async>;
}

function ProfileEditor({ saved }: { saved: string }) {
  const [mode, setMode] = useState<Mode>('form');
  const [model, setModel] = useState<ProfileModel>(() => parse(saved));
  const [raw, setRaw] = useState(saved);
  const [flash, setFlash] = useState<string | null>(null);
  // side panel: open suggestions first when there are any, else what the AI learned
  const nSugg = useProfileSuggestions().data?.items.length ?? 0;
  const [pickedTab, setTab] = useState<'sugg' | 'learned' | 'tips' | null>(null);
  const tab = pickedTab ?? (nSugg > 0 ? 'sugg' : 'learned');
  const current =mode === 'md' ? raw : serialize(model);
  const dirty = useMemo(() => normalize(current) !== normalize(saved), [current, saved]);
  // which sections differ from the saved profile (editor mode only; the Markdown tab has no sections)
  const savedModel = useMemo(() => parse(saved), [saved]);
  const edited = useMemo(() => {
    const sig = (k: BucketModel) => JSON.stringify([k.notes.trim(), k.rules.map((r) => r.text.trim()).filter(Boolean)]);
    const e: Record<string, boolean> = {
      about: model.about.trim() !== savedModel.about.trim(),
      extra: model.extra.trim() !== savedModel.extra.trim(),
    };
    for (const b of BUCKETS) e[b] = sig(model.buckets[b]) !== sig(savedModel.buckets[b]);
    return e;
  }, [model, savedModel]);
  const editedCount = mode === 'form' ? Object.values(edited).filter(Boolean).length : 0;

  const save = useAction(() => post('/api/settings/profile', { profile: current }), {
    onSuccess: () => toast('Profile saved', { type: 'success' }),
    invalidate: [keys.settings],
  });

  useEffect(() => {  // Ctrl/Cmd+S saves; warn before closing the tab with unsaved changes
    const onKey = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key === 's') { e.preventDefault(); if (dirty && !save.isPending) save.mutate(); }
    };
    const onUnload = (e: BeforeUnloadEvent) => { if (dirty) e.preventDefault(); };
    window.addEventListener('keydown', onKey);
    window.addEventListener('beforeunload', onUnload);
    return () => { window.removeEventListener('keydown', onKey); window.removeEventListener('beforeunload', onUnload); };
  }, [dirty, save]);

  useEffect(() => {
    if (!flash) return;
    const t = setTimeout(() => setFlash(null), 2500);
    return () => clearTimeout(t);
  }, [flash]);

  const switchMode = (m: Mode) => {
    if (m === mode) return;
    if (m === 'md') setRaw(serialize(model));
    else setModel(parse(raw));
    setMode(m);
  };
  const revert = () => { setModel(parse(saved)); setRaw(saved); };

  const setBucket = (b: ProfileBucket, fn: (k: BucketModel) => BucketModel) =>
    setModel((m) => ({ ...m, buckets: { ...m.buckets, [b]: fn(m.buckets[b]) } }));
  const moveRule = (from: ProfileBucket, id: string, to: ProfileBucket, beforeId?: string) =>
    setModel((m) => {
      const rule = m.buckets[from].rules.find((r) => r.id === id);
      if (!rule || beforeId === id) return m;
      const buckets = { ...m.buckets, [from]: { ...m.buckets[from], rules: m.buckets[from].rules.filter((r) => r.id !== id) } };
      const rules = [...buckets[to].rules];
      const at = beforeId ? rules.findIndex((r) => r.id === beforeId) : -1;
      rules.splice(at < 0 ? rules.length : at, 0, rule);
      return { ...m, buckets: { ...buckets, [to]: { ...buckets[to], rules } } };
    });

  const applyOne = async (s: ProfileSuggestion, option?: number) => {
    const base = mode === 'md' ? parse(raw) : model;
    const r = applySuggestion(base, s, option);
    if ('error' in r) return toast(r.error, { type: 'warning' });
    if (mode === 'md') setRaw(serialize(r.model)); else setModel(r.model);
    setFlash(r.flash);
    await resolveSuggestion(s.id);
    const changed = r.model !== base;
    toast(changed ? 'Changed in the draft. Save to use it for triage.' : 'Nothing to change: the draft already has it.',
      { type: changed ? 'success' : 'info' });
  };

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
      <div className="page-h">
        <h1>Interest profile <HelpTip id="profile" label="How is the profile used?" /></h1>
        <span className="sub">The triage AI reads this for every batch of videos.</span>
        <span className="spacer" />
        <div className="pf-actions">
          <div className="seg" role="tablist" aria-label="Editor mode">
            <button role="tab" aria-selected={mode === 'form'} className={mode === 'form' ? 'primary' : ''} onClick={() => switchMode('form')}>Editor</button>
            <button role="tab" aria-selected={mode === 'md'} className={mode === 'md' ? 'primary' : ''} onClick={() => switchMode('md')}>Markdown</button>
          </div>
          <span className={`save-pill ${dirty ? 'dirty' : 'clean'}`} role="status">
            <span className="dot" />
            {dirty ? `Unsaved${editedCount ? ` · ${editedCount} ${editedCount === 1 ? 'section' : 'sections'}` : ' changes'}` : 'Saved'}
          </span>
          <button className="ghost" disabled={!dirty} onClick={revert}>Revert</button>
          <button className="primary" disabled={!dirty || save.isPending} onClick={() => save.mutate()}>
            {save.isPending ? 'Saving…' : 'Save'}
          </button>
        </div>
      </div>
      <div className="editor-layout">
        {mode === 'md' ? (
          <textarea className="profile-ed" spellCheck={false} value={raw} onChange={(e) => setRaw(e.target.value)}
            aria-label="Interest profile (Markdown)" />
        ) : (
          <div className="pf" data-tour="profile.editor">
            <AboutCard value={model.about} flash={flash === 'about'} edited={edited.about}
              onChange={(about) => setModel((m) => ({ ...m, about }))} />
            {BUCKETS.map((b) => (
              <BucketCard key={b} b={b} k={model.buckets[b]} flash={flash} edited={edited[b]}
                onChange={(fn) => setBucket(b, fn)} onMove={moveRule} />
            ))}
            {model.extra && (
              <section className={`pf-card${edited.extra ? ' edited' : ''}`}>
                <header><h3>Other sections</h3>{edited.extra && <EditedTag />}<span className="muted small">kept as written</span></header>
                <p className="pf-hint">Sections that are not About me, Watch, Summary or Skip. The AI reads them too.</p>
                <textarea className="mono" rows={Math.min(14, model.extra.split('\n').length + 1)} value={model.extra}
                  onChange={(e) => setModel((m) => ({ ...m, extra: e.target.value }))} aria-label="Other sections" />
              </section>
            )}
          </div>
        )}
        <aside className="pf-side">
          <div className="seg pf-tabs" role="tablist" aria-label="Side panel">
            <button role="tab" aria-selected={tab === 'sugg'} className={tab === 'sugg' ? 'primary' : ''}
              data-tour="profile.suggestions" onClick={() => setTab('sugg')}>
              Suggestions{nSugg > 0 && <span className="pf-tab-n">{nSugg}</span>}
            </button>
            <button role="tab" aria-selected={tab === 'learned'} className={tab === 'learned' ? 'primary' : ''}
              data-tour="profile.learned" onClick={() => setTab('learned')}>AI learned</button>
            <button role="tab" aria-selected={tab === 'tips'} className={tab === 'tips' ? 'primary' : ''}
              onClick={() => setTab('tips')}>Tips</button>
          </div>
          <div className="pf-side-body" role="tabpanel">
            {tab === 'sugg' ? <SuggestionsPanel onApply={applyOne} />
              : tab === 'learned' ? <LearnedPanel />
                : (
                  <section className="panel-card tips">
                    <header><h3>How it is used</h3></header>
                    <ul className="small">
                      <li>Sent word for word to the triage AI with every batch.</li>
                      <li>Be concrete: name topics, formats and creators.</li>
                      <li>Channel ratings are added on their own; no need to list channels you rated.</li>
                      <li>Where <b>AI learned</b> disagrees with these rules, your rules win.</li>
                      <li>Drag rules between sections, or use the arrows. <kbd>Ctrl</kbd> + <kbd>S</kbd> saves.</li>
                    </ul>
                  </section>
                )}
          </div>
          <section className="panel-card pf-retriage">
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

// ── one bucket ──

const drag: { current: Drag } = { current: null };  // the rule being dragged (one drag at a time, page-wide)

// ── about me: read view (clamped, Show more) until you press Edit ──

const ABOUT_LINES = 10;

function AboutCard({ value, flash, edited, onChange }: {
  value: string; flash: boolean; edited: boolean; onChange: (v: string) => void;
}) {
  const [editing, setEditing] = useState(false);
  const [more, setMore] = useState(false);
  const lines = value.split('\n').length;
  const showEditor = editing || !value.trim();
  const textRef = useRef<HTMLDivElement>(null);
  const [long, setLong] = useState(false);
  useLayoutEffect(() => {  // Show more only when the text really is cut off
    const el = textRef.current;
    if (el && !more) setLong(el.scrollHeight > el.clientHeight + 2);
  }, [value, showEditor, more]);
  return (
    <section className={`pf-card pf-about${flash ? ' flash' : ''}${edited ? ' edited' : ''}`}>
      <header>
        <h3>About me</h3>{edited && <EditedTag />}
        <span className="muted small">optional</span>
        {value.trim() && (
          <button className="ghost small" onClick={() => setEditing((e) => !e)}>{editing ? 'Done' : 'Edit'}</button>
        )}
      </header>
      <p className="pf-hint">Context the AI cannot see in the videos: what you do, what you are learning, how much time you have.</p>
      {showEditor ? (
        <textarea rows={Math.min(30, Math.max(6, lines + 1))} value={value} placeholder={ABOUT_PLACEHOLDER}
          autoFocus={editing} onChange={(e) => onChange(e.target.value)} aria-label="About me" />
      ) : (
        <>
          <div ref={textRef} className={`pf-about-text${more ? '' : ' clamp'}${long && !more ? ' cut' : ''}`}
            style={{ '--lines': ABOUT_LINES } as CSSProperties}
            title="Click to edit" onClick={() => setEditing(true)}>{value}</div>
          {long && (
            <button className="ghost small pf-more" onClick={() => setMore((m) => !m)}>{more ? 'Show less' : 'Show more'}</button>
          )}
        </>
      )}
    </section>
  );
}

const EditedTag = () => <span className="edited-tag" title="Changed since the last save">Edited</span>;

function BucketCard({ b, k, flash, edited, onChange, onMove }: {
  b: ProfileBucket; k: BucketModel; flash: string | null; edited: boolean;
  onChange: (fn: (k: BucketModel) => BucketModel) => void;
  onMove: (from: ProfileBucket, id: string, to: ProfileBucket, beforeId?: string) => void;
}) {
  const [text, setText] = useState('');
  const [over, setOver] = useState(false);
  const others = BUCKETS.filter((x) => x !== b);
  const add = (t: string) => {
    if (!t.trim()) return;
    onChange((x) => ({ ...x, rules: [...x.rules, newRule(t.trim())] }));
  };
  const submit = (e: FormEvent) => { e.preventDefault(); add(text); setText(''); };
  const drop = (beforeId?: string) => {
    const d = drag.current;
    drag.current = null;
    setOver(false);
    if (d) onMove(d.from, d.id, b, beforeId);
  };

  return (
    <section className={`pf-card t-${b}${over ? ' over' : ''}${edited ? ' edited' : ''}`}
      onDragOver={(e) => { if (drag.current) { e.preventDefault(); setOver(true); } }}
      onDragLeave={(e) => { if (!e.currentTarget.contains(e.relatedTarget as Node)) setOver(false); }}
      onDrop={(e) => { e.preventDefault(); drop(); }}>
      <header>
        <span className="sw" />
        <h3>{LABEL[b]}</h3>
        {edited && <EditedTag />}
        <span className="muted small">{k.rules.length} {k.rules.length === 1 ? 'rule' : 'rules'}</span>
      </header>
      <p className="pf-hint">{HINT[b]}</p>
      {k.notes && (
        <textarea className="pf-notes" rows={Math.min(6, k.notes.split('\n').length + 1)} value={k.notes}
          onChange={(e) => onChange((x) => ({ ...x, notes: e.target.value }))} aria-label={`${LABEL[b]} notes`} />
      )}
      {k.rules.length > 0 && (
        <ul className="rules">
          {k.rules.map((r) => (
            <li key={r.id} className={flash === r.id ? 'flash' : ''} draggable
              onDragStart={(e) => { drag.current = { from: b, id: r.id }; e.dataTransfer.effectAllowed = 'move'; }}
              onDragEnd={() => { drag.current = null; setOver(false); }}
              onDrop={(e) => { e.preventDefault(); e.stopPropagation(); drop(r.id); }}
              ref={flash === r.id ? (el) => el?.scrollIntoView({ block: 'nearest', behavior: 'smooth' }) : undefined}>
              <span className="grip" aria-hidden="true">⋮⋮</span>
              <input value={r.text} aria-label="Rule"
                onChange={(e) => onChange((x) => ({ ...x, rules: x.rules.map((y) => (y.id === r.id ? { ...y, text: e.target.value } : y)) }))}
                onKeyDown={(e) => {
                  if (e.key === 'Backspace' && !r.text) { e.preventDefault(); onChange((x) => ({ ...x, rules: x.rules.filter((y) => y.id !== r.id) })); }
                }} />
              <span className="r-acts">
                {others.map((o) => (
                  <button key={o} className={`mv t-${o}`} title={`Move to ${LABEL[o]}`} onClick={() => onMove(b, r.id, o)}>
                    <span className="sw" />→ {SHORT[o]}
                  </button>
                ))}
                <button className="del" title="Delete rule" aria-label="Delete rule"
                  onClick={() => onChange((x) => ({ ...x, rules: x.rules.filter((y) => y.id !== r.id) }))}>×</button>
              </span>
            </li>
          ))}
        </ul>
      )}
      {k.rules.length === 0 && (
        <div className="pf-ghosts">
          <span className="muted small">For example:</span>
          {EXAMPLES[b].map((ex) => (
            <button key={ex} className="ghost-rule" onClick={() => add(ex)} title="Add this, then make it yours">+ {ex}</button>
          ))}
        </div>
      )}
      <form className="add-rule" onSubmit={submit}>
        <input value={text} onChange={(e) => setText(e.target.value)} aria-label={`Add a ${LABEL[b]} rule`}
          placeholder={`Add a rule, e.g. ${EXAMPLES[b][k.rules.length % EXAMPLES[b].length]}`} />
        <button type="submit" disabled={!text.trim()}>Add</button>
      </form>
    </section>
  );
}

// ── what the AI learned ──

const LEARNED_EVIDENCE: [string, string][] = [
  ['rated_videos', 'rated videos'], ['video_comments', 'video comments'], ['rated_channels', 'rated channels'],
  ['channel_comments', 'channel comments'], ['playlists', 'playlists'], ['watched', 'watched videos'],
];

function LearnedPanel() {
  const q = useLearnedProfile();
  const live = useLiveState();
  const running = !!live.data?.jobs.some((j) => j.key === 'taste' && j.state === 'running');
  const aiOn = live.data?.ai_on ?? true;
  const [open, setOpen] = useState(false);
  const generate = async () => {
    try {
      const r = await post<{ started: boolean }>('/api/settings/profile/learned', {});
      if (!r.started) toast('Already learning', { type: 'warning' });
      kick();
    } catch (e) {
      toast((e as Error).message, { type: 'error' });
    }
  };
  const d = q.data;
  const ev = d ? LEARNED_EVIDENCE.filter(([k]) => d.evidence[k]).map(([k, l]) => `${num(d.evidence[k])} ${l}`) : [];
  const a = d?.agreement.all;

  return (
    <section className="panel-card learned">
      <header>
        <h3>What the AI learned</h3>
        <HelpTip id="learned-profile" />
        {d?.generated_at && !running && <span className="muted small">{ago(d.generated_at)}</span>}
      </header>
      {d && !d.enabled ? (
        <p className="muted small">Learning is off (<Link to="/settings/config">Configure</Link> → Learn from your ratings).</p>
      ) : running ? (
        <p className="muted small"><Spinner inline /> Reading your ratings, comments, playlists and history…</p>
      ) : !d?.text ? (
        <p className="muted small">
          Built from your video and channel ratings, your comments, your playlists and how far you get into videos.
          Triage reads it next to this profile. It updates by itself, at most once a day, after your data changes.
        </p>
      ) : (
        <>
          <div className={`md small learned-text${open ? '' : ' clamp'}`} dangerouslySetInnerHTML={{ __html: d.html }} />
          <button className="ghost small" onClick={() => setOpen((o) => !o)}>{open ? 'Show less' : 'Show all'}</button>
          {d.stale && <p className="muted small">Your data changed since; it updates with the next triage (at most daily).</p>}
        </>
      )}
      {a && a.rated > 0 && (
        <p className="muted small" title="AI verdicts made before you rated the video. 7-10 fits watch, 5-6 summary, 0-4 skip.">
          Agrees with your ratings: {Math.round((100 * a.agree) / a.rated)}% of {a.rated} videos · big misses: {a.big_miss}
        </p>
      )}
      {d?.enabled && !running && (
        <div className="sugg-foot">
          <button disabled={!aiOn} onClick={() => void generate()}>{d.text ? 'Update now' : 'Learn now'}</button>
          <span className="muted small">{aiOn ? 'One LLM call (summary model)' : 'AI is switched off'}</span>
        </div>
      )}
      {ev.length > 0 && !running && <p className="panel-foot">Based on {ev.join(', ')}.</p>}
    </section>
  );
}

// ── suggestions ──

async function resolveSuggestion(id: string) {
  queryClient.setQueryData<ProfileSuggestions>(keys.profileSuggestions,
    (d) => d && { ...d, items: d.items.filter((s) => s.id !== id) });
  try {
    await post(`/api/settings/profile/suggestions/${id}/resolve`, {});
  } finally {
    void queryClient.invalidateQueries({ queryKey: keys.settings, exact: true });
  }
}

const EVIDENCE: [string, string][] = [
  ['history_titles', 'watched titles'], ['history_channels', 'top channels'], ['rated_channels', 'rated channels'],
  ['own_verdicts', 'of your verdicts'], ['watched_despite', 'watched-anyway videos'], ['watch_later', 'Watch Later'],
];

function SuggestionsPanel({ onApply }: { onApply: (s: ProfileSuggestion, option?: number) => Promise<unknown> }) {
  const q = useProfileSuggestions();
  const live = useLiveState();
  const running = !!live.data?.jobs.some((j) => j.key === 'profile_suggest' && j.state === 'running');
  const aiOn = live.data?.ai_on ?? true;
  const generate = async () => {
    try {
      const r = await post<{ started: boolean }>('/api/settings/profile/suggestions', {});
      if (!r.started) toast('Suggestions are already being prepared', { type: 'warning' });
      kick();
    } catch (e) {
      toast((e as Error).message, { type: 'error' });
    }
  };

  const d = q.data;
  const items = d?.items ?? [];
  const evidence = d ? EVIDENCE.filter(([k]) => d.evidence[k]).map(([k, l]) => `${num(d.evidence[k])} ${l}`) : [];

  return (
    <section className="panel-card sugg">
      <header>
        <h3>Suggestions</h3>
        {d?.generated_at && !running && <span className="muted small">{ago(d.generated_at)}</span>}
      </header>
      {running ? (
        <p className="muted small"><Spinner inline /> Reading your history, ratings and feed…</p>
      ) : !d?.generated_at ? (
        <p className="muted small">
          The AI compares this profile with your watch history, channel ratings, the verdicts you set yourself, the feed
          and Watch Later, then suggests edits and asks about unclear cases.
        </p>
      ) : items.length === 0 ? (
        <p className="muted small">No open suggestions. Refresh after your history or ratings change.</p>
      ) : (
        <ul className="sugg-list">
          {items.map((s) => <SuggestionItem key={s.id} s={s} onApply={onApply} />)}
        </ul>
      )}
      {!running && (
        <div className="sugg-foot">
          <button disabled={!aiOn} onClick={() => void generate()}>{d?.generated_at ? 'Refresh suggestions' : 'Get suggestions'}</button>
          <span className="muted small">{aiOn ? 'One LLM call (summary model)' : 'AI is switched off'}</span>
        </div>
      )}
      {evidence.length > 0 && !running && <p className="panel-foot">Based on {evidence.join(', ')}.</p>}
    </section>
  );
}

function SuggestionItem({ s, onApply }: { s: ProfileSuggestion; onApply: (s: ProfileSuggestion, option?: number) => Promise<unknown> }) {
  const [busy, setBusy] = useState(false);
  const run = async (option?: number) => {
    setBusy(true);
    try { await onApply(s, option); } finally { setBusy(false); }
  };
  const dismiss = async () => {
    setBusy(true);
    try { await resolveSuggestion(s.id); } catch (e) { toast((e as Error).message, { type: 'error' }); setBusy(false); }
  };
  const tone = s.kind === 'remove' ? s.from : s.bucket === 'about' || !s.bucket ? 'accent' : s.bucket;
  const head = s.kind === 'add' ? `Add to ${SHORT[s.bucket as ProfileBucket]}`
    : s.kind === 'move' ? `Move ${SHORT[s.from!]} → ${SHORT[s.bucket as ProfileBucket]}`
      : s.kind === 'remove' ? `Remove from ${SHORT[s.from!]}`
        : s.kind === 'about' ? 'Add to About me' : 'Question';
  return (
    <li className={`sugg-item t-${tone ?? 'accent'}`}>
      <div className="s-head"><span className="sw" />{head}</div>
      {s.kind === 'question' ? <p className="s-q">{s.question}</p>
        : s.kind === 'move' && s.rule && s.rule !== s.existing ? <p className="s-r"><s>{s.existing}</s> {s.rule}</p>
          : <p className={`s-r${s.kind === 'remove' ? ' s-del' : ''}`}>{s.rule || s.existing}</p>}
      {s.why && <p className="s-why">{s.why}</p>}
      <div className="s-acts">
        {s.kind === 'question'
          ? s.options.map((o, i) => (
            <button key={i} className={`s-opt t-${o.bucket || 'accent'}`} disabled={busy} onClick={() => void run(i)}
              title={o.bucket ? `Adds “${o.rule}” to ${LABEL[o.bucket]}` : 'Adds nothing'}>
              {o.bucket && <span className="sw" />}{o.label}
            </button>
          ))
          : <button className="primary" disabled={busy} onClick={() => void run()}>{s.kind === 'remove' ? 'Remove' : s.kind === 'move' ? 'Move' : 'Add'}</button>}
        <button className="ghost" disabled={busy} onClick={() => void dismiss()}>Dismiss</button>
      </div>
    </li>
  );
}
