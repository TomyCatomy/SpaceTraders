// The detail pane of a list page: full width on a phone; Escape or Close leaves it.
import { html, useEffect, useRef } from '../lib.js';
import { go } from '../router.js';

export function Pane({ title, sub, closeHref, onClose, actions, children }) {
  const body = useRef(null);
  const close = onClose || (closeHref && (() => go(closeHref)));
  useEffect(() => { body.current.scrollTop = 0; }, [title]);
  useEffect(() => {
    const key = (e) => e.key === 'Escape' && !e.defaultPrevented && close?.();
    window.addEventListener('keydown', key);
    return () => window.removeEventListener('keydown', key);
  });
  return html`<aside class="pane" aria-label=${typeof title === 'string' ? title : 'Details'}>
    <header class="pane-head">
      <div><h2>${title}</h2>${sub && html`<p class="pane-sub">${sub}</p>`}</div>
      ${close && html`<button type="button" class="button button-small" onClick=${close}>Close</button>`}
    </header>
    ${actions && html`<div class="pane-actions">${actions}</div>`}
    <div class="pane-body" ref=${body}>${children}</div>
  </aside>`;
}
