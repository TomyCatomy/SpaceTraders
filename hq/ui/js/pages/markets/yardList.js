// The shipyard board on a phone: each ship type with the yards that sell it.
import { html } from '../../lib.js';
import { credits } from '../../format.js';
import { href } from '../../router.js';
import { place } from './data.js';

export function YardList({ rows, system, link }) {
  return html`<ul class="markets-list yards">
    ${rows.map((r) => html`<li key=${r.type}>
      <span class="markets-list-name">${r.name}</span>
      <a class="markets-buy" href=${href('fleet', null, { buy: r.type })} aria-label=${`Buy ${r.name}`}>Buy</a>
      <span class="markets-offers">${[...r.cells].map(([yard, c]) => html`<a key=${yard} href=${link(yard)}>
        ${place(yard, system)} <b class=${r.cheapest && c.price === r.cheapest.price ? 'best' : ''}>${
          c.price == null ? 'listed' : credits(c.price)}</b></a>`)}</span>
    </li>`)}
  </ul>`;
}
