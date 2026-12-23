// A route's round, leg by leg, and what the estimate assumes.
import { html } from '../../lib.js';
import { credits, duration } from '../../format.js';
import { Start } from './start.js';
import { namer } from './words.js';

const step = (name, detail, time, money) => html`<tr><th scope="row">${name}<small>${detail}</small></th>
  <td>${time}</td><td>${money}</td></tr>`;

const reach = (r, ship, market) => `${r.reach_seconds ? `Before the first round, ${ship} needs ${
  duration(r.reach_seconds)} and ${credits(r.reach_cost)} credits to reach ${market}.` : `${ship} is already at ${
  market}.`} Repeated, the route makes ${credits(r.credits_per_hour)} an hour.`;

export function TradeDetail({ item, assumptions, ship }) {
  const r = item.raw;
  const p = r.plan;
  const a = assumptions.ship;
  const name = namer(item.markets);
  const jumps = r.jumps ? `, ${r.jumps} ${r.jumps > 1 ? 'jumps' : 'jump'}` : '';
  return html`
    <${Start} item=${item} kind="trade" params=${r.kind === 'inter' ? { cross_system: true } : {}}
      note="A trade operation takes the best route it finds at the time, which may not be this one." />
    <section class="section"><h3>One round</h3>
      <table class="prospects-legs"><thead><tr><th scope="col">Step</th><th scope="col">Time</th>
        <th scope="col">Credits</th></tr></thead>
      <tbody>
        ${step(`Buy at ${name(p.buy_market)}`, `${p.units} units at ${credits(p.buy_price)}`, '', `−${credits(p.cost)}`)}
        ${step(`Fly to ${name(p.sell_market)}`, `fuel${jumps}`, duration(r.leg_seconds),
          `−${credits(r.leg_profit != null ? p.revenue - p.cost - r.leg_profit : p.fuel_cost)}`)}
        ${step(`Sell at ${name(p.sell_market)}`, `${p.units} units at ${credits(p.sell_price)}`, '',
          `+${credits(p.revenue)}`)}
        ${step('Fly back', `fuel${jumps}`, duration(r.return_seconds), `−${credits(r.return_cost)}`)}
      </tbody>
      <tfoot><tr><th scope="row">Net a round</th><td>${duration(r.cycle_seconds)}</td>
        <td>${credits(r.credits_per_trip)}</td></tr></tfoot></table>
      ${ship && r.reach_seconds != null && html`<p>${reach(r, ship, name(p.buy_market))}</p>`}
    </section>
    <section class="section"><h3>What this assumes</h3>
      <ul class="prospects-assumes">
        <li>A ship with room for ${a.cargo}, engine speed ${a.speed} and a ${a.fuel_capacity} fuel tank${
          assumptions.ship_from ? `, like ${assumptions.ship_from}` : ''}.</li>
        <li>Each transaction moves the price 5% against us; the hold is filled in three or fewer.</li>
        ${r.jumps > 0 && html`<li>Each jump buys antimatter and waits ${duration(assumptions.jump_cooldown)}.</li>`}
        <li>The rate is for flying the round again and again, and prices holding up. The trip to the first
          purchase is not in it.</li>
      </ul>
    </section>`;
}
