// The fleet table's columns.
import { waypoint, until, words } from '../../format.js';
import { html } from '../../lib.js';
import { State } from '../../parts/State.js';
import { href } from '../../router.js';
import { kindTitle, shipNumber, shipWords, shortShip } from '../operations/words.js';
import { free, transit } from './data.js';
import { Meter } from './Meter.js';

/** `grouped`: the group row already names the operation, so only the role is said. */
export function Doing({ ship, byId, kinds, grouped }) {
  const id = ship.operation_id;
  if (!id) {
    if (ship.state === 'held') return html`<span class="dim">${ship.held_reason === 'operator' ? 'Held by you'
      : words(ship.held_reason || 'held')}</span>`;
    if (ship.incoming) return html`<span>Just bought, going to ${words(ship.incoming.to).toLowerCase()}</span>`;
    return html`<span class="dim">${ship.eligible_at ? 'Waiting after a failed job' : 'Nothing yet'}</span>`;
  }
  const title = byId.get(id)?.title || kindTitle(kinds, ship.operation_kind);
  const role = ship.role && ship.role !== 'ship' ? words(ship.role) : null;
  if (grouped) {
    return html`<span>${ship.role && ship.role !== 'ship' ? words(ship.role) : ''}${ship.lent ? html`<span class="dim"> on loan</span>` : ''}</span>`;
  }
  return html`<span><a href=${href('operations', id)}>${title}</a>
    ${role && html`<span class="dim"> ${role.toLowerCase()}${ship.lent ? ', on loan' : ''}</span>`}</span>`;
}

export function Where({ ship, data, now }) {
  const way = transit(ship, data, now);
  if (!way) return html`<span title=${ship.location.waypoint}>${waypoint(ship.location.waypoint)}</span>`;
  return html`<span class="fleet-where" title=${`to ${ship.location.waypoint}`}>
    <span>→ ${waypoint(ship.location.waypoint)}<span class="dim">, ${until(way.arrival, now)}</span></span>
    ${way.done != null && html`<span class="fleet-track tone-incoming" aria-hidden="true">
      <i style=${`width:${way.done * 100}%`}></i></span>`}
  </span>`;
}

function selectColumn(rows, picked, setPicked) {
  const can = rows.filter(free).map((s) => s.symbol);
  const all = can.length > 0 && can.every((s) => picked.has(s));
  const toggle = (symbol, on) => {
    const next = new Set(picked);
    on ? next.add(symbol) : next.delete(symbol);
    setPicked(next);
  };
  return { key: 'pick', width: '2.2rem', label: html`<input type="checkbox" aria-label="Select every idle and held ship"
    checked=${all} disabled=${!can.length} onChange=${(e) => setPicked(new Set(e.target.checked ? can : []))} />`,
    render: (s) => free(s) && html`<input type="checkbox" aria-label=${`Select ship ${shortShip(s.symbol)}`}
      checked=${picked.has(s.symbol)} onChange=${(e) => toggle(s.symbol, e.target.checked)} />` };
}

export function columns({ rows, picked, setPicked, byId, kinds, shipData, now, narrow, query, grouped }) {
  const link = (s) => html`<a class="row-link" title=${s.symbol}
    href=${href('fleet', s.symbol, query)}>${shortShip(s.symbol)}</a>`;
  const all = [
    selectColumn(rows, picked, setPicked),
    { key: 'symbol', label: 'Ship', sort: (s) => shipNumber(s.symbol), render: link, width: '4rem' },
    { key: 'frame', label: 'Type', sort: true, hide: 'phone', wide: true, render: (s) => {
      const { frame, role } = shipWords(s);
      return html`<span>${frame}<span class="dim"> ${role.toLowerCase()}</span></span>`;
    } },
    { key: 'state', label: 'State', sort: true, render: (s) => html`<span class="fleet-state" title=${words(s.state)}>
      <${State} state=${s.state} /></span>` },
    { key: 'doing', label: grouped ? 'Role' : 'Doing', sort: (s) => byId.get(s.operation_id)?.title, render: (s) =>
      html`<${Doing} ship=${s} byId=${byId} kinds=${kinds} grouped=${grouped} />` },
    { key: 'where', label: 'Where', sort: (s) => s.location.waypoint,
      render: (s) => html`<${Where} ship=${s} data=${shipData.get(s.symbol)} now=${now} />` },
    { key: 'fuel', label: 'Fuel', hide: 'phone', wide: true, sort: (s) => (s.fuel.capacity
      ? s.fuel.current / s.fuel.capacity : null),
      render: (s) => html`<${Meter} label="Fuel" now=${s.fuel.current} max=${s.fuel.capacity} />` },
    { key: 'cargo', label: 'Cargo', hide: 'phone', wide: true, sort: (s) => (s.cargo.capacity
      ? s.cargo.units / s.cargo.capacity : null),
      render: (s) => html`<${Meter} label="Cargo" now=${s.cargo.units} max=${s.cargo.capacity} />` },
  ];
  return narrow ? all.filter((c) => !c.wide) : all;
}
