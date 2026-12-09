import { useEffect, useState } from 'react';
import { useLocation } from 'react-router';

import { Async, useTitle } from '../components/ui';
import { useGuidance } from '../guidance/GuidanceProvider';
import { HelpHtml } from '../guidance/HelpHtml';
import { searchEntries, useHelp, type HelpEntry, type HelpTopic } from '../guidance/api';
import '../styles/help.css';

/** Every help topic, searchable; /help#<entry id> opens and scrolls to one entry. */
export function HelpPage() {
  useTitle('Help');
  const q = useHelp();
  const { hash } = useLocation();
  const target = decodeURIComponent(hash.slice(1));
  const [query, setQuery] = useState('');

  useEffect(() => {
    if (!target || !q.data) return;
    setQuery('');
    requestAnimationFrame(() => document.getElementById(`h-${target}`)?.scrollIntoView({ block: 'start' }));
  }, [target, q.data]);

  return (
    <div className="p-help">
      <div className="page-h">
        <h1>Help</h1>
        <span className="sub">How yt-triage works, in short answers. The ? button in the top bar shows help for the page you are on.</span>
      </div>
      <input type="search" className="help-search" placeholder="Search help, e.g. cookies, rating, cost" value={query}
        onChange={(e) => setQuery(e.target.value)} aria-label="Search help" />
      <Async q={q}>
        {(d) => query.trim() ? (
          <section className="help-topic">
            <h2>Results</h2>
            {searchEntries(d, query).map((e) => <Entry key={e.id} e={e} open />)}
            {!searchEntries(d, query).length && <p className="muted">Nothing found. Try other words, or ask the assistant.</p>}
          </section>
        ) : (
          <div className="help-layout">
            <div className="help-main">
              <Tours />
              {d.topics.map((t) => (
                <section key={t.slug} id={`t-${t.slug}`} className="help-topic">
                  <h2>{t.title}</h2>
                  {t.intro && <p className="muted">{t.intro}</p>}
                  {t.entries.map((e) => <Entry key={e.id} e={e} open={e.id === target} />)}
                </section>
              ))}
            </div>
            <Toc topics={d.topics} />
          </div>
        )}
      </Async>
    </div>
  );
}

/** Section list that stays in view: a right-hand column on wide screens, a sticky chip bar on narrow ones.
 *  The section being read is highlighted. */
function Toc({ topics }: { topics: HelpTopic[] }) {
  const items = [{ id: 'tours', title: 'Guided tour' }, ...topics.map((t) => ({ id: `t-${t.slug}`, title: t.title }))];
  const [active, setActive] = useState(items[0].id);
  useEffect(() => {
    // the active section is the last one whose top has passed the upper third of the screen
    const onScroll = () => {
      const line = window.innerHeight / 3;
      let cur = items[0].id;
      for (const it of items) {
        const el = document.getElementById(it.id);
        if (el && el.getBoundingClientRect().top <= line) cur = it.id;
      }
      // at the very bottom, the last sections can't reach the line: take the last one
      if (window.innerHeight + window.scrollY >= document.documentElement.scrollHeight - 2) cur = items[items.length - 1].id;
      setActive(cur);
    };
    onScroll();
    window.addEventListener('scroll', onScroll, { passive: true });
    window.addEventListener('resize', onScroll);
    return () => {
      window.removeEventListener('scroll', onScroll);
      window.removeEventListener('resize', onScroll);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [topics]);
  const jump = (id: string) => {
    document.getElementById(id)?.scrollIntoView({ behavior: 'smooth', block: 'start' });
    setActive(id);
  };
  return (
    <nav className="help-toc" aria-label="Help sections">
      <div className="toc-h">On this page</div>
      {items.map((it) => (
        <button key={it.id} type="button" className={active === it.id ? 'on' : ''} aria-current={active === it.id || undefined}
          onClick={() => jump(it.id)}>{it.title}</button>
      ))}
    </nav>
  );
}

/** Every tour chapter: start the full tour or replay one part. "updated" = changed since you took it. */
function Tours() {
  const { chapters, seen, startTour } = useGuidance();
  const tookAny = Object.keys(seen).length > 0;
  return (
    <section className="help-topic" id="tours">
      <h2>Guided tour</h2>
      <p className="muted">
        Short walkthroughs that point at the real buttons. <button className="primary small" onClick={() => startTour()}>
          {tookAny ? 'Take the full tour again' : 'Take the full tour'}</button>
      </p>
      <div className="tour-list">
        {chapters.map((c) => {
          const v = seen[c.id];
          const updated = tookAny && (v === undefined || v < c.version);
          return (
            <div key={c.id} className="tour-card">
              <h3>{c.title}{updated && <span className="badge upd">{v === undefined ? 'new' : 'updated'}</span>}</h3>
              <p>{c.summary}</p>
              <div>
                <button className="small" onClick={() => startTour(c.id)}>{v !== undefined ? 'Replay' : 'Start'}</button>
                {v !== undefined && !updated && <span className="done"> ✓ taken</span>}
              </div>
            </div>
          );
        })}
      </div>
    </section>
  );
}

function Entry({ e, open }: { e: HelpEntry; open?: boolean }) {
  return (
    <details id={`h-${e.id}`} className="help-entry" open={open}>
      <summary>{e.question}</summary>
      <HelpHtml html={e.html} />
    </details>
  );
}
