import { useState } from 'react';
import { useParams } from 'react-router';

import { getText, post } from '../api/client';
import { keys, queryClient, useAction, useVideo } from '../api/queries';
import type { Status, Verdict, VideoDetail } from '../api/types';
import { RatingSelect } from '../components/RatingSelect';
import { Async, Avatar, Score, useTitle, VerdictBadge } from '../components/ui';
import { ago, dur, localtime, num, ytThumb } from '../lib/format';
import { kick, useLiveState } from '../lib/jobs';
import { useThumbs } from '../lib/prefs';
import { toast } from '../lib/toast';
import '../styles/video.css';

export function VideoPage() {
  const { id = '' } = useParams();
  const q = useVideo(id);
  useTitle(q.data?.video.title ?? undefined);
  return <div className="p-video"><Async q={q}>{(d) => <VideoView key={id} d={d} />}</Async></div>;
}

function VideoView({ d }: { d: VideoDetail }) {
  const v = d.video;
  const [thumbs] = useThumbs();
  const [starting, setStarting] = useState(false);
  const refresh = () => void queryClient.invalidateQueries({ queryKey: keys.video(v.id) });

  const update = useAction((body: Record<string, unknown>) => post(`/api/video/${encodeURIComponent(v.id)}`, body), {
    onMutate: (body) => {  // show the change at once; the refetch confirms it
      queryClient.setQueryData<VideoDetail>(keys.video(v.id), (old) => old && {
        ...old,
        video: {
          ...old.video,
          ...('verdict' in body ? { verdict: body.verdict as Verdict, triaged_by: 'user' } : {}),
          ...('status' in body ? { status: body.status as Status } : {}),
          ...('watched' in body ? { watched_at: body.watched ? new Date().toISOString() : null } : {}),
        },
      });
    },
    onError: refresh,
    invalidate: [keys.video(v.id), keys.state],
  });

  // the summary job may already be running (started earlier or from another tab)
  const { data: st } = useLiveState();
  const summarizing = starting || !!st?.jobs.some((j) => j.key === `summarize:${v.id}` && j.state === 'running');
  const summarize = async () => {
    setStarting(true);
    try {
      await post(`/api/video/${encodeURIComponent(v.id)}/summarize`);
      kick();
    } catch (e) {
      toast((e as Error).message, { type: 'error' });
    } finally {
      setTimeout(() => setStarting(false), 2500);  // until the poll shows the running job
    }
  };

  const retriage = async () => {
    try {
      await post('/api/triage', { ids: [v.id] });
      kick();
    } catch (e) {
      toast((e as Error).message, { type: 'error' });
    }
  };

  const useful = d.links.filter((l) => l.category === 'resource' || l.category === 'youtube');
  const other = d.links.filter((l) => l.category !== 'resource' && l.category !== 'youtube');
  const t = d.transcript;

  return (
    <div className="grid">
      <div>
        <a className="player" href={`/out/${v.id}`} target="_blank" rel="noopener" title="Watch on YouTube (marks it done)"
          onClick={() => setTimeout(refresh, 800)}>
          {thumbs && <img src={ytThumb(v.id, 'hqdefault')} alt="" />}
          <span className="play">
            <svg viewBox="0 0 24 24" width="26" height="26" fill="#fff" aria-hidden="true"><path d="M7 4.5v15l12-7.5z" /></svg>
          </span>
          <span className="hint">Opens on YouTube</span>
          {v.duration_s ? <span className="len">{dur(v.duration_s)}</span> : null}
          {v.watched_at && <span className="bar-s" title="Watched" />}
        </a>
        <h1>{v.title || v.id}</h1>
        <div className="owner">
          <a href={`https://www.youtube.com/channel/${v.channel_id}`} target="_blank" rel="noopener" title="Channel on YouTube">
            <Avatar src={d.channel_thumb} name={v.channel_title} />
          </a>
          <div className="who">
            <b>{v.channel_title}</b>
            <span className="muted small">sources: {d.sources.join(', ')} · status: {v.status}</span>
          </div>
          {v.channel_id && (
            <RatingSelect channelId={v.channel_id} rating={d.channel_rating} onSaved={refresh}
              title="Channel rating 0-10 (applies to all videos from this channel)" />
          )}
          <span className="spacer" />
          <button className="primary" disabled={summarizing} onClick={() => void summarize()}>
            {summarizing ? 'Summarizing…' : d.summary ? 'Re-summarize' : 'Summarize'}
          </button>
          <span className="seg" title="Verdict">
            {(['watch', 'summary', 'skip'] as const).map((x) => (
              <button key={x} className={v.verdict === x ? 'primary' : ''} onClick={() => update.mutate({ verdict: x })}>{x}</button>
            ))}
          </span>
          <button onClick={() => void retriage()} title="Run the triage model again for this video">Re-triage</button>
          <button className={v.watched_at ? 'primary' : ''} onClick={() => update.mutate({ watched: !v.watched_at })}
            title="I watched this (just a flag, changes nothing else)">{v.watched_at ? '✓ Watched' : 'Mark watched'}</button>
          <span className="seg" title="Status">
            {(['saved', 'done', 'hidden', 'new'] as const).map((s) => (
              <button key={s} className={v.status === s ? 'primary' : ''} onClick={() => update.mutate({ status: s })}>{s}</button>
            ))}
          </span>
        </div>
        <div className="descbox">
          <div className="top">
            <VerdictBadge v={v.verdict} />
            <Score s={v.score} />
            {!!v.view_count && <span>{num(v.view_count)} views</span>}
            {v.published_at && <span title={v.published_at.slice(0, 10)}>{ago(v.published_at)}</span>}
            {v.watched_at && <span className="badge">✓ watched {v.watched_at.slice(0, 10)}</span>}
          </div>
          {v.reason && <p>{v.reason} <span className="muted small">— {v.triaged_by}</span></p>}
          <details style={{ marginTop: 6 }}>
            <summary className="small">Full description</summary>
            <pre className="desc">{v.description}</pre>
          </details>
        </div>
        <div className="card">
          {d.summary ? (
            <>
              <div className="md" dangerouslySetInnerHTML={{ __html: d.summary.html }} />
              <p className="muted small">Summary by {d.summary.model} · {localtime(d.summary.created_at)}</p>
            </>
          ) : (
            <p className="muted">No summary yet. "Summarize" fetches the transcript and writes one (one LLM call).</p>
          )}
        </div>
        <div className="card">
          <Transcript id={v.id} label={t ? `(${t.language ?? ''}${t.is_generated ? ', auto' : ''}${t.error ? ` — ${t.error}` : ''})` : ''} />
        </div>
      </div>
      <div className="side">
        {d.chapters.length > 0 && (
          <div className="card">
            <strong>Chapters</strong>
            <ul className="small">{d.chapters.map((c) => <li key={c.ts + c.title}><code>{c.ts}</code> {c.title}</li>)}</ul>
          </div>
        )}
        {d.links.length > 0 && (
          <div className="card">
            <strong>Links from the description</strong>
            <ul className="links small">
              {useful.map((l) => (
                <li key={l.url}><a href={l.url} target="_blank" rel="noopener noreferrer">{l.host}</a>{l.label && ` — ${l.label}`}</li>
              ))}
            </ul>
            {other.length > 0 && (
              <details>
                <summary className="small">{other.length} social / sponsor / support links</summary>
                <ul className="links small">
                  {other.map((l) => (
                    <li key={l.url}>
                      <span className="badge">{l.category}</span>{' '}
                      <a href={l.url} target="_blank" rel="noopener noreferrer">{l.host}</a>{l.label && ` — ${l.label}`}
                    </li>
                  ))}
                </ul>
              </details>
            )}
          </div>
        )}
        <div className="card">
          <strong>Top comments</strong>
          {d.comments.length ? d.comments.map((c, i) => (
            <div key={i} className="comment"><span className="muted small">{c.author} · {c.likes} 👍</span>{'\n'}{c.text}</div>
          )) : <p className="muted small">None loaded (needs YOUTUBE_API_KEY, or comments are off).</p>}
        </div>
        <div className="card">
          <strong>Notes</strong>
          <Notes id={v.id} initial={v.notes ?? ''} />
        </div>
      </div>
    </div>
  );
}

/** Loaded on first open (it may fetch from YouTube). */
function Transcript({ id, label }: { id: string; label: string }) {
  const [text, setText] = useState<string | null>(null);
  return (
    <details onToggle={(e) => {
      if (!(e.target as HTMLDetailsElement).open || text !== null) return;
      setText('loading…');
      getText(`/api/video/${encodeURIComponent(id)}/transcript`).then(setText, (err) => setText(String(err.message)));
    }}>
      <summary>Transcript {label}</summary>
      <div id="transcript" className="muted">{text ?? 'loading…'}</div>
    </details>
  );
}

/** Saved when the field loses focus (like before), with a quiet confirmation. */
function Notes({ id, initial }: { id: string; initial: string }) {
  const [value, setValue] = useState(initial);
  const [saved, setSaved] = useState(initial);
  const save = useAction((notes: string) => post(`/api/video/${encodeURIComponent(id)}`, { notes }), {
    onSuccess: (_r, notes) => {
      setSaved(notes);
      toast('Notes saved', { type: 'success', ms: 2000 });
    },
  });
  return (
    <textarea rows={4} value={value} onChange={(e) => setValue(e.target.value)}
      onBlur={() => value !== saved && save.mutate(value)} />
  );
}
