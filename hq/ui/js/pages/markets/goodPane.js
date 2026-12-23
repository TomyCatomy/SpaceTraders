// One good: where to buy and sell it, best first, and how its price moved.
import { html } from '../../lib.js';
import { useResource } from '../../store.js';
import { good as goodName } from '../../format.js';
import { Pane } from '../../parts/Pane.js';
import { ErrorNote } from '../../parts/ErrorNote.js';
import { Places } from './places.js';
import { History } from './history.js';

export function GoodPane({ good, system, closeHref, link }) {
  const res = useResource(`/goods/${encodeURIComponent(good)}/prices`, null, { every: 30000 });
  const buy = (res.data?.buy || []).filter((p) => p.listing !== 'IMPORT' && p.purchase_price != null);
  const sell = (res.data?.sell || []).filter((p) => p.listing !== 'EXPORT' && p.sell_price != null);
  return html`<${Pane} title=${goodName(good)} sub="All known systems" closeHref=${closeHref}>
    <${ErrorNote} error=${res.error} onRetry=${res.reload} />
    ${res.loading && html`<p class="muted">Reading prices…</p>`}
    ${res.data && html`
      <${Places} title="Buy at" empty="Nowhere we have read sells it." places=${buy} price="purchase_price"
        system=${system} link=${link} />
      <${Places} title="Sell at" empty="Nowhere we have read buys it." places=${sell} price="sell_price"
        system=${system} link=${link} />
      <${History} good=${good} system=${system} buy=${buy} sell=${sell} />`}
  <//>`;
}
