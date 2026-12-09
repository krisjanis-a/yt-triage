import { useState } from 'react';

import { post } from '../api/client';
import { keys, queryClient } from '../api/queries';
import { choose } from '../lib/dialog';
import { kick } from '../lib/jobs';
import { toast } from '../lib/toast';

const OPTIONS = Array.from({ length: 11 }, (_, i) => 10 - i);

/** <option>s for a 0-10 rating; '' = unrated. Channel ratings 0 and 10 are rules, so they say so. */
export function RatingOptions({ kind = 'channel' }: { kind?: 'channel' | 'video' }) {
  return (
    <>
      <option value="">{kind === 'video' ? 'Rate' : 'Unrated'}</option>
      {OPTIONS.map((n) => (
        <option key={n} value={n}>
          {n}
          {kind === 'channel' && (n === 10 ? ' · always watch' : n === 0 ? ' · mute' : '')}
        </option>
      ))}
      {kind === 'video' && <option value="">Clear rating</option>}
    </>
  );
}

/** Your 0-10 rating of one video, saved on change (no prompt; it does not re-triage anything). */
export function VideoRatingSelect({
  videoId,
  rating,
  onSaved,
}: {
  videoId: string;
  rating: number | null;
  onSaved?: (rating: number | null) => void;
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
      await post(`/api/video/${encodeURIComponent(videoId)}`, { user_rating: next });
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
      className={`vrate ${value === '' ? 'unrated' : ''} ${flash ? 'saved' : ''}`}
      value={value}
      title="Your rating of this video, 0-10"
      onClick={(e) => e.stopPropagation()}
      onChange={(e) => void change(e.target.value)}
    >
      {value !== '' && <option value={value} hidden>★ {value}</option>}
      <RatingOptions kind="video" />
    </select>
  );
}

/** A channel's rating, saved on change. Asks whether to re-triage existing videos; Esc or a failed save puts the
 *  stored value back. */
export function RatingSelect({
  channelId,
  rating,
  onSaved,
  title = 'Channel rating 0-10',
}: {
  channelId: string;
  rating: number | null;
  onSaved?: (rating: number | null) => void;
  title?: string;
}) {
  const stored = rating === null ? '' : String(rating);
  const [value, setValue] = useState(stored);
  const [saved, setSaved] = useState(stored);
  const [busy, setBusy] = useState(false);
  const [flash, setFlash] = useState(0);
  if (stored !== saved && !busy) {  // the server value changed (refetch): show it
    setSaved(stored);
    setValue(stored);
  }

  const change = async (next: string) => {
    setValue(next);
    const choice = await choose({
      title: 'Apply to existing videos too?', ok: 'Also existing', cancel: 'Only new videos',
      message: "The new rating always applies to future videos. Re-triage this channel's unwatched videos now as well?",
    });
    if (!choice) return setValue(saved);
    setBusy(true);
    try {
      await post(`/api/channels/${encodeURIComponent(channelId)}`, { rating: next, apply: choice === 'ok' });
    } catch (e) {
      toast((e as Error).message, { type: 'error', title: 'Rating not saved' });
      setValue(saved);
      return;
    } finally {
      setBusy(false);
    }
    setSaved(next);
    setFlash((n) => n + 1);
    const r = next === '' ? null : Number(next);
    onSaved?.(r);
    // mark the channel list stale without refetching now: a refetch re-sorts it (muted go last) under the cursor
    void queryClient.invalidateQueries({ queryKey: keys.channels, refetchType: 'none' });
    if (choice === 'ok') {
      await post('/api/triage').catch(() => {});
      kick();
    }
  };

  return (
    <select
      key={flash}  // re-mount restarts the "saved" flash animation
      className={flash ? 'saved' : undefined}
      value={value}
      disabled={busy}
      title={title}
      onChange={(e) => void change(e.target.value)}
    >
      <RatingOptions />
    </select>
  );
}
