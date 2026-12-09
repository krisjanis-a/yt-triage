import { useEffect, useRef, useState, type FormEvent } from 'react';

import { post } from '../api/client';
import type { ChatReply } from '../api/types';
import { useTitle } from '../components/ui';
import { createStore, useStore } from '../lib/store';
import { toast } from '../lib/toast';
import '../styles/chat.css';

interface Msg {
  role: 'user' | 'assistant';
  content: string;
  html?: string;
  tools?: string[];
}

// survives navigating to another page and back (not a reload)
const log = createStore<Msg[]>([]);

export function ChatPage() {
  useTitle('Chat');
  const msgs = useStore(log);
  const [text, setText] = useState('');
  const [busy, setBusy] = useState(false);
  const end = useRef<HTMLDivElement>(null);
  // Block body: newer browsers return a Promise from scrollIntoView, which React would treat as the cleanup.
  useEffect(() => {
    end.current?.scrollIntoView({ block: 'nearest' });
  }, [msgs.length]);

  const send = async (e?: FormEvent) => {
    e?.preventDefault();
    const q = text.trim();
    if (!q || busy) return;
    setText('');
    const history: Msg[] = [...log.get(), { role: 'user', content: q }];
    log.set(history);
    setBusy(true);
    try {
      const r = await post<ChatReply>('/api/chat', { messages: history.map(({ role, content }) => ({ role, content })) });
      log.set((l) => [...l, { role: 'assistant', content: r.reply, html: r.html, tools: r.tool_calls.map((t) => t.name) }]);
    } catch (err) {
      toast((err as Error).message, { type: 'error', title: 'Chat failed' });
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="p-chat">
      <div className="card">
        <p className="muted small">
          Ask about your library: "what's worth watching from this week?", "summarize everything about synth sound design in
          Watch Later", "make a 4-week plan from my drawing playlist". The assistant can only search and read the local library
          and save outputs; it cannot touch your YouTube account.
        </p>
        <div id="log">
          {msgs.map((m, i) => (
            <div key={i} className={`msg ${m.role}`}>
              {m.role === 'user' ? (
                <span className="bubble">{m.content}</span>
              ) : (
                <>
                  {!!m.tools?.length && <div className="tools">used: {m.tools.join(', ')}</div>}
                  <div className="md" dangerouslySetInnerHTML={{ __html: m.html ?? '' }} />
                </>
              )}
            </div>
          ))}
          {busy && <div className="msg assistant muted"><span className="spin" style={{ display: 'inline-block' }} /> Thinking…</div>}
          <div ref={end} />
        </div>
        <form className="ask" onSubmit={(e) => void send(e)}>
          <textarea rows={2} placeholder="Ask…" value={text} autoFocus onChange={(e) => setText(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Enter' && !e.shiftKey) {
                e.preventDefault();
                void send();
              }
            }} />
          <button className="primary" disabled={busy}>{busy ? 'Thinking…' : 'Send'}</button>
          <button type="button" onClick={() => log.set([])}>Clear</button>
        </form>
      </div>
    </div>
  );
}
