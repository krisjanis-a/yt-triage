// Home: a quick check-in. Picks to watch now, your watching this week/month, facts about it and what's waiting.
// Cards are as tall as their content; the page scrolls when it doesn't fit.
import { useState } from 'react';
import { Link, Navigate, useLocation } from 'react-router';

import { useHome } from '../api/queries';
import type { HomeData, HomeHabit, HomePicks, HomeTotals, VideoRow } from '../api/types';
import { Icon } from '../components/Icon';
import { Async, Avatar, Score, useTitle } from '../components/ui';
import { HelpTip } from '../guidance/HelpTip';
import { dur, num, ytThumb } from '../lib/format';
import { usePref } from '../lib/prefs';
import '../styles/home.css';

const ROTATE_MS = 4 * 3600_000;  // picks and facts change every 4 hours (or on Shuffle)
const FEED_PARAMS = ['verdict', 'source', 'show', 'q', 'order', 'max_min'];

function greeting() {
  const h = new Date().getHours();
  return h < 5 ? 'Good night' : h < 12 ? 'Good morning' : h < 18 ? 'Good afternoon' : 'Good evening';
}

/** Rotation seed: the 4-hour slot, plus how often Shuffle was pressed in this tab. */
function useSeed(): [number, () => void] {
  const slot = Math.floor(Date.now() / ROTATE_MS);
  const [shuffles, setShuffles] = useState(() => {
    const [s, n] = (sessionStorage.getItem('home.shuffle') ?? '').split(':').map(Number);
    return s === slot ? n || 0 : 0;
  });
  const shuffle = () => {
    sessionStorage.setItem('home.shuffle', `${slot}:${shuffles + 1}`);
    setShuffles(shuffles + 1);
  };
  return [slot * 1000 + shuffles, shuffle];
}

export function HomePage() {
  const { search } = useLocation();
  const [period, setPeriod] = usePref('home.period', 'week', ['week', 'month'] as const);
  const [seed, shuffle] = useSeed();
  const q = useHome(period, seed);
  useTitle('Home');

  // old bookmarks of the Feed (it used to live at /?verdict=…) still land on the Feed
  const p = new URLSearchParams(search);
  if (FEED_PARAMS.some((k) => p.has(k))) return <Navigate to={`/feed${search}`} replace />;

  return (
    <div className="p-home">
      <header className="h-head">
        <div>
          <h1>{greeting()}</h1>
          <p className="muted">Something to watch, and how your viewing is going.</p>
        </div>
        <div className="seg" role="group" aria-label="Period for the stats" data-tour="home.period">
          {(['week', 'month'] as const).map((k) => (
            <button key={k} className={period === k ? 'on' : ''} aria-pressed={period === k} onClick={() => setPeriod(k)}>
              {k === 'week' ? 'Last 7 days' : 'Last 30 days'}
            </button>
          ))}
        </div>
      </header>
      <Async q={q}>
        {(d) => <Dashboard d={d} onShuffle={shuffle} stale={q.isPlaceholderData} />}
      </Async>
    </div>
  );
}

function Dashboard({ d, onShuffle, stale }: { d: HomeData; onShuffle: () => void; stale: boolean }) {
  return (
    <div className={`h-grid ${stale ? 'stale' : ''}`}>
      <Picks sections={d.picks} onShuffle={onShuffle} />
      <Habits habits={d.habits ?? []} period={d.period} />
      <Stats d={d} />
      <div className="bottom">
      <section className="card facts" data-tour="home.facts">
        <header><h2>Noticed</h2><HelpTip id="home-facts" label="Where do these facts come from?" /></header>
        {d.facts.length ? (
          <ul>
            {d.facts.map((f) => (
              <li key={f.id}>{f.to ? <Link to={f.to}>{f.text}</Link> : f.text}</li>
            ))}
          </ul>
        ) : (
          <p className="muted">Not enough watch history in this period yet. <Link to="/history">History</Link> imports it.</p>
        )}
      </section>
      <section className="card queue" data-tour="home.queue">
        <header><h2>Waiting for you</h2><Link to="/feed" className="small">Feed →</Link></header>
        <Link className="q-row" to="/feed">
          <span className="d" style={{ background: 'var(--watch)' }} />Watch
          <b>{num(d.library.watch)}</b><span className="muted">{d.library.watch_h.toFixed(0)} h</span>
        </Link>
        <Link className="q-row" to="/feed?verdict=summary">
          <span className="d" style={{ background: 'var(--summary)' }} />Summary<b>{num(d.library.summary)}</b><span />
        </Link>
        {d.library.untriaged > 0 && (
          <Link className="q-row" to="/feed?verdict=untriaged">
            <span className="d" />Not triaged<b>{num(d.library.untriaged)}</b><span />
          </Link>
        )}
        <p className="muted small">{num(d.library.arrived)} new Watch {d.library.arrived === 1 ? 'video' : 'videos'} in
          the last {d.days} days.</p>
      </section>
      </div>
    </div>
  );
}

function Picks({ sections, onShuffle }: { sections: HomePicks[]; onShuffle: () => void }) {
  const [tab, setTab] = useState('best');
  const [opened, setOpened] = useState<Set<string>>(new Set());
  const cur = sections.find((s) => s.key === tab) ?? sections[0];
  const watch = (v: VideoRow) => {
    window.open(`/out/${v.id}`, '_blank', 'noopener');  // opening /out/ marks it watched
    setOpened((s) => new Set(s).add(v.id));
  };
  return (
    <section className="card picks" data-tour="home.picks">
      <header>
        <nav className="tabs" aria-label="Pick lists">
          {sections.map((s) => (
            <button key={s.key} className={s === cur ? 'on' : ''} aria-pressed={s === cur} onClick={() => setTab(s.key)}
              title={s.hint}>{s.title}</button>
          ))}
        </nav>
        <span className="spacer" />
        <button className="ghost small" onClick={onShuffle} title="Show a different mix (it also changes by itself every 4 hours)"
          data-tour="home.shuffle"><Icon name="refresh" size={16} /> Shuffle</button>
        <HelpTip id="home-picks" label="How are the picks chosen?" />
      </header>
      {cur ? (
        <>
          <p className="muted small hint">{cur.hint} <Link to={cur.to}>See all in the Feed →</Link></p>
          <div className="pick-row">
            {cur.rows.map((v) => <PickCard key={v.id} v={v} opened={opened.has(v.id)} onWatch={() => watch(v)} />)}
          </div>
        </>
      ) : (
        <p className="muted empty">No Watch videos waiting. Press <b>Check now</b> or see the <Link to="/feed">Feed</Link>.</p>
      )}
    </section>
  );
}

function PickCard({ v, opened, onWatch }: { v: VideoRow; opened: boolean; onWatch: () => void }) {
  return (
    <article className={`pick ${opened ? 'dim' : ''}`}>
      <div className="thumb">
        <Link to={`/video/${v.id}`} tabIndex={-1}><img loading="lazy" src={ytThumb(v.id)} alt="" /></Link>
        {v.duration_s ? <span className="len">{dur(v.duration_s)}</span> : null}
        {opened && <span className="w">OPENED</span>}
        <button className="play" onClick={onWatch} title="Watch on YouTube (marks it watched)" aria-label={`Watch ${v.title}`}>
          <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M8 5v14l11-7z" /></svg>
        </button>
      </div>
      <h3><Link to={`/video/${v.id}`} title={v.reason ? `${v.title}\n\nWhy: ${v.reason}` : v.title ?? ''}>{v.title || v.id}</Link></h3>
      <div className="meta">
        <Avatar src={v.channel_thumb} name={v.channel_title} />
        <span className="ch">{v.channel_title}</span>
        <Score s={v.score} title="triage score" />
      </div>
      {v.reason && <p className="why">{v.reason}</p>}
    </article>
  );
}

/** Change against the period before. `lowerBetter`: a drop is green, a rise red; without it the change is plain. */
function Delta({ now, before, lowerBetter }: { now: number; before: number; lowerBetter?: boolean }) {
  if (!before) return <span className="delta muted">no data before</span>;
  const p = Math.round(((now - before) / before) * 100);
  const judged = lowerBetter !== undefined;
  if (Math.abs(p) < (judged ? 10 : 3)) return <span className={`delta ${judged ? 't-same' : 'muted'}`}>≈ same as before</span>;
  const tone = !judged ? 'muted' : (p < 0) === lowerBetter ? 't-good' : 't-bad';
  return <span className={`delta ${tone}`}>{p > 0 ? '▲' : '▼'} {Math.abs(p)}% vs before</span>;
}

const TREND_WORD = { good: 'better', same: 'no change', bad: 'worse', none: '' } as const;

/** Viewing-habit signals as tiles, colored by trend (green better, yellow same, red worse), each with a tip. */
function Habits({ habits, period }: { habits: HomeHabit[]; period: string }) {
  if (!habits.length) return null;
  const count = (t: HomeHabit['trend']) => habits.filter((h) => h.trend === t).length;
  return (
    <section className="card habits" data-tour="home.habits">
      <header>
        <h2>Habits</h2>
        <HelpTip id="home-habits" label="What do the habit colors mean?" />
        <span className="tally small">
          {(['good', 'same', 'bad'] as const).map((t) => count(t) > 0 && (
            <span key={t} className={`t-${t}`}><span className="dot" />{count(t)} {TREND_WORD[t]}</span>
          ))}
        </span>
      </header>
      <ul>
        {habits.map((h) => (
          <li key={h.id} className={`t-${h.trend}`}>
            <span className="lbl">{h.label}</span>
            <span className="val">{h.value}</span>
            <span className="was small">
              {h.before !== null ? <>{h.trend !== 'none' && <b>{TREND_WORD[h.trend]}</b>} · {h.before} the {period} before</>
                : <span className="muted">no trend yet</span>}
            </span>
            <p className="tip">{h.tip}</p>
          </li>
        ))}
      </ul>
    </section>
  );
}

function Stats({ d }: { d: HomeData }) {
  const t = d.totals;
  // less watching counts as progress; channels are neither good nor bad
  const tiles: [string, string, keyof HomeTotals | null, string, boolean?][] = [
    ['Videos watched', num(t.videos), 'videos', '', true],
    ['Watch time', `${t.hours.toFixed(t.hours < 10 ? 1 : 0)} h`, 'hours', '', true],
    ['Channels', num(t.channels), 'channels', ''],
    ['New to you', num(t.new_channels), null, 'channels never watched before'],
  ];
  return (
    <section className="card stats" data-tour="home.stats">
      <header>
        <h2>Your {d.period}</h2>
        <Link to={`/history?start=${d.start}`} className="small">History →</Link>
      </header>
      <div className="tiles">
        {tiles.map(([label, value, key, note, lowerBetter]) => (
          <div className="tile" key={label}>
            <span className="lbl">{label}</span>
            <span className="val">{value}</span>
            {key ? <Delta now={t[key] ?? 0} before={d.prev[key] ?? 0} lowerBetter={lowerBetter} /> : <span className="delta muted">{note}</span>}
          </div>
        ))}
      </div>
      <DailyBars daily={d.daily} />
      {d.top_channels.length > 0 && (
        <>
          <h4>Most watched</h4>
          <ol className="top">
            {d.top_channels.map((c) => (
              <li key={c.id}>
                <Link to={`/history?channel=${encodeURIComponent(c.id)}&start=${d.start}`}>{c.title}</Link>
                <span className="muted">{c.n}</span>
              </li>
            ))}
          </ol>
        </>
      )}
    </section>
  );
}

const dayLabel = (iso: string, long = false) =>
  new Date(`${iso}T12:00:00`).toLocaleDateString('en-GB', long ? { weekday: 'short', day: 'numeric', month: 'short' }
    : { day: 'numeric', month: 'short' });

/** Hours watched per day: one series, so no legend; hover or focus a bar for its numbers. */
function DailyBars({ daily }: { daily: HomeData['daily'] }) {
  const [hover, setHover] = useState<number | null>(null);
  const peak = Math.max(...daily.map((x) => x.h), 0.01);
  const total = daily.reduce((s, x) => s + x.h, 0);
  const sel = hover !== null ? daily[hover] : null;
  return (
    <figure className="daily">
      <figcaption className="small">
        {sel ? <><b>{dayLabel(sel.d, true)}</b> · {sel.h.toFixed(1)} h · {sel.n} {sel.n === 1 ? 'video' : 'videos'}</>
          : <><b>Hours per day</b> <span className="muted">· {(total / daily.length).toFixed(1)} h a day on average</span></>}
      </figcaption>
      <div className="bars" onMouseLeave={() => setHover(null)} role="list" aria-label="Hours watched per day">
        {daily.map((x, i) => (
          <div key={x.d} className={`b ${hover === i ? 'on' : ''}`} role="listitem" tabIndex={0}
            aria-label={`${dayLabel(x.d, true)}: ${x.h.toFixed(1)} hours, ${x.n} videos`}
            onMouseEnter={() => setHover(i)} onFocus={() => setHover(i)} onBlur={() => setHover(null)}>
            <span style={{ height: `${x.h ? Math.max(4, (x.h / peak) * 100) : 0}%` }} />
          </div>
        ))}
      </div>
      <div className="axis muted small"><span>{dayLabel(daily[0].d)}</span><span>today</span></div>
    </figure>
  );
}
