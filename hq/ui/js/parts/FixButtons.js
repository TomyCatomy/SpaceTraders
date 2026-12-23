// The requests an error or an attention item offers, as buttons.
import { send } from '../api.js';
import { html, useState } from '../lib.js';
import { go } from '../router.js';
import { Button } from './Button.js';
import { ConfirmButton } from './ConfirmButton.js';
import { capital, destructive, pageFor } from './fixes.js';
import { toast } from './Toasts.js';

function Fix({ fix, small, onDone }) {
  const [busy, setBusy] = useState(false);
  const label = capital(fix.label);
  async function run() {
    await send(fix.method, fix.path, fix.body);
    toast(`Done: ${fix.label}`);
    onDone?.(fix);
  }
  if (fix.method === 'GET') {
    return html`<${Button} small=${small} href=${pageFor(fix.path)}
      onClick=${() => { go(pageFor(fix.path)); onDone?.(fix); }}>${label}<//>`;
  }
  if (destructive(fix)) return html`<${ConfirmButton} small=${small} label=${label} onConfirm=${run} />`;
  const click = async () => {
    setBusy(true);
    try {
      await run();
    } catch (error) {
      toast(error.message, 'alert');
    }
    setBusy(false);
  };
  return html`<${Button} small=${small} busy=${busy} onClick=${click}>${label}<//>`;
}

export function FixButtons({ fix, small = true, onDone }) {
  if (!fix?.length) return null;
  return html`<span class="fixes">${fix.map((f, i) => html`<${Fix} key=${`${i} ${f.method} ${f.path}`} fix=${f}
    small=${small} onDone=${onDone} />`)}</span>`;
}
