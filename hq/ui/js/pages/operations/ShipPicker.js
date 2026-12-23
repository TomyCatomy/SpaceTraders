// A checklist of ships, free ones first; a ship that does not fit says why.
import { waypoint, words } from '../../format.js';
import { html, useState } from '../../lib.js';
import { State } from '../../parts/State.js';
import { freeFirst, problem } from './eligible.js';
import { shortShip } from './words.js';

export function ShipPicker({ ships, spec, chosen, onChange, max, taken = [], label, busy }) {
  const [all, setAll] = useState(false);
  const fit = (s) => !problem(s, spec.prerequisites);
  const list = freeFirst(ships.filter((s) => !taken.includes(s.symbol)));
  const shown = list.filter((s) => chosen.includes(s.symbol) || all || (fit(s) && (s.state === 'idle'
    || s.state === 'held')));
  const full = max != null && chosen.length >= max;
  const toggle = (symbol, on) => onChange(on ? [...(max === 1 ? [] : chosen), symbol]
    : chosen.filter((s) => s !== symbol));
  return html`<fieldset class="ops-picker"><legend class="visually-hidden">${label}</legend>
    ${!shown.length && html`<p class="muted">No free ship fits.</p>`}
    <div class="ops-picker-list">${shown.map((s) => {
      const why = problem(s, spec.prerequisites) || (s.state === 'incoming' ? 'not delivered yet' : '')
        || (s.state === 'working' && !busy ? 'working elsewhere' : '');
      const on = chosen.includes(s.symbol);
      return html`<label key=${s.symbol} class="ops-pick ${why ? 'no' : ''} ${on ? 'on' : ''}" title=${s.symbol}>
        <input type="checkbox" checked=${on} disabled=${!on && (!!why || (full && max !== 1))}
          onChange=${(e) => toggle(s.symbol, e.target.checked)} />
        <b>${shortShip(s.symbol)}</b>
        <span>${words(s.frame.replace('FRAME_', ''))} <span class="dim">at ${waypoint(s.location.waypoint)}</span></span>
        ${why ? html`<span class="dim">${why}</span>` : html`<${State} state=${s.state} />`}
      </label>`;
    })}</div>
    <button type="button" class="link" onClick=${() => setAll(!all)}>
      ${all ? 'Show only free ships that fit' : `Show all ${list.length} ships`}</button>
  </fieldset>`;
}
