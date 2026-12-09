import { useEffect, useRef, useState, type FormEvent } from 'react';

import { useQuery } from '@tanstack/react-query';
import { Link, useNavigate, useParams } from 'react-router';

import { get, post } from '../api/client';
import { keys, queryClient } from '../api/queries';
import type { ChatDetail, ChatSession, ChatToolCall } from '../api/types';
import { ErrorBox, useTitle } from '../components/ui';
import { confirm } from '../lib/dialog';
import { toast } from '../lib/toast';
import '../styles/chat.css';

/** "search_library: synth sound design" — the tool name plus its first text argument. */
function toolLabel(t: ChatToolCall): string {
  const arg = Object.values(t.input ?? {}).find((v) => typeof v === 'string' && v) as string | undefined;
  return arg ? `${t.name}: ${arg.length > 60 ? arg.slice(0, 57) + '…' : arg}` : t.name;
}

// Conversations are stored on the server and replies run there in the background: the page only shows state, so a
// reload or a visit to another page loses nothing, and an answer in progress keeps showing its steps.
export function ChatPage() {
  const params = useParams();
  const id = params.id ? Number(params.id) : null;
  const navigate = useNavigate();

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

  const send = async (e?: FormEvent) => {
    e?.preventDefault();
    const q = text.trim();
    if (!q || busy) return;
    setSending(true);
    try {
      if (id === null) {
        const r = await post<{ id: number }>('/api/chats', { text: q });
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

  return (
    <div className="p-chat">
      <aside className="card sessions">
        <Link className={`new${id === null ? ' on' : ''}`} to="/chat">+ New chat</Link>
        {chats.data?.map((s) => (
          <Link key={s.id} to={`/chat/${s.id}`} className={s.id === id ? 'on' : ''} title={s.title}>
            {s.running && <span className="spin" />}
            <span className="t">{s.title}</span>
          </Link>
        ))}
        {chats.data?.length === 0 && <p className="muted small">No chats yet.</p>}
      </aside>
      <div className="card conv">
        {id !== null && chat.error ? (
          <ErrorBox error={chat.error} />
        ) : (
          <>
            {id === null ? (
              <p className="muted small">
                Ask about your library: "what's worth watching from this week?", "summarize everything about synth sound
                design in Watch Later", "make a 4-week plan from my drawing playlist". The assistant can only search and
                read the local library and save outputs; it cannot touch your YouTube account.
              </p>
            ) : (
              <div className="head">
                <b>{data?.title}</b>
                <button type="button" onClick={() => void remove()} disabled={!data || !!running}>Delete</button>
              </div>
            )}
            <div id="log">
              {data?.messages.map((m) => (
                <div key={m.id} className={`msg ${m.role}`}>
                  {m.role === 'user' ? (
                    <span className="bubble">{m.content}</span>
                  ) : (
                    <>
                      {!!m.tools.length && (
                        <details className="tools">
                          <summary>used {m.tools.length} tool{m.tools.length === 1 ? '' : 's'}: {[...new Set(m.tools.map((t) => t.name))].join(', ')}</summary>
                          <ul>{m.tools.map((t, i) => <li key={i}>{toolLabel(t)}</li>)}</ul>
                        </details>
                      )}
                      <div className="md" dangerouslySetInnerHTML={{ __html: m.html }} />
                    </>
                  )}
                </div>
              ))}
              {running && (
                <div className="msg assistant live">
                  <div className="muted"><span className="spin" /> Thinking… {running.elapsed}s</div>
                  {!!running.tools.length && <ul className="tools">{running.tools.map((t, i) => <li key={i}>{toolLabel(t)}</li>)}</ul>}
                  {running.html && <div className="md" dangerouslySetInnerHTML={{ __html: running.html }} />}
                </div>
              )}
              <div ref={end} />
            </div>
            <form className="ask" onSubmit={(e) => void send(e)} data-tour="chat.ask">
              <textarea rows={2} placeholder="Ask…" value={text} autoFocus onChange={(e) => setText(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === 'Enter' && !e.shiftKey) {
                    e.preventDefault();
                    void send();
                  }
                }} />
              <button className="primary" disabled={busy}>{busy ? 'Thinking…' : 'Send'}</button>
            </form>
          </>
        )}
      </div>
    </div>
  );
}
