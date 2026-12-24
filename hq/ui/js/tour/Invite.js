// The first visit's offer: docked in a corner, not modal. Toasts move up so it never covers one.
import { html, useLayoutEffect, useRef } from '../lib.js';
import { Button } from '../parts/Button.js';

export function Invite({ onStart, onDismiss }) {
  const box = useRef(null);
  useLayoutEffect(() => {
    const root = document.documentElement;
    const seen = new ResizeObserver(() => root.style.setProperty('--tour-invite', `${box.current.offsetHeight}px`));
    seen.observe(box.current);
    return () => {
      seen.disconnect();
      root.style.removeProperty('--tour-invite');
    };
  }, []);
  return html`<aside class="tour-invite" aria-labelledby="tour-invite-title" ref=${box}>
    <h2 id="tour-invite-title">New here?</h2>
    <p>A two-minute tour shows what each page is for. It only points at things; it never gives an order to a ship.</p>
    <div class="tour-buttons">
      <${Button} kind="primary" onClick=${onStart}>Start the tour<//>
      <${Button} kind="quiet" onClick=${onDismiss}>Not now<//>
    </div>
  </aside>`;
}
