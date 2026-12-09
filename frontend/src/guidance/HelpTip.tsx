import { useGuidance } from './GuidanceProvider';

/** A small ? next to a control: opens the help panel on one help entry (yttriage/help/*.md id).
 *  tests/test_help.py checks that every id used here exists. */
export function HelpTip({ id, label = 'What is this?' }: { id: string; label?: string }) {
  const { openPanel } = useGuidance();
  return (
    <button type="button" className="help-tip" title={label} aria-label={label}
      onClick={(e) => { e.preventDefault(); e.stopPropagation(); openPanel('page', id); }}>?</button>
  );
}
