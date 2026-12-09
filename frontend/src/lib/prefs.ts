import { useEffect } from 'react';

import { createStore, useStore } from './store';

// Thumbnails on/off (on unless switched off); pages show images only when on. Kept as a body class so the
// existing CSS (body.thumbs …) keeps working.
const thumbs = createStore(localStorage.getItem('thumbs') !== '');

export function useThumbs(): [boolean, (on: boolean) => void] {
  const on = useStore(thumbs);
  useEffect(() => {
    document.body.classList.toggle('thumbs', on);
  }, [on]);
  return [
    on,
    (v: boolean) => {
      localStorage.setItem('thumbs', v ? '1' : '');
      thumbs.set(v);
    },
  ];
}
