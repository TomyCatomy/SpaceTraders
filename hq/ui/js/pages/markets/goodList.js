// The board on a phone: each good with its best buy, best sale and spread.
import { html } from '../../lib.js';
import { credits, signed } from '../../format.js';
import { useNow } from '../../clock.js';
import { isStale, place } from './data.js';

export function GoodList({ rows, system, link }) {
  const now = useNow(30000);
  const side = (row, label, price, at) => {
    const old = price != null && isStale(row.cells.get(at)?.at, now);
    return html`<span>${label} ${price == null ? html`<span class="dim">unknown</span>` : html`<b class=${old
      ? 'stale' : ''}>${credits(price)}</b> <span class="dim">${place(at, system)}${old ? ', old' : ''}</span>`}</span>`;
  };
  return html`<ul class="markets-list" data-tour="market-board">
    ${rows.map((r) => html`<li key=${r.symbol}><a href=${link(null, { good: r.symbol })}>
      <span class="markets-list-name">${r.name}</span>
      <span class="markets-list-spread">${r.spread?.value > 0 ? signed(r.spread.value)
        : html`<span class="dim">no spread</span>`}</span>
      ${side(r, 'Buy', r.buy, r.buyAt)}${side(r, 'Sell', r.sell, r.sellAt)}
    </a></li>`)}
  </ul>`;
}
