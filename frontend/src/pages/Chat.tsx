import { useEffect, useRef, useState, type FormEvent, type KeyboardEvent, type ReactNode } from 'react';

import { useMutation, useQuery } from '@tanstack/react-query';
import { Link, useNavigate, useParams } from 'react-router';

import { get, post } from '../api/client';
import { keys, queryClient } from '../api/queries';
import type { ChatDetail, ChatOptions, ChatPrompt, ChatPrompts, ChatSession, ChatToolCall } from '../api/types';
import { Icon, type IconName } from '../components/Icon';
import { ErrorBox, Spinner, useTitle } from '../components/ui';
import { confirm } from '../lib/dialog';
import { agoUnix } from '../lib/format';
import { useLiveState } from '../lib/jobs';
import { toast } from '../lib/toast';
import '../styles/chat.css';

// What the assistant is doing, in words (tools.CHAT_TOOLS)
const TOOL_VERB: Record<string, string> = {
  search_videos: 'Searching videos',
  semantic_search: 'Searching by meaning',
  search_transcripts: 'Searching transcripts',
  get_video: 'Reading video details',
  get_transcript: 'Reading a transcript',
  list_playlists: 'Listing playlists',
  get_profile: 'Reading your profile',
  get_channel_ratings: 'Checking channel ratings',
  propose_changes: 'Proposing Watch Later changes',
  list_pending_changes: 'Checking pending changes',
  save_output: 'Saving to Outputs',
  search_help: 'Looking up help',
};

const PROMPT_ICON: Record<ChatPrompt['icon'], IconName> = {
  watch: 'sub', summary: 'list', plan: 'playlists', search: 'search', cleanup: 'wl', history: 'history',
};

/** "Searching transcripts: synth sound design" — what the tool does plus its first text argument. */
function toolLabel(t: ChatToolCall): string {
  const arg = Object.values(t.input ?? {}).find((v) => typeof v === 'string' && v) as string | undefined;
  const verb = TOOL_VERB[t.name] ?? t.name;
  return arg ? `${verb}: ${arg.length > 60 ? arg.slice(0, 57) + '…' : arg}` : verb;
}

/** Sessions grouped by last activity: Today, Yesterday, Previous 7 days, Older. */
function groupSessions(list: ChatSession[]): [string, ChatSession[]][] {
  const start = new Date();
  start.setHours(0, 0, 0, 0);
  const day = 86400000;
  const label = (iso: string) => {
    const t = new Date(iso).getTime();
    if (Number.isNaN(t)) return 'Older';
    if (t >= start.getTime()) return 'Today';
    if (t >= start.getTime() - day) return 'Yesterday';
    if (t >= start.getTime() - 7 * day) return 'Previous 7 days';
    return 'Older';
  };
  const groups: [string, ChatSession[]][] = [];
  for (const s of list) {
    const l = label(s.updated_at);
    const g = groups.find(([k]) => k === l);
    if (g) g[1].push(s);
    else groups.push([l, [s]]);
  }
  return groups;
}

// Conversations are stored on the server and replies run there in the background: the page only shows state, so a
// reload or a visit to another page loses nothing, and an answer in progress keeps showing its steps.
export function ChatPage() {
  const params = useParams();
  const id = params.id ? Number(params.id) : null;
  const navigate = useNavigate();
  const aiOn = useLiveState().data?.ai_on ?? true;

  const chats = useQuery({
    queryKey: keys.chats,
    queryFn: () => get<ChatSession[]>('/api/chats'),
    refetchInterval: (q) => (q.state.data?.some((s) => s.running) ? 3000 : false),
  });
  const chat = useQuery({
    queryKey: keys.chat(id ?? 0),
    queryFn: () => get<ChatDetail>(`/api/chats/${id}`),
    enabled: id !== null,
    staleTime: 0,
    refetchInterval: (q) => (q.state.data?.running ? 500 : false),
  });
  const data = id !== null ? chat.data : undefined;
  const running = data?.running ?? null;
  useTitle(data?.title ?? 'Chat');

  const [text, setText] = useState('');
  const [sending, setSending] = useState(false);
  // model and effort for a chat not started yet; a started chat keeps its own on the server
  const [draft, setDraft] = useState<Choice>({ model: '', effort: '' });
  const choice: Choice = id === null ? draft : { model: data?.model ?? '', effort: data?.effort ?? '' };
  const busy = sending || !!running;

  // a reply just finished: the list's order and running dots change
  const wasRunning = useRef(false);
  useEffect(() => {
    if (wasRunning.current && !running) void queryClient.invalidateQueries({ queryKey: keys.chats });
    wasRunning.current = !!running;
  }, [running]);

  const end = useRef<HTMLDivElement>(null);
  // Block body: newer browsers return a Promise from scrollIntoView, which React would treat as the cleanup.
  useEffect(() => {
    end.current?.scrollIntoView({ block: 'nearest' });
  }, [data?.messages.length, running?.tools.length, running?.html.length, id]);

  const send = async (q: string) => {
    q = q.trim();
    if (!q || busy) return;
    setSending(true);
    try {
      if (id === null) {
        const r = await post<{ id: number }>('/api/chats', { text: q, ...draft });
        navigate(`/chat/${r.id}`, { replace: true });
      } else {
        await post(`/api/chats/${id}/messages`, { text: q });
        await queryClient.invalidateQueries({ queryKey: keys.chat(id) });
      }
      setText('');
      void queryClient.invalidateQueries({ queryKey: keys.chats });
    } catch (err) {
      toast((err as Error).message, { type: 'error', title: 'Chat failed' });
    } finally {
      setSending(false);
    }
  };

  const choose = async (c: Choice) => {
    if (id === null) {
      setDraft(c);
      return;
    }
    const key = keys.chat(id);
    queryClient.setQueryData<ChatDetail>(key, (d) => (d ? { ...d, ...c } : d));
    try {
      await post(`/api/chats/${id}/options`, c);
    } catch (err) {
      toast((err as Error).message, { type: 'error', title: "Couldn't change the model" });
    }
    void queryClient.invalidateQueries({ queryKey: key });
  };

  const remove = async () => {
    if (id === null) return;
    if (!(await confirm({ title: 'Delete chat?', message: data?.title ?? '', ok: 'Delete', danger: true }))) return;
    try {
      await post(`/api/chats/${id}/delete`);
      queryClient.removeQueries({ queryKey: keys.chat(id) });
      void queryClient.invalidateQueries({ queryKey: keys.chats });
      navigate('/chat');
    } catch (err) {
      toast((err as Error).message, { type: 'error' });
    }
  };

  const composer = (
    <Composer value={text} onChange={setText} onSend={() => void send(text)} busy={busy} disabled={!aiOn}
      autoFocus placeholder={id === null ? 'Ask anything about your library…' : 'Ask a follow-up…'}
      options={<ModelPicker value={choice} onChange={(c) => void choose(c)} disabled={id !== null && !data} />} />
  );

  return (
    <div className="p-chat">
      <aside className="sessions" aria-label="Conversations">
        <Link className="new btn" to="/chat"><Icon name="plus" /> New chat</Link>
        <div className="list">
          {groupSessions(chats.data ?? []).map(([label, list]) => (
            <section key={label}>
              <h4>{label}</h4>
              {list.map((s) => (
                <Link key={s.id} to={`/chat/${s.id}`} className={s.id === id ? 'on' : ''} title={s.title}>
                  <span className="t">{s.title}</span>
                  {s.running && <Spinner />}
                </Link>
              ))}
            </section>
          ))}
          {chats.data?.length === 0 && <p className="muted small empty">Your conversations will show up here.</p>}
        </div>
      </aside>

      <section className="conv">
        {id !== null && chat.error ? (
          <div className="pad"><ErrorBox error={chat.error} /></div>
        ) : id === null ? (
          <div className="welcome">
            <div className="hero">
              <h1>What do you want to know?</h1>
              <p className="muted">
                Ask about your videos, Watch Later, playlists and history. The assistant searches titles, transcripts and
                summaries, can save plans to <Link to="/outputs">Outputs</Link> and propose Watch Later changes for you to
                approve. It never touches your YouTube account on its own.
              </p>
            </div>
            {composer}
            {!aiOn && <AiOff />}
            <Suggestions aiOn={aiOn} disabled={busy} onPick={(p) => void send(p.prompt)} />
          </div>
        ) : (
          <>
            <header className="head">
              <b className="title" title={data?.title}>{data?.title ?? '…'}</b>
              <button type="button" className="ghost icon small" onClick={() => void remove()} disabled={!data || !!running}
                title="Delete this chat" aria-label="Delete this chat"><Icon name="trash" /></button>
            </header>
            <div className="log">
              <div className="inner">
                {data?.messages.map((m) => m.role === 'user' ? (
                  <div key={m.id} className="msg user"><span className="bubble">{m.content}</span></div>
                ) : (
                  <div key={m.id} className="msg assistant">
                    <span className="av"><Icon name="sparkle" /></span>
                    <div className="body">
                      {!!m.tools.length && (
                        <details className="tools">
                          <summary>Used {m.tools.length} {m.tools.length === 1 ? 'step' : 'steps'}</summary>
                          <ul>{m.tools.map((t, i) => <li key={i}>{toolLabel(t)}</li>)}</ul>
                        </details>
                      )}
                      <div className="md" dangerouslySetInnerHTML={{ __html: m.html }} />
                      <div className="msg-acts">
                        {m.model && <span className="by" title="The model that wrote this answer">{m.model}</span>}
                        <button type="button" className="ghost small" title="Copy as Markdown"
                          onClick={() => void navigator.clipboard.writeText(m.content)
                            .then(() => toast('Copied', { type: 'success', ms: 1500 }))}>
                          <Icon name="copy" /> Copy
                        </button>
                      </div>
                    </div>
                  </div>
                ))}
                {(running || (sending && id !== null)) && (
                  <div className="msg assistant live">
                    <span className="av"><Icon name="sparkle" /></span>
                    <div className="body">
                      <div className="status">
                        <span className="dots"><i /><i /><i /></span>
                        {running?.tools.length ? toolLabel(running.tools[running.tools.length - 1]) : 'Thinking'}
                        {!!running && <span className="muted"> · {running.elapsed}s</span>}
                      </div>
                      {running?.html && <div className="md" dangerouslySetInnerHTML={{ __html: running.html }} />}
                    </div>
                  </div>
                )}
                <div ref={end} />
              </div>
            </div>
            <div className="foot">
              {!aiOn && <AiOff />}
              {composer}
            </div>
          </>
        )}
      </section>
    </div>
  );
}

function AiOff() {
  return <p className="muted small ai-off"><b>AI is switched off.</b> Turn it on in the top bar to chat.</p>;
}

type Choice = { model: string; effort: string };  // '' = the default from Settings → Configure

const TIER: Record<string, string> = { low: '$', mid: '$$', high: '$$$', free: 'free' };

/** Model and effort for this conversation's next replies. Only the current provider's models: the provider itself
 *  is chosen in Settings → Configure. Effort is hidden where the provider takes none (Ollama, other servers). */
function ModelPicker({ value, onChange, disabled }: { value: Choice; onChange: (c: Choice) => void; disabled?: boolean }) {
  const q = useQuery({ queryKey: ['chat-options'], queryFn: () => get<ChatOptions>('/api/chats/options'), staleTime: 300000 });
  const o = q.data;
  if (!o) return null;
  const models = o.models.some((m) => m.id === value.model) || !value.model
    ? o.models : [{ id: value.model, label: value.model, tier: 'mid' as const }, ...o.models];
  return (
    <span className="opts" data-tour="chat.model">
      <select aria-label="Model" value={value.model} disabled={disabled}
        title={o.models_error ?? 'The model for the next answers in this chat'}
        onChange={(e) => onChange({ ...value, model: e.target.value })}>
        <option value="">Default ({o.default_model})</option>
        {models.filter((m) => m.id !== o.default_model).map((m) => (
          <option key={m.id} value={m.id}>{m.label}{TIER[m.tier] ? ` · ${TIER[m.tier]}` : ''}</option>
        ))}
      </select>
      {!!o.efforts.length && (
        <select aria-label="Effort" value={value.effort} disabled={disabled}
          title="How long the model thinks before answering: higher is better at multi-step questions, slower and dearer"
          onChange={(e) => onChange({ ...value, effort: e.target.value })}>
          <option value="">Effort: default ({o.default_effort})</option>
          {o.efforts.map((x) => <option key={x} value={x}>Effort: {x}</option>)}
        </select>
      )}
    </span>
  );
}

/** Rounded input that grows with the text; Enter sends, Shift+Enter adds a line. */
function Composer({ value, onChange, onSend, busy, disabled, placeholder, autoFocus, options }: {
  value: string;
  onChange: (v: string) => void;
  onSend: () => void;
  busy: boolean;
  disabled: boolean;
  placeholder: string;
  autoFocus?: boolean;
  options?: ReactNode;
}) {
  const ref = useRef<HTMLTextAreaElement>(null);
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    el.style.height = 'auto';
    el.style.height = `${Math.min(el.scrollHeight, 220)}px`;
  }, [value]);
  const submit = (e: FormEvent) => {
    e.preventDefault();
    onSend();
  };
  const key = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
      e.preventDefault();
      onSend();
    }
  };
  return (
    <form className="composer" onSubmit={submit} data-tour="chat.ask">
      <textarea ref={ref} rows={1} placeholder={placeholder} value={value} autoFocus={autoFocus} disabled={disabled}
        onChange={(e) => onChange(e.target.value)} onKeyDown={key} aria-label="Message" />
      <button className="send" disabled={busy || disabled || !value.trim()} title="Send (Enter)" aria-label="Send">
        {busy ? <Spinner /> : <Icon name="send" />}
      </button>
      <div className="row2">
        {options}
        <span className="hint">Enter to send · Shift + Enter for a new line</span>
      </div>
    </form>
  );
}

/** Starter cards tailored to the library. AI-made ones refresh once a day (one small call to the help model);
 *  before that, or with AI off, they are built from the library for free. */
function Suggestions({ aiOn, disabled, onPick }: { aiOn: boolean; disabled: boolean; onPick: (p: ChatPrompt) => void }) {
  const q = useQuery({ queryKey: ['chat-prompts'], queryFn: () => get<ChatPrompts>('/api/chats/prompts'), staleTime: 60000 });
  const refresh = useMutation({
    mutationFn: () => post<ChatPrompts>('/api/chats/prompts'),
    onSuccess: (d) => queryClient.setQueryData(['chat-prompts'], d),
  });
  const auto = useRef(false);
  useEffect(() => {  // stale AI prompts: fetch new ones quietly, keep showing the old ones meanwhile
    if (q.data?.refresh && aiOn && !auto.current) {
      auto.current = true;
      refresh.mutate();
    }
  }, [q.data?.refresh, aiOn, refresh]);

  const d = q.data;
  if (!d?.prompts.length) return null;
  return (
    <div className="suggest">
      <div className="suggest-h">
        <span>
          <Icon name="sparkle" /> {d.source === 'ai' ? 'Suggested for you' : 'Try asking'}
          {d.source === 'ai' && d.generated_at && (
            <span className="muted"> · {agoUnix(new Date(d.generated_at).getTime() / 1000)}</span>
          )}
        </span>
        <button type="button" className="ghost small" disabled={!aiOn || refresh.isPending} onClick={() => refresh.mutate()}
          title="Ask the AI for new suggestions based on your library (one small AI call)">
          {refresh.isPending ? <Spinner /> : <Icon name="refresh" />} {refresh.isPending ? 'Thinking…' : 'New ideas'}
        </button>
      </div>
      {refresh.isError && <p className="muted small">Couldn't get new ideas: {(refresh.error as Error).message}</p>}
      <div className="cards">
        {d.prompts.map((p, i) => (
          <button key={`${p.title}:${i}`} type="button" className="card-btn" disabled={disabled || !aiOn} onClick={() => onPick(p)}
            title={p.prompt}>
            <span className="ico"><Icon name={PROMPT_ICON[p.icon] ?? 'search'} /></span>
            <span className="txt"><b>{p.title}</b><span>{p.prompt}</span></span>
          </button>
        ))}
      </div>
    </div>
  );
}
