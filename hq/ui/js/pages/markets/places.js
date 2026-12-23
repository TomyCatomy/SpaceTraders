// A ranked list of places to buy or sell, with volume, supply and activity in words and the price's age.
import { html, useState } from '../../lib.js';
import { ago, credits, words } from '../../format.js';
import { useNow } from '../../clock.js';
import { isStale, place } from './data.js';
import { Glyph } from './glyph.js';

export const trend = (p) => [p.supply && `${words(p.supply).toLowerCase()} supply`,
  p.activity && `${words(p.activity).toLowerCase()} activity`].filter(Boolean).join(', ');

export function Places({ title, places, price, system, link, empty }) {
  const [all, setAll] = useState(false);
  const now = useNow(30000);
  const shown = all ? places : places.slice(0, 4);
  return html`<section class="section"><h3>${title}</h3>
    ${!places.length ? html`<p class="muted">${empty}</p>` : html`<ol class="markets-places">
      ${shown.map((p) => html`<li key=${p.market} class=${isStale(p.prices_at, now) ? 'stale' : ''}>
        <a href=${link(p.market)}><${Glyph} kind=${p.listing.toLowerCase()} /> ${place(p.market, system)}</a>
        <b>${credits(p[price])}</b>
        <span class="dim">${trend(p)}${p.trade_volume ? `, ${p.trade_volume} a trade` : ''}</span>
        <span class="dim">${isStale(p.prices_at, now) ? 'old, ' : ''}${ago(p.prices_at, now)}</span>
      </li>`)}
    </ol>`}
    ${places.length > 4 && html`<button type="button" class="link" onClick=${() => setAll(!all)}>
      ${all ? 'Show fewer' : `Show all ${places.length}`}</button>`}
  </section>`;
}
