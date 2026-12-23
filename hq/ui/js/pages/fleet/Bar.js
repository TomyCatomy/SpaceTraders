// The fleet in one proportional bar: how many ships work, arrive, sit idle or are held; click to filter.
import { html } from '../../lib.js';
import { Mark } from '../../parts/State.js';

export const STATES = ['working', 'incoming', 'idle', 'held'];
const WORDS = { working: 'working', incoming: 'incoming', idle: 'idle', held: 'held' };

export function FleetBar({ ships, state, onPick }) {
  const counts = Object.fromEntries(STATES.map((s) => [s, ships.filter((x) => x.state === s).length]));
  const pick = (s) => () => onPick(state === s ? null : s);
  return html`<div class="fleet-bar">
    <div class="fleet-bar-track" aria-hidden="true">
      ${STATES.filter((s) => counts[s]).map((s) => html`<i key=${s} class="tone-${s} ${state && state !== s ? 'off' : ''}"
        style=${`flex-grow:${counts[s]}`} onClick=${pick(s)}></i>`)}
    </div>
    <div class="fleet-bar-keys" role="group" aria-label="Show ships that are">
      ${STATES.map((s) => html`<button type="button" key=${s} class=${state === s ? 'on' : ''}
        aria-pressed=${state === s ? 'true' : 'false'} disabled=${!counts[s] && state !== s} onClick=${pick(s)}>
        <b>${counts[s]}</b><${Mark} state=${s} /><span>${WORDS[s]}</span></button>`)}
    </div>
  </div>`;
}
