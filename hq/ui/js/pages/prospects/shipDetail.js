// What each yard asks for a ship type, cheapest first.
import { html } from '../../lib.js';
import { ago, credits } from '../../format.js';
import { href } from '../../router.js';
import { useNow } from '../../clock.js';
import { Button } from '../../parts/Button.js';
import { namer } from './words.js';

export function ShipDetail({ type }) {
  const now = useNow(30000);
  const name = namer(type.yards.map((y) => y.shipyard));
  return html`<p><${Button} kind="primary" href=${href('fleet', null, { buy: type.ship_type })}>Buy this<//></p>
    <section class="section"><h3>Yards</h3>
      <table class="prospects-legs"><thead><tr><th scope="col">Yard</th><th scope="col">Against the median</th>
        <th scope="col">Price</th></tr></thead>
      <tbody>${type.yards.map((y) => html`<tr key=${y.shipyard}>
        <th scope="row"><a href=${href('markets', y.shipyard)}>${name(y.shipyard)}</a>
          <small>read ${ago(y.prices_at, now)}</small></th>
        <td>${y.ratio_to_median.toFixed(2)}×${y.outlier ? `, unusually ${y.outlier}` : ''}</td>
        <td>${credits(y.price)}</td></tr>`)}</tbody></table>
    </section>`;
}
