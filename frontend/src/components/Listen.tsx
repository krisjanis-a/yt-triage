// "Listenable": the video works as audio only (in the background, like a podcast). Decided by your own toggle, else
// the channel default, else the AI's guess at triage.
import { useState } from 'react';

import { post } from '../api/client';
import { queryClient } from '../api/queries';
import type { ListenBy } from '../api/types';
import { toast } from '../lib/toast';

const BY: Record<ListenBy, string> = { you: 'set by you', channel: 'channel default', ai: "AI's guess" };

/** Tooltip text for a video's listenable state. */
export const listenTitle = (listen: number | null, by: ListenBy | null) =>
  listen === null ? 'Not known if it works as audio only'
    : `${listen ? 'Works as audio only, like a podcast' : 'Needs the screen'} (${by ? BY[by] : ''})`;

/** The 🎧 badge on a card; nothing when the video is not listenable. */
export function ListenBadge({ listen, by }: { listen: number | null; by: ListenBy | null }) {
  if (listen !== 1) return null;
  return <span className="badge listen" title={listenTitle(listen, by)}>🎧 listen</span>;
}

/** Yes / No / Auto for one video, on the video page. Auto = channel default, else the AI's guess. */
export function ListenSeg({ listen, by, onSet }: {
  listen: number | null;
  by: ListenBy | null;
  onSet: (v: boolean | null) => void;
}) {
  const mine = by === 'you';
  return (
    <span className="seg" title="Can you just listen to it, like a podcast? Your choice wins over the channel default and the AI">
      <button className={mine && listen === 1 ? 'primary' : ''} onClick={() => onSet(true)}>🎧 yes</button>
      <button className={mine && listen === 0 ? 'primary' : ''} onClick={() => onSet(false)}>needs screen</button>
      <button className={mine ? '' : 'primary'} onClick={() => onSet(null)}
        title="Use the channel default, else the AI's guess">auto</button>
    </span>
  );
}

/** Default for every video of a channel (followed or not). */
export function ChannelListenSelect({ channelId, value, onSaved }: {
  channelId: string;
  value: boolean | null;
  onSaved?: () => void;
}) {
  const stored = value === null ? '' : value ? 'yes' : 'no';
  const [v, setV] = useState(stored);
  const [server, setServer] = useState(stored);
  if (stored !== server) {  // refetched: show the server value
    setServer(stored);
    setV(stored);
  }
  const change = async (next: string) => {
    const prev = v;
    setV(next);
    try {
      await post(`/api/channels/${encodeURIComponent(channelId)}`, { listenable: next === '' ? null : next === 'yes' });
    } catch (e) {
      setV(prev);
      toast((e as Error).message, { type: 'error', title: 'Not saved' });
      return;
    }
    void queryClient.invalidateQueries({ queryKey: ['videos'] });
    onSaved?.();
  };
  return (
    <select value={v} onChange={(e) => void change(e.target.value)}
      title="Listenable default for this channel's videos. A video's own setting still wins">
      <option value="">🎧 Listen: AI decides</option>
      <option value="yes">🎧 Mostly listenable</option>
      <option value="no">🎧 Mostly needs screen</option>
    </select>
  );
}
