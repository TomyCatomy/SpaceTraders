// A site's yield, what each good is worth hauled or sold on the spot, and the drone that would work it.
import { html } from '../../lib.js';
import { credits, duration, good, shipType } from '../../format.js';
import { href } from '../../router.js';
import { saleMode } from './items.js';
import { Start } from './start.js';
import { namer } from './words.js';

const num = (v) => (v == null ? '—' : credits(Math.round(v)));

const offer = (d, payback, name) => `${shipType(d.ship_type)} at ${name(d.shipyard)}, ${d.price == null
  ? 'price not read yet' : `${credits(d.price)} credits`}${payback > 0
  ? `; pays for itself in about ${duration(payback * 3600)}` : ''}.`;

export function ExtractionDetail({ item }) {
  const s = item.raw;
  const sale = saleMode(s);
  const goods = [...new Set([...Object.keys(s.values), ...Object.keys(s.here_values)])];
  const rate = { measured: 'measured from our drones working here', fleet: 'worked out from a drone of ours',
    default: 'a typical drone, none of ours has worked here' }[s.rate_source];
  const d = s.drone;
  const name = namer([s.waypoint, ...s.markets_here.map((m) => m.market), ...(d ? [d.shipyard] : [])]);
  return html`
    <${Start} item=${item} kind="extraction"
      params=${{ sites: [{ waypoint: s.waypoint, mode: s.mode, sale }] }}
      note="You choose the drones when you start it." />
    <section class="section"><h3>Per drone</h3>
      <dl class="facts">
        <dt>Yield</dt><dd>${num(s.units_per_hour)} units an hour, ${rate}</dd>
        ${s.measured_credits_per_hour != null && html`<dt>Earned here</dt>
          <dd>${num(s.measured_credits_per_hour)} an hour, from the ledger</dd>`}
        <dt>Hauled away</dt><dd>${num(s.credits_per_hour)} an hour, estimated</dd>
        <dt>Sold on the spot</dt><dd>${s.here_credits_per_hour == null ? 'no market within reach'
          : `${num(s.here_credits_per_hour)} an hour, estimated`}</dd>
      </dl>
    </section>
    <section class="section"><h3>Worth a unit</h3>
      <table class="prospects-legs"><thead><tr><th scope="col">Good</th><th scope="col">Hauled</th>
        <th scope="col">On the spot</th></tr></thead>
      <tbody>${goods.map((g) => html`<tr key=${g}><th scope="row">${good(g)}</th><td>${num(s.values[g])}</td>
        <td>${num(s.here_values[g])}</td></tr>`)}</tbody></table>
      ${s.markets_here.length > 0 && html`<p class="dim">Markets at the site: ${s.markets_here.map((m) => name(m.market))
        .join(', ')}.</p>`}
    </section>
    <section class="section"><h3>The drone</h3>
      ${d ? html`<p>${offer(d, s.payback_hours, name)}</p>
        <p><a href=${href('fleet', null, { buy: d.ship_type })}>Buy one</a></p>`
        : html`<p class="muted">No yard known to sell a drone for it.</p>`}
      <p class="dim">The estimate drops goods worth under 35% of the best one, and charges hauling at a transport's
        time and fuel.</p>
    </section>`;
}
