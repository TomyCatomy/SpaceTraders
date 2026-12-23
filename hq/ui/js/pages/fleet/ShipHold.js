// A ship's flight and its tank, hold and fittings.
import { good, time, until, waypoint, words } from '../../format.js';
import { html } from '../../lib.js';
import { transit } from './data.js';
import { Meter } from './Meter.js';

export function Flight({ ship, data, now }) {
  const way = transit(ship, data, now);
  if (!way) {
    return html`<section class="section"><h3>Place</h3>
      <p>${ship.nav.status === 'IN_TRANSIT' ? 'At' : words(ship.nav.status) + ' at'}${' '}
        <a href=${`#/markets/${ship.location.waypoint}`}>${ship.location.waypoint}</a></p></section>`;
  }
  return html`<section class="section"><h3>In flight</h3>
    ${way.from ? html`<div class="fleet-flight">
      <span class="fleet-end">${waypoint(way.from)}</span>
      <span class="fleet-track big tone-incoming" aria-hidden="true"><i style=${`width:${way.done * 100}%`}></i></span>
      <span class="fleet-end">${waypoint(ship.location.waypoint)}</span>
    </div>` : html`<p class="fleet-end">To ${waypoint(ship.location.waypoint)}</p>`}
    <p>Arrives ${until(way.arrival, now)} <span class="dim">at ${time(way.arrival, true)}${way.mode
      ? `, ${words(way.mode).toLowerCase()} mode` : ''}${way.departed ? `, left ${time(way.departed)}` : ''}</span></p>
  </section>`;
}

const fittings = (ship, data) => [
  ...(data?.mounts?.map((m) => m.symbol) || ship.mounts || []).map((s) => s.replace(/^MOUNT_/, '')),
  ...(data?.modules || []).map((m) => m.symbol.replace(/^MODULE_/, '')),
];

const fitting = (s) => words(s).replace(/\b(i{1,3}|iv|v)$/, (n) => n.toUpperCase());

export function Hold({ ship, data }) {
  const inventory = data?.cargo?.inventory || [];
  const parts = fittings(ship, data);
  return html`<section class="section"><h3>Tank and hold</h3>
    <dl class="facts">
      <dt>Fuel</dt><dd><${Meter} label="Fuel" now=${ship.fuel.current} max=${ship.fuel.capacity} /></dd>
      <dt>Cargo</dt><dd><${Meter} label="Cargo" now=${ship.cargo.units} max=${ship.cargo.capacity} /></dd>
      ${data?.engine && html`<dt>Speed</dt><dd>${data.engine.speed}</dd>`}
    </dl>
    ${inventory.length > 0 && html`<ul class="list fleet-cargo">
      ${inventory.map((c) => html`<li key=${c.symbol}><span>${good(c.symbol)}</span><b>${c.units}</b></li>`)}
    </ul>`}
    ${!inventory.length && ship.cargo.units > 0 && html`<p class="dim">The contents have not been read yet.</p>`}
    ${parts.length > 0 && html`<p class="fleet-fittings"><span class="dim">Fitted: </span>${parts.map(fitting).join(', ')}</p>`}
  </section>`;
}
