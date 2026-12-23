// A button whose second click runs it: for anything that stops, sells or buys.
import { html, useEffect, useRef, useState } from '../lib.js';
import { Button } from './Button.js';
import { toast } from './Toasts.js';

export function ConfirmButton({ label, confirm, onConfirm, done, kind, small, disabled }) {
  const [armed, setArmed] = useState(0);
  const [busy, setBusy] = useState(false);
  const mounted = useRef(true);
  useEffect(() => () => { mounted.current = false; }, []);
  useEffect(() => {
    if (!armed) return undefined;
    const timer = setTimeout(() => setArmed(0), 5000);
    return () => clearTimeout(timer);
  }, [armed]);

  async function click() {
    if (!armed) return setArmed(Date.now());
    if (Date.now() - armed < 300) return undefined; // a double click is not a confirmation
    setArmed(0);
    setBusy(true);
    try {
      await onConfirm();
      if (done) toast(done);
    } catch (error) {
      toast(error.message, 'alert');
    } finally {
      if (mounted.current) setBusy(false);
    }
    return undefined;
  }

  const disarm = (e) => e.key === 'Escape' && armed && (e.stopPropagation(), setArmed(0));
  return html`<span class="confirm ${armed ? 'armed' : ''}">
    <${Button} kind=${kind} small=${small} busy=${busy} disabled=${disabled} onClick=${click}
      onBlur=${() => setArmed(0)} onKeyDown=${disarm}>
      <span aria-live="polite">${armed ? confirm || `Confirm: ${label.toLowerCase()}` : label}</span>
    <//>
  </span>`;
}
