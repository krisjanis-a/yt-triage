import { dismissToast, toasts } from '../lib/toast';
import { useStore } from '../lib/store';

export function Toaster() {
  const list = useStore(toasts);
  return (
    <div id="toasts" aria-live="polite">
      {list.map((t) => (
        <div key={t.id} className={`toast ${t.type}${t.leaving ? ' out' : ''}`} role={t.type === 'error' ? 'alert' : 'status'}>
          <div className="body">
            {t.title && <b>{t.title}</b>}
            {t.message}
          </div>
          {t.action && (
            <button
              className="act-btn"
              onClick={() => {
                dismissToast(t.id);
                t.action!.fn();
              }}
            >
              {t.action.label}
            </button>
          )}
          <button className="x" aria-label="Close" onClick={() => dismissToast(t.id)}>
            ×
          </button>
        </div>
      ))}
    </div>
  );
}
