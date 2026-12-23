// Ship types: the cheapest price of each and how far the yards are apart.
import { html } from '../../lib.js';
import { credits, shipType } from '../../format.js';
import { href } from '../../router.js';
import { Empty } from '../../parts/Empty.js';
import { ErrorNote } from '../../parts/ErrorNote.js';
import { Button } from '../../parts/Button.js';
import { namer } from './words.js';

function Row({ t, name, link, selected }) {
  const key = `ship:${t.ship_type}`;
  return html`<li class="prospects-item ship ${selected ? 'selected' : ''}">
    <a class="prospects-open" href=${link(key)} aria-current=${selected ? 'true' : null}>
      <span class="prospects-rate"><b>${credits(t.cheapest.price)}</b><small>cheapest</small></span>
      <span class="prospects-what">
        <span class="prospects-title">${shipType(t.ship_type)} at ${name(t.cheapest.shipyard)}</span>
        <span class="prospects-facts"><span>${t.yards.length === 1 ? 'one yard known'
          : `${t.yards.length} yards, the dearest ${t.spread.toFixed(2)}× the cheapest`}</span>
          ${t.outliers > 0 && html`<span><b>a price far from the rest</b></span>`}</span>
      </span>
    </a>
    <${Button} small href=${href('fleet', null, { buy: t.ship_type })} aria-label=${`Buy ${shipType(t.ship_type)}`}>
      Buy<//>
  </li>`;
}

export function ShipPrices({ data, link, selected }) {
  if (data.loading && !data.types) return html`<p class="muted">Reading ship prices…</p>`;
  const types = [...(data.types || [])].sort((a, b) => b.spread - a.spread || a.cheapest.price - b.cheapest.price);
  const name = namer(types.map((t) => t.cheapest.shipyard));
  return html`
    ${data.errors.map((e) => html`<${ErrorNote} key=${e.message} error=${e} onRetry=${data.reload} />`)}
    ${data.types && !types.length && html`<${Empty} title="No ship prices yet"
      text="A shipyard gives its prices once one of our ships docks there." />`}
    ${types.length > 0 && html`<p class="dim">Widest gap between yards first.</p>
      <ul class="prospects-list">${types.map((t) => html`<${Row} key=${t.ship_type} t=${t} name=${name} link=${link}
        selected=${selected === `ship:${t.ship_type}`} />`)}</ul>`}`;
}
