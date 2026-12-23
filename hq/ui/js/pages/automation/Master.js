// The master switch: whether rules act, what that means for the idle ships now, and how often HQ looks.
import { send } from '../../api.js';
import { html, useState } from '../../lib.js';
import { Button } from '../../parts/Button.js';
import { ErrorNote } from '../../parts/ErrorNote.js';
import { NumberField } from '../../parts/Fields.js';
import { toast } from '../../parts/Toasts.js';
import { href } from '../../router.js';

const count = (list) => `${list.length} idle ship${list.length === 1 ? '' : 's'}`;
const links = (list) => list.slice(0, 6).map((e, i) => html`${i ? ', ' : ''}<a href=${href('fleet', e.ship)}>${e.ship}</a>`)
  .concat(list.length > 6 ? [` and ${list.length - 6} more`] : []);

function Waiting({ ships, on }) {
  const taken = ships.filter((s) => s.would === 'start' || s.would === 'join');
  const left = ships.filter((s) => s.would === 'no_match' || s.would === 'decline');
  const held = ships.filter((s) => s.would === 'hold');
  if (!ships.length) return html`<p>No ship is waiting for work.</p>`;
  return html`
    ${taken.length > 0 && html`<p>${count(taken)} ${on ? (taken.length > 1 ? 'get' : 'gets') : 'would get'} work
      ${' '}${on ? 'at the next scan' : 'if it were on'}: ${links(taken)}.</p>`}
    ${left.length > 0 && html`<p>${count(left)} ${left.length > 1 ? 'have' : 'has'} no rule that can take
      ${' '}${left.length > 1 ? 'them' : 'it'}: ${links(left)}.</p>`}
    ${held.length > 0 && html`<p class="muted">${count(held)} kept by a hold rule: ${links(held)}.</p>`}`;
}

function Rescan({ seconds }) {
  const [value, setValue] = useState(seconds);
  const [error, setError] = useState(null);
  const save = async (next) => {
    setError(null);
    try {
      await send('PATCH', '/automation', { rescan_seconds: next });
      toast(next == null ? 'Looks only when something happens' : `Looks every ${next} s`);
    } catch (e) { setError(e); }
  };
  return html`<form class="automation-rescan" onSubmit=${(e) => { e.preventDefault(); save(value); }}>
    <${NumberField} label="Look for idle ships every (seconds)" min="1" step="any" value=${value} onInput=${setValue}
      hint=${seconds == null ? 'Now only when something happens.' : 'Also looks whenever something happens.'} />
    <${Button} small type="submit" disabled=${value === seconds || !(value > 0)}>Save interval<//>
    ${seconds != null && html`<${Button} small kind="quiet" onClick=${() => save(null)}>Only on events<//>`}
    <${ErrorNote} error=${error} />
  </form>`;
}

export function Master({ settings, preview }) {
  const [busy, setBusy] = useState(false);
  const on = settings.enabled;
  const flip = async () => {
    setBusy(true);
    try {
      await send('PATCH', '/automation', { enabled: !on });
      toast(on ? 'Automation turned off' : 'Automation turned on');
    } catch (e) { toast(e.message, 'alert'); }
    setBusy(false);
  };
  return html`<section class="automation-master ${on ? '' : 'off'}">
    <div class="automation-state">
      <p class="automation-word">${on ? 'On' : 'Off'}</p>
      <${Button} kind=${on ? 'plain' : 'primary'} busy=${busy} onClick=${flip}>
        ${on ? 'Turn automation off' : 'Turn automation on'}<//>
    </div>
    <div class="automation-meaning">
      <p class="automation-lead">${on ? 'Rules give idle ships work.'
        : 'No rule starts or joins anything. Running operations carry on.'}</p>
      <${ErrorNote} error=${preview.error} onRetry=${preview.reload} />
      ${preview.data && html`<${Waiting} ships=${preview.data.ships} on=${on} />`}
    </div>
    <${Rescan} key=${String(settings.rescan_seconds)} seconds=${settings.rescan_seconds} />
  </section>`;
}
