import { useMemo, useState } from 'react';
import { useParams } from 'react-router';

import { keys, queryClient, useChannel, useSources, useVideos, type VideoFilters } from '../api/queries';
import type { ChannelDetail } from '../api/types';
import { CommentBox } from '../components/CommentBox';
import { Icon } from '../components/Icon';
import { LayoutToggle } from '../components/LayoutToggle';
import { RatingSelect } from '../components/RatingSelect';
import { Async, Avatar, Dots, useTitle } from '../components/ui';
import { KeyboardHelp, VideoList } from '../components/VideoList';
import { localtime, num } from '../lib/format';
import { LAYOUTS, usePref, useThumbs } from '../lib/prefs';
import '../styles/channel.css';
import '../styles/inbox.css';

const SHOWS = [['all', 'All videos'], ['unwatched', 'Not watched yet'], ['watched', 'Watched'], ['hidden', 'Hidden']] as const;
const ORDERS = ['newest', 'score', 'oldest', 'shortest'];

export function ChannelPage() {
  const { id = '' } = useParams();
  const q = useChannel(id);
  useTitle(q.data?.title);
  return <div className="p-channel"><Async q={q}>{(c) => <ChannelView key={id} c={c} />}</Async></div>;
}

function ChannelView({ c }: { c: ChannelDetail }) {
  const refresh = () => {
    void queryClient.invalidateQueries({ queryKey: keys.channel(c.id) });
    void queryClient.invalidateQueries({ queryKey: keys.channels, refetchType: 'none' });
  };
  const yt = `https://www.youtube.com/channel/${c.id}`;
  return (
    <>
      <section className="ch-head">
        <Avatar src={c.thumb} name={c.title} />
        <div className="who">
          <h1>{c.title}</h1>
          <div className="stats">
            <Dots>{[
              c.followed ? (c.origin === 'youtube' ? 'subscribed (synced)' : 'followed here') : 'not followed',
              `${num(c.n)} ${c.n === 1 ? 'video' : 'videos'} stored`,
              `${num(c.n_watched)} watched`,
              c.n_wl ? `${num(c.n_wl)} in Watch Later` : null,
              c.n_rated ? `you rated ${c.n_rated}, avg ${c.avg_rating?.toFixed(1)}` : null,
              c.followed ? `checked ${c.last_polled ? localtime(c.last_polled) : 'never'}` : null,
            ]}</Dots>
          </div>
          <div className="verdicts small">
            <span style={{ color: 'var(--watch)' }}>{c.n_watch} watch</span>
            <span style={{ color: 'var(--summary)' }}>{c.n_summary} summary</span>
            <span className="muted">{c.n_skip} skip</span>
          </div>
          {c.last_error && <div className="err small">{c.last_error.slice(0, 200)}</div>}
        </div>
        <div className="ctrl">
          <label className="small muted">Channel rating
            <RatingSelect channelId={c.id} rating={c.rating} onSaved={refresh} />
          </label>
          <a className="btn" href={yt} target="_blank" rel="noopener"><Icon name="external" className="i sm" />YouTube</a>
        </div>
      </section>
      <section className="card">
        <strong>My comment</strong>
        <CommentBox url={`/api/channels/${encodeURIComponent(c.id)}`} field="note" initial={c.note} onSaved={refresh}
          placeholder="What you think of this channel. Kept for later AI evaluation." />
      </section>
      <ChannelVideos channelId={c.id} />
    </>
  );
}

function ChannelVideos({ channelId }: { channelId: string }) {
  const [show, setShow] = useState('all');
  const [order, setOrder] = useState('newest');
  const [page, setPage] = useState(1);
  const [thumbs, setThumbs] = useThumbs();
  const [layout, setLayout] = usePref('channel.layout', 'list', LAYOUTS);
  const f: VideoFilters = { verdict: 'all', source: '', show, q: '', order, max_min: 0, channel: channelId, page };
  const q = useVideos(f);
  const { data: sources = [] } = useSources();
  const plTitle = useMemo(() => Object.fromEntries(sources.map((s) => [s.id, s.title])), [sources]);
  return (
    <section className="p-inbox ch-videos">
      <div className="filters">
        <h2>Videos</h2>
        <select value={show} onChange={(e) => { setShow(e.target.value); setPage(1); }}>
          {SHOWS.map(([s, l]) => <option key={s} value={s}>{l}</option>)}
        </select>
        <select value={order} title="sort" onChange={(e) => { setOrder(e.target.value); setPage(1); }}>
          {ORDERS.map((o) => <option key={o} value={o}>Sort: {o}</option>)}
        </select>
        <span className="spacer" />
        <KeyboardHelp />
        <label className="tog small muted">
          <input type="checkbox" checked={thumbs} onChange={(e) => setThumbs(e.target.checked)} /> Thumbnails
        </label>
        <LayoutToggle value={layout} onChange={setLayout} />
      </div>
      <Async q={q}>
        {(data) => (
          <>
            <p className="muted small tally">{num(data.total)} {data.total === 1 ? 'video' : 'videos'} · {data.hours.toFixed(1)} h</p>
            <VideoList key={JSON.stringify(f)} rows={data.rows} filters={f} plTitle={plTitle} thumbs={thumbs}
              stale={q.isPlaceholderData} layout={layout} />
            {data.rows.length === 0 && <div className="empty">No videos here.</div>}
            {data.pages > 1 && (
              <div className="pager">
                {page > 1 && <button onClick={() => setPage(page - 1)}>← Previous</button>}
                <span className="muted small">Page {page} of {data.pages}</span>
                {page < data.pages && <button onClick={() => setPage(page + 1)}>Next →</button>}
              </div>
            )}
          </>
        )}
      </Async>
    </section>
  );
}
