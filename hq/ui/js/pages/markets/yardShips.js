// The ships a shipyard sells, with prices where read.
import { html } from '../../lib.js';
import { ago, credits, shipType, words } from '../../format.js';
import { useNow } from '../../clock.js';
import { href } from '../../router.js';

export function YardShips({ view }) {
  const now = useNow(30000);
  const priced = new Map((view.shipyard.ships || []).map((s) => [s.type, s]));
  return html`<section class="section"><h3>Shipyard</h3>
    <p class="dim">${view.prices_at ? `Prices read ${ago(view.prices_at, now)}`
      : 'Prices are read when one of our ships docks here'}</p>
    <ul class="markets-ships">${view.shipyard.shipTypes.map(({ type }) => {
      const s = priced.get(type);
      return html`<li key=${type}><span>${shipType(type)}
          ${s && html`<small>speed ${s.engine.speed}, fuel ${s.frame.fuelCapacity}${s.supply
            ? `, ${words(s.supply).toLowerCase()} supply` : ''}</small>`}</span>
        <b>${s ? credits(s.purchasePrice) : 'listed'}</b>
        <a class="markets-buy" href=${href('fleet', null, { buy: type })} aria-label=${`Buy ${shipType(type)}`}>Buy</a>
      </li>`;
    })}</ul>
  </section>`;
}
