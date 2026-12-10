// "Watched" plus how much of it you watched. The percent feeds the estimated watch time (History, Settings);
// a watched video without one counts at the assumed % (config general.assume_watched_pct, 100 by default).
import { useEffect, useRef, useState, type FormEvent } from 'react';

export const PCTS = [10, 25, 50, 75, 100];

/** onToggle: the main button marks watched / not watched (amount unknown). Without it (History: always watched)
 *  the main button opens the picker too. onPct: an amount was picked (also marks it watched); null = unknown. */
export function WatchedButton({ watched, pct, onToggle, onPct }: {
  watched: boolean;
  pct: number | null;
  onToggle?: () => void;
  onPct: (pct: number | null) => void;
}) {
  const [open, setOpen] = useState(false);
  const [custom, setCustom] = useState('');
  const ref = useRef<HTMLSpanElement>(null);
  useEffect(() => {  // close on a click outside or Esc
    if (!open) return;
    const click = (e: MouseEvent) => !ref.current?.contains(e.target as Node) && setOpen(false);
    const key = (e: KeyboardEvent) => e.key === 'Escape' && setOpen(false);
    document.addEventListener('mousedown', click);
    document.addEventListener('keydown', key);
    return () => {
      document.removeEventListener('mousedown', click);
      document.removeEventListener('keydown', key);
    };
  }, [open]);

  const pick = (p: number | null) => {
    setOpen(false);
    setCustom('');
    if (p !== pct || !watched) onPct(p);
  };
  const submit = (e: FormEvent) => {
    e.preventDefault();
    const n = Math.round(Number(custom));
    if (n >= 1 && n <= 100) pick(n);
  };
  const label = watched ? `✓ Watched${pct !== null ? ` ${pct}%` : ''}` : 'Watched';

  return (
    <span className={`watched-ctl${onToggle ? ' split' : ''}`} ref={ref} onClick={(e) => e.stopPropagation()}>
      <button type="button" className={`ghost ${watched ? 'cur' : ''}`}
        onClick={onToggle ?? (() => setOpen(!open))}
        title={onToggle
          ? (watched ? 'Mark as not watched' : 'I watched this: it leaves the Feed')
          : 'How much of it you watched (for your watch time)'}>
        {label}
      </button>
      {onToggle && (
        <button type="button" className={`ghost caret ${open || watched ? 'cur' : ''}`} aria-expanded={open}
          aria-label="How much did you watch?" title="How much did you watch? (also marks it watched)"
          onClick={() => setOpen(!open)}>▾</button>
      )}
      {open && (
        <span className="watched-pop" role="dialog" aria-label="How much did you watch?">
          <span className="muted small">How much did you watch?</span>
          <span className="pcts">
            {PCTS.map((p) => (
              <button key={p} type="button" className={`ghost ${watched && pct === p ? 'cur' : ''}`} onClick={() => pick(p)}>
                {p}%
              </button>
            ))}
          </span>
          <form className="pct-own" onSubmit={submit}>
            <input type="number" min={1} max={100} step={1} value={custom} placeholder="Other %"
              onChange={(e) => setCustom(e.target.value)} aria-label="Watched percent, 1-100" />
            <button type="submit" className="ghost" disabled={!(Number(custom) >= 1 && Number(custom) <= 100)}>Set</button>
          </form>
          {watched && pct !== null && (
            <button type="button" className="ghost small" onClick={() => pick(null)}
              title="Forget the amount: watch time counts it at the assumed percent">Don't know</button>
          )}
        </span>
      )}
    </span>
  );
}
