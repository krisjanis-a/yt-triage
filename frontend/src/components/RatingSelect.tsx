import { useState } from 'react';

import { post } from '../api/client';
import { keys, queryClient } from '../api/queries';
import { choose } from '../lib/dialog';
import { kick } from '../lib/jobs';
import { toast } from '../lib/toast';

const OPTIONS = Array.from({ length: 11 }, (_, i) => 10 - i);
const rateClass = (value: string, flash: number) => `rate${value === '' ? ' unrated' : ''}${flash ? ' saved' : ''}`;

/** <option>s for a 0-10 rating; '' = unrated. Channel ratings 0 and 10 are rules, so they say so.
 *  The current value shows as "★ n" (a hidden option), so channel and video selects look the same. */
export function RatingOptions({ kind = 'channel', value }: { kind?: 'channel' | 'video'; value: string }) {
  return (
    <>
      {value !== '' && <option value={value} hidden>★ {value}</option>}
      <option value="">☆ Rate</option>
      {OPTIONS.map((n) => (
        <option key={n} value={n}>
          {n}
          {kind === 'channel' && (n === 10 ? ' · always watch' : n === 0 ? ' · mute' : '')}
        </option>
      ))}
      {value !== '' && <option value="">Clear rating</option>}
    </>
  );
}

/** Your 0-10 rating of one video, saved on change (no prompt; it does not re-triage anything).
 *  save: how to store it ('' = clear); the default updates a tracked video. */
export function VideoRatingSelect({
  videoId,
  rating,
  onSaved,
  save = (v) => post(`/api/video/${encodeURIComponent(videoId)}`, { user_rating: v }),
}: {
  videoId: string;
  rating: number | null;
  onSaved?: (rating: number | null) => void;
  save?: (value: string) => Promise<unknown>;
}) {
  const stored = rating === null ? '' : String(rating);
  const [value, setValue] = useState(stored);
  const [saved, setSaved] = useState(stored);
  const [flash, setFlash] = useState(0);
  if (stored !== saved) {  // the server value changed (refetch): show it
    setSaved(stored);
    setValue(stored);
  }
  const change = async (next: string) => {
    setValue(next);
    try {
      await save(next);
    } catch (e) {
      toast((e as Error).message, { type: 'error', title: 'Rating not saved' });
      setValue(saved);
      return;
    }
    setFlash((n) => n + 1);
    onSaved?.(next === '' ? null : Number(next));
  };
  return (
    <select
      key={flash}
      className={rateClass(value, flash)}
      value={value}
      title="Your rating of this video, 0-10"
      onClick={(e) => e.stopPropagation()}
      onChange={(e) => void change(e.target.value)}
    >
      <RatingOptions kind="video" value={value} />
    </select>
  );
}

/** A channel's rating, saved on change. Asks whether to re-triage existing videos, then shows the new rating at once:
 *  the save runs in the background (a failed save puts the old value back) and any re-triage is a background job. */
export function RatingSelect({
  channelId,
  rating,
  onChange,
  onSaved,
  title = 'Channel rating 0-10',
}: {
  channelId: string;
  rating: number | null;
  /** right away, before the save (visuals); called again with the old value if the save fails */
  onChange?: (rating: number | null) => void;
  /** once the server has it (safe to refetch) */
  onSaved?: (rating: number | null) => void;
  title?: string;
}) {
  const stored = rating === null ? '' : String(rating);
  const [value, setValue] = useState(stored);
  const [saved, setSaved] = useState(stored);
  const [flash, setFlash] = useState(0);
  const [server, setServer] = useState(stored);  // last value seen from props
  if (stored !== server) {  // the server value changed (refetch): show it
    setServer(stored);
    setSaved(stored);
    setValue(stored);
  }

  const change = async (next: string) => {
    const prev = saved;
    setValue(next);
    const choice = await choose({
      title: 'Apply to existing videos too?', ok: 'Also existing', cancel: 'Only new videos',
      message: "The new rating always applies to future videos. Re-triage this channel's unwatched videos now as well?",
    });
    if (!choice) return setValue(prev);
    // optimistic: the rating is the user's fact, show it now
    setSaved(next);
    setFlash((n) => n + 1);
    const toNum = (v: string) => (v === '' ? null : Number(v));
    onChange?.(toNum(next));
    try {
      await post(`/api/channels/${encodeURIComponent(channelId)}`, { rating: next, apply: choice === 'ok' });
    } catch (e) {
      toast((e as Error).message, { type: 'error', title: 'Rating not saved' });
      setSaved(prev);
      setValue(prev);
      onChange?.(toNum(prev));
      return;
    }
    onSaved?.(toNum(next));
    // mark the channel list stale without refetching now: a refetch re-sorts it under the cursor
    void queryClient.invalidateQueries({ queryKey: keys.channels, refetchType: 'none' });
    if (choice === 'ok') {
      void post('/api/triage').catch(() => {}).then(kick);
    }
  };

  return (
    <select
      key={flash}  // re-mount restarts the "saved" flash animation
      className={rateClass(value, flash)}
      value={value}
      title={title}
      onClick={(e) => e.stopPropagation()}
      onChange={(e) => void change(e.target.value)}
    >
      <RatingOptions value={value} />
    </select>
  );
}
