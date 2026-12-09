import { useState } from 'react';

import { post } from '../api/client';
import { useAction } from '../api/queries';
import { toast } from '../lib/toast';

/** "My comment" on a video or channel: saved when the field loses focus. `url` gets `{ [field]: text }`. */
export function CommentBox({ url, field, initial, placeholder, onSaved }: {
  url: string;
  field: string;
  initial: string;
  placeholder: string;
  onSaved?: () => void;
}) {
  const [value, setValue] = useState(initial);
  const [saved, setSaved] = useState(initial);
  const save = useAction((text: string) => post(url, { [field]: text }), {
    onSuccess: (_r, text) => {
      setSaved(text);
      toast('Comment saved', { type: 'success', ms: 2000 });
      onSaved?.();
    },
  });
  return (
    <textarea className="comment-box" rows={3} value={value} placeholder={placeholder}
      onChange={(e) => setValue(e.target.value)} onBlur={() => value !== saved && save.mutate(value)} />
  );
}
