// A market's goods: side, prices, trade volume, supply and activity.
import { html } from '../../lib.js';
import { credits, good as goodName, words } from '../../format.js';
import { Glyph, SIDE } from './glyph.js';

function rowsOf({ market }) {
  const priced = new Map((market.tradeGoods || []).map((t) => [t.symbol, t]));
  return ['export', 'import', 'exchange'].flatMap((kind) => {
    const list = market[kind === 'exchange' ? kind : `${kind}s`] || [];
    return list.map((g) => ({ symbol: g.symbol, kind, ...priced.get(g.symbol) }));
  });
}

export function MarketGoods({ view, link }) {
  const rows = rowsOf(view);
  return html`<section class="section"><h3>Goods</h3>
    <table class="markets-goods"><thead><tr><th scope="col">Good</th><th scope="col">You pay</th>
      <th scope="col">You get</th><th scope="col">A trade</th></tr></thead>
    ${['export', 'import', 'exchange'].filter((k) => rows.some((r) => r.kind === k)).map((kind) => html`<tbody
      key=${kind}>
      <tr class="side"><th colspan="4" scope="rowgroup"><${Glyph} kind=${kind} /> ${SIDE[kind]}</th></tr>
      ${rows.filter((r) => r.kind === kind).map((r) => html`<tr key=${r.symbol}>
        <th scope="row"><a href=${link(null, { good: r.symbol })}>${goodName(r.symbol)}</a>
          ${r.supply && html`<small>${words(r.supply)} supply${r.activity
            ? `, ${words(r.activity).toLowerCase()} activity` : ''}</small>`}</th>
        <td>${kind === 'import' ? '' : credits(r.purchasePrice)}</td>
        <td>${kind === 'export' ? '' : credits(r.sellPrice)}</td>
        <td>${r.tradeVolume ?? '—'}</td>
      </tr>`)}
    </tbody>`)}
    </table>
  </section>`;
}
