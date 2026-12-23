// What is selected, in words: a ship or a waypoint, in the chart's corner.
import { html } from '../../lib.js';
import { useNow } from '../../clock.js';
import { duration, good, waypoint, words } from '../../format.js';
import { Mark } from '../../parts/State.js';
import { href } from '../../router.js';
import { inTransit, progress } from './ships.js';
import { doing, typeName } from './words.js';

function ShipReadout({ ship }) {
  const now = useNow(1000);
  const moving = inTransit(ship, now);
  const share = progress(ship, now);
  return html`<p class="readout-title"><${Mark} state=${ship.tone} /> ${ship.symbol}</p>
    <p>${doing(ship, moving)}</p>
    ${moving && html`<div class="readout-leg"><span>${ship.route ? waypoint(ship.route.from.symbol) : 'En route'}</span>
      <span class="leg-bar"><span style=${`width:${(share ?? 0) * 100}%`}></span></span>
      <span>${waypoint(ship.waypoint)}</span></div>
      <p class="readout-count">${duration((ship.arrival - now) / 1000)} <span>to arrival</span></p>`}
    <dl class="facts">
      <dt>Fuel</dt><dd>${ship.fuel.capacity ? `${ship.fuel.current} of ${ship.fuel.capacity}` : 'No tank'}</dd>
      <dt>Cargo</dt><dd>${ship.cargo.capacity ? `${ship.cargo.units} of ${ship.cargo.capacity}` : 'No hold'}</dd>
      ${ship.cooldownUntil > now && html`<dt>Cooldown</dt><dd>${duration((ship.cooldownUntil - now) / 1000)}</dd>`}
    </dl>
    <p><a href=${href('fleet', ship.symbol)}>Open in fleet</a></p>`;
}

function WaypointReadout({ wp, market, ships, building, onSelect }) {
  const now = useNow(1000);
  const here = ships.filter((s) => s.waypoint === wp.symbol);
  const traits = wp.traits.map((t) => words(t).toLowerCase()).join(', ');
  const trade = [['Exports', market?.exports], ['Imports', market?.imports], ['Exchanges', market?.exchange]]
    .filter(([, goods]) => goods?.length);
  return html`<p class="readout-title">${waypoint(wp.symbol)} <span class="readout-type">${typeName(wp.type)}${
    wp.type === 'JUMP_GATE' && building ? ', being built' : ''}</span></p>
    ${traits && html`<p class="muted">${traits.charAt(0).toUpperCase() + traits.slice(1)}</p>`}
    ${trade.length > 0 && html`<dl class="facts">${trade.map(([label, goods]) => html`
      <dt>${label}</dt><dd>${goods.map((g) => good(g.symbol).toLowerCase()).join(', ')}</dd>`)}</dl>`}
    ${here.length > 0 && html`<div class="readout-ships">${here.map((s) => html`<button key=${s.symbol} type="button"
      onClick=${() => onSelect({ ship: s.symbol })}><${Mark} state=${s.tone} /> ${s.short}
      <span>${inTransit(s, now) ? 'inbound' : ''}</span></button>`)}</div>`}
    ${wp.traits.includes('MARKETPLACE') && html`<p><a href=${href('markets', wp.symbol)}>Open in markets</a></p>`}`;
}

export function Readout({ sel, data, waypoints, markets, building, ships, onSelect }) {
  const ship = sel.ship && data.ships.find((s) => s.symbol === sel.ship);
  const wp = !ship && sel.at && waypoints.find((w) => w.symbol === sel.at);
  if (!ship && !wp) return null;
  const market = wp && markets.data?.find((m) => m.symbol === wp.symbol)?.market;
  return html`<aside class="readout" aria-live="polite" aria-label="Selection">
    <button type="button" class="readout-close" aria-label="Clear selection" onClick=${() => onSelect(null)}>×</button>
    ${ship ? html`<${ShipReadout} ship=${ship} />` : html`<${WaypointReadout} wp=${wp} market=${market} ships=${ships}
      building=${building} onSelect=${onSelect} />`}
  </aside>`;
}
