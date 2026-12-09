import { useEffect, useRef, useState } from 'react';

import { post } from '../api/client';
import { keys, queryClient } from '../api/queries';
import type { AppState, Job } from '../api/types';
import { agoUnix, since } from '../lib/format';

const ICON: Record<string, string> = { done: '✓', error: '⚠', warning: '⚠' };
const ORDER = { running: 0, error: 1, warning: 2, done: 3 } as const;

/** The activity chip in the top bar and its dropdown panel of recent jobs. */
export function Activity({ jobs }: { jobs: Job[] }) {
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLSpanElement>(null);
  const [, tick] = useState(0);

  useEffect(() => {
    if (!open) return;
    const t = setInterval(() => tick((n) => n + 1), 1000);  // live "running for …"
    const away = (e: MouseEvent) => !ref.current?.contains(e.target as Node) && setOpen(false);
    const esc = (e: KeyboardEvent) => e.key === 'Escape' && setOpen(false);
    document.addEventListener('click', away);
    document.addEventListener('keydown', esc);
    return () => {
      clearInterval(t);
      document.removeEventListener('click', away);
      document.removeEventListener('keydown', esc);
    };
  }, [open]);

  if (!jobs.length) return <span className="act" ref={ref} />;

  const run = jobs.filter((j) => j.state === 'running');
  const err = jobs.filter((j) => j.state === 'error');
  const warn = jobs.filter((j) => j.state === 'warning');
  let cls = 'done';
  let chip = (
    <>
      ✓ <span className="txt">All done</span>
    </>
  );
  if (run.length) {
    cls = 'running';
    chip = (
      <>
        <span className="spin" />
        <span className="txt">
          {run[0].label}
          {run[0].progress ? ` · ${run[0].progress}` : ''}
        </span>
        {run.length > 1 && <b> +{run.length - 1}</b>}
      </>
    );
  } else if (err.length) {
    cls = 'error';
    chip = <>⚠ <span className="txt">{err.length === 1 ? `${err[0].label} failed` : `${err.length} jobs failed`}</span></>;
  } else if (warn.length) {
    cls = 'warning';
    chip = (
      <>⚠ <span className="txt">{warn.length === 1 ? `${warn[0].label}: needs attention` : `${warn.length} warnings`}</span></>
    );
  }

  const dismiss = async (key?: string) => {
    const r = await post<{ jobs: Job[] }>('/api/jobs/dismiss', key ? { key } : {});
    queryClient.setQueryData<AppState>(keys.state, (s) => (s ? { ...s, jobs: r.jobs } : s));
  };

  return (
    <span className="act" ref={ref}>
      <button
        className={`chip ${cls}`}
        title="Show activity"
        aria-haspopup="true"
        aria-expanded={open}
        onClick={() => setOpen((o) => !o)}
      >
        {chip}
      </button>
      {open && (
        <div className="panel">
          <div className="panel-head">
            Activity <button onClick={() => void dismiss()}>Clear finished</button>
          </div>
          <div>
            {[...jobs]
              .sort((a, b) => ORDER[a.state] - ORDER[b.state] || b.started - a.started)
              .map((j) => (
                <div key={j.key + j.started} className={`jobcard ${j.state}`}>
                  <span className="ico">{j.state === 'running' ? <span className="spin" /> : ICON[j.state]}</span>
                  <div>
                    <div className="title">{j.label}</div>
                    <div className="meta">
                      {j.state === 'running'
                        ? `running for ${since(j.started)}`
                        : `${j.state === 'error' ? 'failed' : 'finished'} ${agoUnix(j.finished || j.started)} · took ${since(j.started, j.finished)}`}
                    </div>
                  </div>
                  {j.state === 'running' ? (
                    <span />
                  ) : (
                    <button className="x" title="Dismiss" onClick={() => void dismiss(j.key)}>
                      ×
                    </button>
                  )}
                  {j.state === 'running' && j.progress && <div className="msg muted">{j.progress}</div>}
                  {j.summary && <div className="msg">{j.summary}</div>}
                  {j.error && <div className="msg">{j.error}</div>}
                </div>
              ))}
          </div>
        </div>
      )}
    </span>
  );
}
