import { useEffect, useRef, useState } from 'react';

import { get, post } from '../api/client';
import { keys, queryClient, useAction } from '../api/queries';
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

/** "Comment" button for a video in a list (Feed, channel, History, Curate). Opens a popup that loads the
 *  current comment for just this video (the lists don't carry comments) and saves it on Save / Ctrl+Enter.
 *  save: how to store it; the default updates a tracked video. */
export function CommentButton({
  videoId,
  title,
  save = (text) => post(`/api/video/${encodeURIComponent(videoId)}`, { notes: text }),
}: {
  videoId: string;
  title?: string | null;
  save?: (text: string) => Promise<unknown>;
}) {
  const [open, setOpen] = useState(false);
  return (
    <>
      <button type="button" className="ghost" title="Your comment on this video" onClick={() => setOpen(true)}>
        Comment
      </button>
      {open && <CommentDialog videoId={videoId} title={title} save={save} onClose={() => setOpen(false)} />}
    </>
  );
}

function CommentDialog({ videoId, title, save, onClose }: {
  videoId: string;
  title?: string | null;
  save: (text: string) => Promise<unknown>;
  onClose: () => void;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  const area = useRef<HTMLTextAreaElement>(null);
  const [loaded, setLoaded] = useState<string | null>(null);
  const [draft, setDraft] = useState('');
  const [busy, setBusy] = useState(false);
  const closeRef = useRef(onClose);
  closeRef.current = onClose;

  useEffect(() => {
    ref.current?.showModal();
    let live = true;
    get<{ notes: string }>(`/api/video/${encodeURIComponent(videoId)}/notes`)
      .then((r) => {
        if (!live) return;
        setLoaded(r.notes);
        setDraft(r.notes);
        requestAnimationFrame(() => area.current?.focus());
      })
      .catch((e: Error) => {
        if (!live) return;
        toast(e.message, { type: 'error', title: 'Comment not loaded' });
        closeRef.current();
      });
    return () => { live = false; };
  }, [videoId]);

  const submit = async () => {
    const next = draft.trim() ? draft : '';
    if (loaded === null || next === loaded) return onClose();
    setBusy(true);
    try {
      await save(next);
    } catch (e) {
      setBusy(false);
      toast((e as Error).message, { type: 'error', title: 'Comment not saved' });
      return;
    }
    void queryClient.invalidateQueries({ queryKey: keys.video(videoId) });
    toast(next ? 'Comment saved' : 'Comment removed', { type: 'success', ms: 2000 });
    onClose();
  };

  return (
    <dialog className="confirm comment-dlg" ref={ref} onClick={(e) => e.stopPropagation()}
      onCancel={(e) => { e.preventDefault(); onClose(); }}>
      <form method="dialog" onSubmit={(e) => { e.preventDefault(); void submit(); }}>
        <h3>My comment</h3>
        {title && <p className="dlg-sub">{title}</p>}
        <div className="dlg-body">
          {loaded === null ? <p className="muted small">Loading…</p> : (
            <textarea ref={area} className="comment-box" rows={5} value={draft} disabled={busy}
              placeholder="What you think of this video. Kept for later AI evaluation."
              onChange={(e) => setDraft(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) {
                  e.preventDefault();
                  void submit();
                }
              }} />
          )}
        </div>
        <div className="actions">
          <button type="button" onClick={onClose}>Cancel</button>
          <button type="submit" className="primary" disabled={loaded === null || busy}>Save</button>
        </div>
      </form>
    </dialog>
  );
}
