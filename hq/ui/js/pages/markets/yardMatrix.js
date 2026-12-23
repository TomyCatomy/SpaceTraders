// Fills the board with ship prices.
import { html } from '../../lib.js';
import { ago, credits, waypoint as short } from '../../format.js';
import { href } from '../../router.js';
import { isStale, place } from './data.js';
import { Matrix } from './matrix.js';

export function YardMatrix({ yards, rows, system, link, waypoint, now }) {
  const columns = yards.map((y) => ({
    key: y.symbol,
    class: y.symbol === waypoint ? 'on' : '',
    head: html`<a href=${link(y.symbol)}>${short(y.symbol)}</a>
      <small>${y.prices_at ? ago(y.prices_at, now).replace(' ago', '') : 'no prices'}</small>`,
  }));
  const lines = rows.map((r) => ({
    key: r.type,
    head: html`<span>${r.name}</span>`,
    cells: yards.map((y) => {
      const c = r.cells.get(y.symbol);
      if (!c) return { body: null };
      if (c.price == null) return { body: html`<span class="dim">listed</span>` };
      return {
        class: isStale(c.at, now) ? 'stale' : '', title: `${r.name} at ${short(y.symbol)}: read ${ago(c.at, now)}`,
        body: html`<span class=${c.price === r.cheapest.price ? 'best' : ''}>${credits(c.price)}</span>`,
      };
    }),
    last: html`${r.cheapest ? html`<b>${credits(r.cheapest.price)}</b><span class="markets-route">at ${
      place(r.cheapest.yard, system)}</span>` : html`<span class="dim">price unknown</span>`}
      <a class="markets-buy" href=${href('fleet', null, { buy: r.type })} aria-label=${`Buy ${r.name}`}>Buy</a>`,
  }));
  return html`<${Matrix} label=${`Ship prices in ${system}`} corner="Ship" columns=${columns} rows=${lines}
    last="Cheapest" variant="yards" />`;
}
