// driver.js wrapper: shows the steps of one segment (one page). Ported from the bis-portal guidance engine.
import { driver } from 'driver.js';
import type { Driver, DriveStep } from 'driver.js';
import 'driver.js/dist/driver.css';

import type { Step } from './types';

// pages load their data after rendering, so anchors can take a moment to appear
const ANCHOR_WAIT_MS = 3000;
// driver.js 1.14 writes negative sizes into its overlay path while animating between some steps
const STAGE = { animate: false, stagePadding: 6, stageRadius: 10 } as const;

/** Visible element for an anchor; hidden ones (collapsed sidebar, narrow screen) don't count */
export function findAnchor(anchor: string): Element | undefined {
  const el = document.querySelector(`[data-tour="${anchor}"]`);
  return el && el.getClientRects().length > 0 ? el : undefined;
}

/** Resolves once the first anchored step's element is there, or after a timeout (steps then show centred). */
function waitForAnchors(steps: Step[], signal: AbortSignal): Promise<void> {
  const first = steps.find((s) => s.anchor && !s.optional)?.anchor ?? steps.find((s) => s.anchor)?.anchor;
  return new Promise((resolve) => {
    if (!first || findAnchor(first)) return resolve();
    const started = Date.now();
    const timer = window.setInterval(() => {
      if (signal.aborted || findAnchor(first) || Date.now() - started > ANCHOR_WAIT_MS) {
        window.clearInterval(timer);
        resolve();
      }
    }, 100);
  });
}

export type SegmentCallbacks = {
  onStep: (step: number) => void;
  /** Past the last step */
  onDone: () => void;
  /** × or Escape */
  onClose: () => void;
  /** Only offered in the full tour */
  onSkipChapter?: () => void;
};

export type SegmentOptions = { steps: Step[]; startAt: number; chapterTitle: string; doneLabel: string };

/** Shows one segment. Returns a disposer that removes it without reporting a close. */
export function runSegment(options: SegmentOptions, cb: SegmentCallbacks): () => void {
  const abort = new AbortController();
  let instance: Driver | null = null;
  let finished = false;
  const finish = (then: () => void) => {
    if (finished) return;
    finished = true;
    instance?.destroy();
    then();
  };

  void waitForAnchors(options.steps, abort.signal).then(() => {
    if (abort.signal.aborted) return;
    const visible = options.steps.filter((s) => !s.optional || (s.anchor && findAnchor(s.anchor)));
    if (!visible.length) return finish(cb.onDone);
    const steps: DriveStep[] = visible.map((s) => ({
      element: s.anchor ? findAnchor(s.anchor) : undefined,
      popover: { title: s.title, description: s.body, side: s.side, align: s.align },
    }));

    instance = driver({
      steps,
      smoothScroll: true,
      allowClose: true,
      overlayClickBehavior: 'none',
      overlayOpacity: 0.55,
      ...STAGE,
      popoverClass: 'guidance-popover',
      showProgress: steps.length > 1,
      progressText: `${options.chapterTitle} · {{current}}/{{total}}`,
      nextBtnText: 'Next',
      prevBtnText: 'Back',
      doneBtnText: options.doneLabel,
      closeBtnLabel: 'End tour',
      onPopoverRender: (popover) => {
        if (!cb.onSkipChapter) return;
        const skip = document.createElement('button');
        skip.type = 'button';
        skip.className = 'guidance-skip';
        skip.textContent = 'Skip this part';
        skip.addEventListener('click', () => finish(() => cb.onSkipChapter?.()));
        popover.footer.prepend(skip);
      },
      onNextClick: () => {
        if (instance?.isLastStep()) return finish(cb.onDone);
        instance?.moveNext();
        cb.onStep(instance?.getActiveIndex() ?? 0);
      },
      onPrevClick: () => {
        instance?.movePrevious();
        cb.onStep(instance?.getActiveIndex() ?? 0);
      },
      onCloseClick: () => finish(cb.onClose),
      onDestroyed: (_el, _step, { reason }) => {
        if (reason === 'escape') finish(cb.onClose);
      },
    });
    instance.drive(Math.min(options.startAt, steps.length - 1));
  });

  return () => {
    abort.abort();
    finished = true;
    instance?.destroy();
  };
}

/** A single closing popover, e.g. pointing at the Help link after the full tour */
export function showNote(step: Step): void {
  const instance = driver({ popoverClass: 'guidance-popover', overlayOpacity: 0.55, ...STAGE, closeBtnLabel: 'Close' });
  instance.highlight({
    element: step.anchor ? findAnchor(step.anchor) : undefined,
    popover: {
      title: step.title, description: step.body, side: step.side, align: step.align,
      showButtons: ['next', 'close'], nextBtnText: 'Done', onNextClick: () => instance.destroy(),
    },
  });
}
