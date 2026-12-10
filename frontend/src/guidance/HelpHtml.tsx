import type { MouseEvent } from 'react';
import { useNavigate } from 'react-router';

/** Markdown rendered on the server (sanitized): help and chat answers. Links inside the app (/help#…, /video/…) use
 *  the client router. */
export function HelpHtml({ html, onNavigate }: { html: string; onNavigate?: () => void }) {
  const navigate = useNavigate();
  const click = (e: MouseEvent) => {
    const a = (e.target as HTMLElement).closest('a');
    const href = a?.getAttribute('href');
    if (!href || !href.startsWith('/') || href.startsWith('//') || e.metaKey || e.ctrlKey) return;
    e.preventDefault();
    onNavigate?.();
    navigate(href);
  };
  return <div className="md" onClick={click} dangerouslySetInnerHTML={{ __html: html }} />;
}
