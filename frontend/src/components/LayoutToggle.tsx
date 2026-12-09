import type { Layout } from '../lib/prefs';
import { Icon } from './Icon';

const OPTS: [Layout, string][] = [['list', 'List'], ['grid3', 'Grid, 3 per row'], ['grid5', 'Grid, 5 per row']];

/** List / 3-column grid / 5-column grid switch. */
export function LayoutToggle({ value, onChange }: { value: Layout; onChange: (v: Layout) => void }) {
  return (
    <span className="seg layout-toggle" role="group" aria-label="Layout">
      {OPTS.map(([v, label]) => (
        <button key={v} type="button" className={`icon ${value === v ? 'primary' : ''}`} title={label} aria-label={label}
          aria-pressed={value === v} onClick={() => onChange(v)}>
          <Icon name={v} />
        </button>
      ))}
    </span>
  );
}
