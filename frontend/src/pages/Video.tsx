import { useMemo, useState } from 'react';
import { Link, useParams } from 'react-router';

import { getText, post } from '../api/client';
import { keys, queryClient, useAction, useSources, useVideo } from '../api/queries';
import type { Status, Verdict, VideoDetail } from '../api/types';
import { CommentBox } from '../components/CommentBox';
import { PlayIcon } from '../components/Icon';
import { ListenSeg, listenTitle } from '../components/Listen';
import { RatingSelect, VideoRatingSelect } from '../components/RatingSelect';
import { WatchedButton } from '../components/WatchedButton';
import { Async, Avatar, Dots, Score, useTitle, VerdictBadge } from '../components/ui';
import '../styles/videolist.css';
import { ago, dur, localtime, num, ytThumb } from '../lib/format';
import { kick, useLiveState } from '../lib/jobs';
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
  const [starting, setStarting] = useState(false);
  const { data: sources = [] } = useSources();
  const plTitle = useMemo(() => Object.fromEntries(sources.map((s) => [s.id, s.title])), [sources]);
  const refresh = () => void queryClient.invalidateQueries({ queryKey: keys.video(v.id) });

  const update = useAction((body: Record<string, unknown>) => post(`/api/video/${encodeURIComponent(v.id)}`, body), {
    onMutate: (body) => {  // show the change at once; the refetch confirms it
      queryClient.setQueryData<VideoDetail>(keys.video(v.id), (old) => old && {
        ...old,
        video: {
          ...old.video,
          ...('verdict' in body ? { verdict: body.verdict as Verdict, triaged_by: 'user' } : {}),
          ...('status' in body ? { status: body.status as Status } : {}),
          ...('listenable' in body && body.listenable !== null
            ? { listen: body.listenable ? 1 : 0, listen_by: 'you' as const } : {}),
          ...('watched' in body ? { watched_at: body.watched ? new Date().toISOString() : null, watched_pct: null } : {}),
          ...('watched_pct' in body && !('watched' in body)
            ? { watched_at: old.video.watched_at ?? new Date().toISOString(),
                watched_pct: body.watched_pct === '' ? null : Number(body.watched_pct) } : {}),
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
  const hidden = v.status === 'hidden';
  const watch = () => {
    window.open(`/out/${v.id}`, '_blank', 'noopener');  // the server marks it watched
    setTimeout(refresh, 800);
  };

  return (
    <div className="grid">
      <div className="main">
        <section className="head">
          <a className="thumb" href={`/out/${v.id}`} target="_blank" rel="noopener"
            title="Watch on YouTube (marks it watched)" onClick={(e) => { e.preventDefault(); watch(); }}>
            <img src={ytThumb(v.id, 'hqdefault')} alt="" />
            <span className="play"><PlayIcon size={18} /></span>
            {v.duration_s ? <span className="len">{dur(v.duration_s)}</span> : null}
            {v.watched_at && <span className="bar-s" style={{ width: `${v.watched_pct ?? 100}%` }}
              title={v.watched_pct ? `Watched ${v.watched_pct}%` : 'Watched'} />}
          </a>
          <div className="info">
            <h1>{v.title || v.id}</h1>
            <div className="meta">
              <Dots>{[
                v.duration_s ? dur(v.duration_s) : null,
                v.view_count ? `${num(v.view_count)} views` : null,
                v.published_at ? <span title={v.published_at.slice(0, 10)}>{ago(v.published_at)}</span> : null,
                d.sources.length ? `from ${d.sources.map((s) => (s === 'sub' ? 'subscriptions' : s === 'WL' ? 'Watch Later' : s === 'history' ? 'Watch History' : plTitle[s] ?? s)).join(', ')}` : null,
                v.watched_at ? `✓ watched${v.watched_pct ? ` ${v.watched_pct}%` : ''} ${v.watched_at.slice(0, 10)}` : null,
                hidden ? 'hidden' : null,
              ]}</Dots>
            </div>
            <div className="owner">
              {v.channel_id ? (
                <Link className="chan" to={`/channel/${encodeURIComponent(v.channel_id)}`} title="Channel page">
                  <Avatar src={d.channel_thumb} name={v.channel_title} /><b>{v.channel_title}</b>
                </Link>
              ) : <span className="chan"><Avatar src={d.channel_thumb} name={v.channel_title} /><b>{v.channel_title}</b></span>}
              {v.channel_id && (
                <RatingSelect channelId={v.channel_id} rating={d.channel_rating} onSaved={refresh}
                  title="Channel rating 0-10 (applies to all videos from this channel)" />
              )}
            </div>
            <div className="acts">
              <button className="red icon" onClick={watch}><PlayIcon />Watch on YouTube</button>
              <VideoRatingSelect videoId={v.id} rating={v.user_rating} onSaved={refresh} />
              <WatchedButton watched={!!v.watched_at} pct={v.watched_pct ?? null}
                onToggle={() => update.mutate({ watched: !v.watched_at })}
                onPct={(p) => update.mutate({ watched_pct: p ?? '' })} />
              <button className={`ghost ${hidden ? 'cur' : ''}`} onClick={() => update.mutate({ status: hidden ? 'new' : 'hidden' })}
                title={hidden ? 'Put it back in the Feed' : 'Not interested: it leaves the Feed'}>{hidden ? 'Unhide' : 'Hide'}</button>
            </div>
          </div>
        </section>

        <section className="card triage" data-tour="vpage.verdict">
          <div className="row">
            <strong>AI verdict</strong>
            <VerdictBadge v={v.verdict} />
            <Score s={v.score} title="triage score" />
            {!v.verdict && <span className="muted small">not triaged yet</span>}
            <span className="spacer" />
            <span className="seg" title="Set the verdict yourself">
              {(['watch', 'summary', 'skip'] as const).map((x) => (
                <button key={x} className={v.verdict === x ? 'primary' : ''} onClick={() => update.mutate({ verdict: x })}>{x}</button>
              ))}
            </span>
            <button className="ghost" onClick={() => void retriage()} title="Run the triage model again for this video">Re-triage</button>
          </div>
          {v.reason && <p>{v.reason} <span className="muted small">— {v.triaged_by}</span></p>}
          <div className="row listen-row">
            <strong>Listenable</strong>
            <span className="muted small">{listenTitle(v.listen, v.listen_by)}</span>
            <span className="spacer" />
            <ListenSeg listen={v.listen} by={v.listen_by} onSet={(x) => update.mutate({ listenable: x })} />
          </div>
        </section>

        <section className="card" data-tour="vpage.comment">
          <strong>My comment</strong>
          <CommentBox key={`${v.id}:${v.notes ?? ''}`} url={`/api/video/${encodeURIComponent(v.id)}`} field="notes" initial={v.notes ?? ''}
            placeholder="What you think of this video. Kept for later AI evaluation." />
        </section>

        <section className="card" data-tour="vpage.summary">
          <div className="row">
            <strong>Summary</strong>
            <span className="spacer" />
            <button className={d.summary ? 'ghost' : 'primary'} disabled={summarizing} onClick={() => void summarize()}>
              {summarizing ? 'Summarizing…' : d.summary ? 'Re-summarize' : 'Summarize'}
            </button>
          </div>
          {d.summary ? (
            <>
              <div className="md" dangerouslySetInnerHTML={{ __html: d.summary.html }} />
              <p className="muted small">Summary by {d.summary.model} · {localtime(d.summary.created_at)}</p>
            </>
          ) : (
            <p className="muted small">No summary yet. "Summarize" fetches the transcript and writes one (one LLM call).</p>
          )}
        </section>

        <section className="card">
          <details>
            <summary>Description</summary>
            <pre className="desc">{v.description}</pre>
          </details>
        </section>
        <section className="card">
          <Transcript id={v.id} label={t ? `(${t.language ?? ''}${t.is_generated ? ', auto' : ''}${t.error ? ` — ${t.error}` : ''})` : ''} />
        </section>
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
