// The interest profile is stored as one Markdown text (the triage prompt reads it verbatim). The editor works on this
// structured form and writes the same Markdown back. Nothing is lost: prose inside a bucket becomes its notes, and
// sections the editor does not know are kept verbatim in `extra`.
import type { ProfileBucket, ProfileSuggestion } from '../api/types';

export const BUCKETS: ProfileBucket[] = ['watch', 'summary', 'skip'];

export interface Rule { id: string; text: string }
export interface BucketModel { title: string; rules: Rule[]; notes: string }
export interface ProfileModel {
  about: string;
  buckets: Record<ProfileBucket, BucketModel>;
  extra: string;
}

export const DEFAULT_TITLES: Record<ProfileBucket, string> = {
  watch: 'Watch (worth my time as a video)',
  summary: 'Summary is enough',
  skip: 'Skip',
};

const H1 = '# What I want from YouTube';
const STALE_HINT = /^\(Edit this in Settings\..*\)$/;  // the old default's instruction line: not useful to the model

let seq = 0;
export const newRule = (text = ''): Rule => ({ id: `r${++seq}`, text });

export function bucketOf(title: string): ProfileBucket | 'about' | null {
  const t = title.toLowerCase();
  if (t.includes('skip')) return 'skip';
  if (t.includes('summar')) return 'summary';
  if (t.includes('watch')) return 'watch';
  if (/about|context|who i am/.test(t)) return 'about';
  return null;
}

export function parse(md: string): ProfileModel {
  const m: ProfileModel = {
    about: '',
    buckets: {
      watch: { title: DEFAULT_TITLES.watch, rules: [], notes: '' },
      summary: { title: DEFAULT_TITLES.summary, rules: [], notes: '' },
      skip: { title: DEFAULT_TITLES.skip, rules: [], notes: '' },
    },
    extra: '',
  };
  const about: string[] = [];
  const notes: Record<ProfileBucket, string[]> = { watch: [], summary: [], skip: [] };
  const extra: string[] = [];
  const seen = new Set<string>();
  let cur: ProfileBucket | 'about' | 'pre' | 'extra' = 'pre';

  for (const line of md.split('\n')) {
    const h = line.match(/^#{2,3}\s+(.*)/);
    if (h) {
      const b = bucketOf(h[1]);
      if (b && !seen.has(b)) {
        seen.add(b);
        cur = b;
        if (b !== 'about') m.buckets[b].title = h[1].trim();
      } else {
        cur = 'extra';
        extra.push(line);
      }
      continue;
    }
    if (cur === 'extra') { extra.push(line); continue; }
    if (cur === 'pre') {
      if (/^#\s/.test(line) || STALE_HINT.test(line.trim())) continue;
      about.push(line);
      continue;
    }
    if (cur === 'about') { about.push(line); continue; }
    const bullet = line.match(/^\s*[-*]\s+(.*)$/);
    const rules = m.buckets[cur].rules;
    if (bullet) rules.push(newRule(bullet[1].trim()));
    else if (/^\s{2,}\S/.test(line) && rules.length) rules[rules.length - 1].text += ' ' + line.trim();  // wrapped bullet
    else notes[cur].push(line);
  }
  const block = (ls: string[]) => ls.join('\n').replace(/^\s*\n/, '').trim();
  m.about = block(about);
  for (const b of BUCKETS) m.buckets[b].notes = block(notes[b]);
  m.extra = block(extra);
  return m;
}

export function serialize(m: ProfileModel): string {
  const out = [H1, ''];
  if (m.about.trim()) out.push('## About me', m.about.trim(), '');
  for (const b of BUCKETS) {
    const k = m.buckets[b];
    out.push(`## ${k.title.trim() || DEFAULT_TITLES[b]}`);
    if (k.notes.trim()) out.push(k.notes.trim());
    for (const r of k.rules) if (r.text.trim()) out.push(`- ${r.text.trim()}`);
    out.push('');
  }
  if (m.extra.trim()) out.push(m.extra.trim(), '');
  return out.join('\n');
}

/** Canonical form, so formatting-only differences do not count as unsaved changes. */
export const normalize = (md: string) => serialize(parse(md));

const same = (a: string, b: string) => a.replace(/\s+/g, ' ').trim().toLowerCase() === b.replace(/\s+/g, ' ').trim().toLowerCase();

export function findRule(m: ProfileModel, text: string): { bucket: ProfileBucket; index: number } | null {
  for (const b of BUCKETS) {
    const i = m.buckets[b].rules.findIndex((r) => same(r.text, text));
    if (i >= 0) return { bucket: b, index: i };
  }
  return null;
}

function withRule(m: ProfileModel, bucket: ProfileBucket, text: string): [ProfileModel, string | null] {
  if (!text.trim() || findRule(m, text)) return [m, null];
  const r = newRule(text.trim());
  const k = m.buckets[bucket];
  return [{ ...m, buckets: { ...m.buckets, [bucket]: { ...k, rules: [...k.rules, r] } } }, r.id];
}

/** Apply one suggestion (or the chosen option of a question) to the draft. Returns the new model and the id of a
 *  rule to highlight, or an error message when the suggestion no longer fits the draft. */
export function applySuggestion(
  m: ProfileModel, s: ProfileSuggestion, option?: number,
): { model: ProfileModel; flash: string | null } | { error: string } {
  if (s.kind === 'question') {
    const o = option === undefined ? undefined : s.options[option];
    if (!o) return { error: 'Pick an answer' };
    if (!o.bucket) return { model: m, flash: null };
    const [model, flash] = withRule(m, o.bucket, o.rule);
    return { model, flash };
  }
  if (s.kind === 'about') {
    if (m.about.toLowerCase().includes(s.rule.trim().toLowerCase())) return { model: m, flash: null };
    return { model: { ...m, about: m.about.trim() ? `${m.about.trim()}\n${s.rule.trim()}` : s.rule.trim() }, flash: 'about' };
  }
  if (s.kind === 'add') {
    if (!BUCKETS.includes(s.bucket as ProfileBucket)) return { error: 'Unknown section' };
    const [model, flash] = withRule(m, s.bucket as ProfileBucket, s.rule);
    return { model, flash };
  }
  // move / remove: the rule must still be in the draft
  const at = findRule(m, s.existing);
  if (!at) return { error: `“${s.existing}” is no longer in the draft` };
  const src = m.buckets[at.bucket];
  const removed: ProfileModel = {
    ...m, buckets: { ...m.buckets, [at.bucket]: { ...src, rules: src.rules.filter((_, i) => i !== at.index) } },
  };
  if (s.kind === 'remove') return { model: removed, flash: null };
  const [model, flash] = withRule(removed, s.bucket as ProfileBucket, s.rule || src.rules[at.index].text);
  return { model, flash };
}
