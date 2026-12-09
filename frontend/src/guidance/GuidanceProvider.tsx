import { createContext, useContext, useEffect, useRef, useState, type ReactNode } from 'react';
import { useLocation, useNavigate } from 'react-router';

import { toast } from '../lib/toast';
import { CHAPTERS } from './tour/chapters';
import { runSegment, showNote } from './tour/engine';
import type { Chapter, Run } from './tour/types';
import '../styles/guidance.css';

export type PanelTab = 'page' | 'ask';

type GuidanceValue = {
  panel: PanelTab | null;
  /** help entry the panel was opened on (a HelpTip), shown first and open */
  focus: string | null;
  openPanel: (tab?: PanelTab, focus?: string) => void;
  closePanel: () => void;
  chapters: Chapter[];
  /** chapter id -> version the user finished */
  seen: Record<string, number>;
  /** a chapter changed since it was seen, or one was added after the user took the tour */
  hasUpdates: boolean;
  tourActive: boolean;
  /** Full tour without an id, otherwise that chapter (from `segment`) */
  startTour: (chapterId?: string, segment?: number) => void;
};

const Ctx = createContext<GuidanceValue | null>(null);

export function useGuidance(): GuidanceValue {
  const v = useContext(Ctx);
  if (!v) throw new Error('useGuidance() needs a <GuidanceProvider>');
  return v;
}

// Tour state lives in localStorage: one user, one browser; a reload resumes where it stopped.
const RUN_KEY = 'guide.run';
const SEEN_KEY = 'guide.seen';
function load<T>(key: string, fallback: T): T {
  try {
    return (JSON.parse(localStorage.getItem(key) ?? '') as T) ?? fallback;
  } catch {
    return fallback;
  }
}
const save = (key: string, value: unknown) =>
  value === null ? localStorage.removeItem(key) : localStorage.setItem(key, JSON.stringify(value));

/** Help panel and guided tour. Lives in Layout, so it survives page changes. */
export function GuidanceProvider({ children }: { children: ReactNode }) {
  const navigate = useNavigate();
  const { pathname: path } = useLocation();
  const [panel, setPanel] = useState<PanelTab | null>(null);
  const [focus, setFocus] = useState<string | null>(null);
  const [seen, setSeen] = useState<Record<string, number>>(() => load(SEEN_KEY, {}));
  // Changes per segment (restarts the popovers); the step within a segment is only tracked in runRef
  const [run, setRunState] = useState<Run | null>(() => load<Run | null>(RUN_KEY, null));
  const runRef = useRef<Run | null>(run);
  // the page a tour navigation started from, to hide "paused" while it navigates
  const [leftFrom, setLeftFrom] = useState<string | null>(null);

  const byId = (id: string) => CHAPTERS.find((c) => c.id === id);
  const setRun = (next: Run | null) => {
    runRef.current = next;
    setRunState(next);
    save(RUN_KEY, next);
  };

  const go = async (target: Run) => {
    const segment = byId(target.chapter)?.segments[target.segment];
    if (!segment || segment.match(window.location.pathname)) return;
    setLeftFrom(window.location.pathname);
    const url = await segment.url();
    if (!segment.match(url.split('?')[0])) {  // nothing to show yet (e.g. no video stored): skip this chapter
      toast(`Skipped “${byId(target.chapter)?.title}”: nothing to show yet.`);
      nextChapter(target);
      return;
    }
    navigate(url);
  };

  const startTour = (chapterId?: string, segment = 0) => {
    const chapter = chapterId ? byId(chapterId) : CHAPTERS[0];
    if (!chapter) return;
    setPanel(null);
    const next: Run = { mode: chapterId ? 'single' : 'full', chapter: chapter.id, segment, step: 0 };
    setRun(next);
    void go(next);
  };

  const markSeen = (id: string) => setSeen((s) => {
    const next = { ...s, [id]: byId(id)?.version ?? 1 };
    save(SEEN_KEY, next);
    return next;
  });

  const end = () => {
    setRun(null);
    toast('Tour ended. Replay any part from Help.');
  };

  const nextChapter = (current: Run) => {
    const following = current.mode === 'full' ? CHAPTERS[CHAPTERS.findIndex((c) => c.id === current.chapter) + 1] : undefined;
    if (following) {
      const next: Run = { ...current, chapter: following.id, segment: 0, step: 0 };
      setRun(next);
      void go(next);
      return;
    }
    setRun(null);
    if (current.mode === 'full') {
      showNote({ anchor: 'mast.help', title: "You're all set", side: 'bottom', align: 'end',
        body: 'That was the whole tour. The ? button has help for every page, and Help lets you replay any part.' });
    } else {
      toast('Done. Replay it any time from Help.', { type: 'success' });
    }
  };

  const segmentDone = (current: Run) => {
    const chapter = byId(current.chapter);
    if (chapter && current.segment + 1 < chapter.segments.length) {
      const next: Run = { ...current, segment: current.segment + 1, step: 0 };
      setRun(next);
      void go(next);
      return;
    }
    markSeen(current.chapter);
    nextChapter(current);
  };

  const chapter = run ? byId(run.chapter) : undefined;
  const segment = run && chapter ? chapter.segments[run.segment] : undefined;
  const onSegmentPage = segment?.match(path) ?? false;

  useEffect(() => {
    const current = runRef.current;
    if (!run || !current || !chapter || !segment || !onSegmentPage) return;
    const lastSegment = run.segment === chapter.segments.length - 1;
    const lastChapter = run.mode === 'single' || CHAPTERS.at(-1)?.id === chapter.id;
    return runSegment(
      { steps: segment.steps, startAt: current.step, chapterTitle: chapter.title,
        doneLabel: lastSegment && lastChapter ? 'Finish' : 'Next' },
      {
        onStep: (step) => {
          if (runRef.current) setRun({ ...runRef.current, step });
        },
        onDone: () => segmentDone(runRef.current ?? run),
        onClose: end,
        onSkipChapter: run.mode === 'full' ? () => nextChapter(runRef.current ?? run) : undefined,
      },
    );
    // restart only when the segment or the page changes, not on every render (onStep re-renders)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [run?.chapter, run?.segment, run?.mode, onSegmentPage, path]);

  // a chapter that no longer exists (renamed in a newer version)
  const orphaned = run !== null && (!chapter || !segment);
  useEffect(() => {
    if (orphaned) setRun(null);
  }, [orphaned]);

  const paused = run !== null && segment !== undefined && !onSegmentPage && leftFrom !== path;
  const hasUpdates = Object.keys(seen).length > 0 && CHAPTERS.some((c) => (seen[c.id] ?? 0) < c.version);

  const value: GuidanceValue = {
    panel,
    focus,
    openPanel: (tab = 'page', entry) => {
      setPanel(tab);
      setFocus(entry ?? null);
    },
    closePanel: () => setPanel(null),
    chapters: CHAPTERS,
    seen,
    hasUpdates,
    tourActive: run !== null,
    startTour,
  };
  return (
    <Ctx.Provider value={value}>
      {children}
      {paused && chapter && (
        <div className="tour-paused" role="status">
          <span>Tour paused: {chapter.title}</span>
          <button className="primary small" onClick={() => runRef.current && void go(runRef.current)}>Continue</button>
          <button className="ghost small" onClick={() => setRun(null)}>End</button>
        </div>
      )}
    </Ctx.Provider>
  );
}
