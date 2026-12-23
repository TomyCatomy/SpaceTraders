// Transit lines, under the waypoints: the part flown solid, the rest dashed.
import { html } from '../../lib.js';
import { useNow } from '../../clock.js';
import { shipAt, stretch } from './legs.js';
import { path } from './projection.js';
import { inTransit, progress } from './ships.js';

export function Tracks({ ships, legs, sel, lit }) {
  const now = useNow(250);
  return html`<g class="tracks ${sel.ship || lit.size ? 'focusing' : ''}" aria-hidden="true">
    ${ships.filter((s) => inTransit(s, now) && progress(s, now) !== null).map((s) => {
    const leg = legs.get(s.symbol);
    const { s: here } = shipAt(leg, progress(s, now));
    const state = `${lit.has(s.symbol) ? 'lit' : ''} ${sel.ship === s.symbol ? 'selected' : ''}`;
    return html`<g key=${s.symbol} class="leg tone-${s.tone} ${state}">
      <path class="track done" d=${path(stretch(leg, leg.lo, here))} />
      <path class="track todo" d=${path(stretch(leg, here, leg.hi))} /></g>`;
  })}
  </g>`;
}
