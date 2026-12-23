// What a ship earned over the last day, and its latest ledger rows.
import { credits, good, rate, shipType, signed, time, waypoint, words } from '../../format.js';
import { html } from '../../lib.js';
import { ErrorNote } from '../../parts/ErrorNote.js';
import { Figure } from '../../parts/Figure.js';
import { useResource } from '../../store.js';

const VERBS = { SELL: 'Sold', PURCHASE: 'Bought' };
const what = (r) => {
  if (VERBS[r.kind]) return `${VERBS[r.kind]} ${r.units} ${good(r.good).toLowerCase()}`;
  if (r.kind === 'SHIP_PURCHASE') return `Bought a ${shipType(r.good).toLowerCase()}`;
  return r.kind === 'CONTRACT' ? 'Contract payment' : words(r.kind);
};

export function ShipMoney({ symbol }) {
  const rates = useResource('/earnings/rates', { hours: 24 }, { every: 30000 });
  const ledger = useResource('/ledger', { ship: symbol, limit: 8 }, { every: 15000 });
  const row = rates.data?.find((r) => r.ship === symbol);
  const rows = ledger.data || [];
  return html`<section class="section"><h3>Money, last 24 hours</h3>
    <${ErrorNote} error=${rates.error || ledger.error} onRetry=${ledger.reload} />
    ${row ? html`<div class="figures">
      <${Figure} label="Net" value=${signed(row.net)} />
      <${Figure} label="Per hour" value=${rate(row.net_per_hour, true)} />
    </div>
    <p class="dim">${credits(row.earned)} earned, ${credits(row.spent)} spent</p>`
      : rates.data && html`<p class="dim">No trades or purchases in the last day.</p>`}
    ${rows.length > 0 && html`<table class="table fleet-ledger" aria-label="Latest ledger rows">
      <tbody>${rows.map((r, i) => html`<tr key=${i}>
        <td class="dim">${time(r.at)}</td>
        <td>${what(r)} ${r.waypoint && html`<span class="dim"> at ${waypoint(r.waypoint)}</span>`}</td>
        <td class="right">${signed(r.amount)}</td>
      </tr>`)}</tbody>
    </table>`}
  </section>`;
}
