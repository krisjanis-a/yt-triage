import { useEffect, useRef } from 'react';

import { dialogs, type DialogChoice } from '../lib/dialog';
import { useStore } from '../lib/store';

/** Renders the one confirm dialog opened via confirm()/choose(). Esc resolves '' (dismissed). */
export function DialogHost() {
  const d = useStore(dialogs);
  const ref = useRef<HTMLDialogElement>(null);
  const okRef = useRef<HTMLButtonElement>(null);
  const cancelRef = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    const el = ref.current;
    if (!el || !d) return;
    if (!el.open) el.showModal();
    (d.danger ? cancelRef : okRef).current?.focus();
  }, [d]);

  const close = (v: DialogChoice) => {
    const cur = dialogs.get();
    dialogs.set(null);
    ref.current?.close();
    cur?.resolve(v);
  };

  return (
    <dialog
      className="confirm"
      ref={ref}
      onCancel={(e) => {
        e.preventDefault();
        close('');
      }}
    >
      {d && (
        <form method="dialog" onSubmit={(e) => e.preventDefault()}>
          <h3>{d.title}</h3>
          {d.message && <p id="cf-msg">{d.message}</p>}
          <div className="actions">
            <button type="button" ref={cancelRef} onClick={() => close('cancel')}>
              {d.cancel ?? 'Cancel'}
            </button>
            <button type="button" ref={okRef} className={d.danger ? 'danger' : 'primary'} onClick={() => close('ok')}>
              {d.ok ?? 'Confirm'}
            </button>
          </div>
        </form>
      )}
    </dialog>
  );
}
