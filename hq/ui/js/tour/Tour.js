// The tour: offers itself on a first visit, and runs when asked (docs/design/ui.md, "The tour").
import { html, useCallback, useEffect, useState } from '../lib.js';
import { Invite } from './Invite.js';
import { KEY, recall, remember } from './memory.js';
import { onOpen } from './opener.js';
import { Run } from './Run.js';

/** Offers the tour once the first page has drawn; withdraws the offer when another tab has answered it. */
function useInvite() {
  const [invited, setInvited] = useState(false);
  useEffect(() => {
    if (recall().seen) return undefined;
    const timer = setTimeout(() => setInvited(!recall().seen), 500);
    const elsewhere = (e) => (e.key === KEY || e.key === null) && recall().seen && setInvited(false);
    window.addEventListener('storage', elsewhere);
    return () => {
      clearTimeout(timer);
      window.removeEventListener('storage', elsewhere);
    };
  }, []);
  return [invited, setInvited];
}

export function Tour() {
  const [invited, setInvited] = useInvite();
  const [run, setRun] = useState(null); // {step, origin, scroll}

  const start = useCallback(() => {
    const { step } = recall();
    remember({ seen: true });
    setInvited(false);
    setRun({ step, origin: location.hash || '#/', scroll: [window.scrollX, window.scrollY] });
  }, []);
  useEffect(() => onOpen(start), [start]);

  const dismiss = () => {
    remember({ seen: true });
    setInvited(false);
  };
  // The status is there before the offer, so that the offer is announced.
  return html`
    <p class="tour-sr" role="status">${invited && !run ? 'New here? A two-minute tour of HQ is offered.' : ''}</p>
    ${run ? html`<${Run} first=${run.step} origin=${run.origin} scroll=${run.scroll} onEnd=${() => setRun(null)} />`
    : invited && html`<${Invite} onStart=${start} onDismiss=${dismiss} />`}`;
}
