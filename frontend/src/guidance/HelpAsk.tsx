import { useEffect, useRef, useState, type FormEvent } from 'react';
import { useQuery } from '@tanstack/react-query';
import { useLocation } from 'react-router';

import { get, post } from '../api/client';
import type { ChatDetail } from '../api/types';
import { Spinner } from '../components/ui';
import { useLiveState } from '../lib/jobs';
import { usePref } from '../lib/prefs';
import { toast } from '../lib/toast';
import { HelpHtml } from './HelpHtml';

const EXAMPLES = ['Why are videos not triaged?', 'What do channel ratings do?', 'How do I clean up Watch Later?'];

/** The help assistant: a "help" chat conversation (same storage and background replies as the Chat page),
 *  answered from the help pages plus a status snapshot. The conversation survives reloads (localStorage). */
export function HelpAsk() {
  const { pathname } = useLocation();
  const aiOn = useLiveState().data?.ai_on ?? true;
  const [sidPref, setSidPref] = usePref<string>('help.chat', '');
  const sid = sidPref ? Number(sidPref) : null;
  const [text, setText] = useState('');
  const [sending, setSending] = useState(false);

  const chat = useQuery({
    queryKey: ['chat', sid ?? 0],
    queryFn: () => get<ChatDetail>(`/api/chats/${sid}`),
    enabled: sid !== null,
    staleTime: 0,
    retry: false,
    refetchInterval: (q) => (q.state.data?.running ? 500 : false),
  });
  useEffect(() => {  // the stored conversation was deleted: start over
    if (chat.isError) setSidPref('');
  }, [chat.isError, setSidPref]);

  const data = sid !== null ? chat.data : undefined;
  const running = data?.running ?? null;
  const busy = sending || !!running;

  const end = useRef<HTMLDivElement>(null);
  useEffect(() => {
    end.current?.scrollIntoView({ block: 'nearest' });
  }, [data?.messages.length, running?.html.length]);

  const ask = async (q: string, e?: FormEvent) => {
    e?.preventDefault();
    q = q.trim();
    if (!q || busy) return;
    setSending(true);
    try {
      if (sid === null) {
        const r = await post<{ id: number }>('/api/chats', { text: q, kind: 'help', page: pathname });
        setSidPref(String(r.id));
      } else {
        await post(`/api/chats/${sid}/messages`, { text: q, page: pathname });
        await chat.refetch();
      }
      setText('');
    } catch (err) {
      toast((err as Error).message, { type: 'error', title: 'Help assistant' });
    } finally {
      setSending(false);
    }
  };

  return (
    <div className="help-ask">
      {!data?.messages.length && !sending && (
        <>
          <p className="muted small">
            Ask how yt-triage works. Answers come from the help pages and this install's status (which keys are set,
            the last runs). For questions about your videos, use <b>Chat</b>.
          </p>
          <div className="help-extras">
            {EXAMPLES.map((x) => <button key={x} className="small" disabled={!aiOn} onClick={() => void ask(x)}>{x}</button>)}
          </div>
        </>
      )}
      <div className="msgs">
        {data?.messages.map((m) => m.role === 'user'
          ? <div key={m.id} className="msg user">{m.content}</div>
          : <div key={m.id} className="msg assistant"><HelpHtml html={m.html} /></div>)}
        {(running || sending) && (
          <div className="msg assistant">
            {running?.html ? <HelpHtml html={running.html} /> : <Spinner inline />}
          </div>
        )}
        <div ref={end} />
      </div>
      {!aiOn && <p className="muted small"><b>AI is switched off.</b> The help pages under <b>This page</b> still work.</p>}
      <form onSubmit={(e) => void ask(text, e)}>
        <textarea rows={2} placeholder="Ask about the app…" value={text} disabled={!aiOn}
          onChange={(e) => setText(e.target.value)}
          onKeyDown={(e) => { if (e.key === 'Enter' && !e.shiftKey) void ask(text, e); }} />
        <div className="acts" style={{ flexDirection: 'column' }}>
          <button className="primary" disabled={busy || !aiOn || !text.trim()}>Ask</button>
          {sid !== null && <button type="button" className="ghost small" disabled={busy} onClick={() => setSidPref('')}
            title="Start a new conversation">New</button>}
        </div>
      </form>
    </div>
  );
}
