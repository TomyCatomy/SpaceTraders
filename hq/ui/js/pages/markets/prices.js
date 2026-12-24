// The price board: goods down, markets across, the best spread of each good at the right.
import { html, useMemo, useState } from '../../lib.js';
import { useResource } from '../../store.js';
import { useNow } from '../../clock.js';
import { Empty } from '../../parts/Empty.js';
import { ErrorNote } from '../../parts/ErrorNote.js';
import { board, sortRows } from './model.js';
import { Key } from './glyph.js';
import { PriceMatrix } from './priceMatrix.js';
import { GoodList } from './goodList.js';

export function Prices({ system, link, good, waypoint }) {
  const res = useResource(`/systems/${system}/markets`, null, { every: 30000 });
  const [text, setText] = useState('');
  const [onlySpread, setOnly] = useState(false);
  const [order, setOrder] = useState('spread');
  const now = useNow(30000);
  const model = useMemo(() => board(res.data || []), [res.data]);
  if (res.loading) return html`<p class="muted">Reading prices…</p>`;
  if (!res.data) return html`<${ErrorNote} error=${res.error} onRetry=${res.reload} />`;
  if (!model.markets.length) {
    return html`<${Empty} title="No market read in ${system}"
      text="Prices appear once a ship of ours has been at a market. Scout the system to fill this board." />`;
  }
  const wanted = text.trim().toLowerCase();
  const rows = sortRows(model.rows, order).filter((r) => r.name.toLowerCase().includes(wanted)
    && (!onlySpread || r.spread?.value > 0));
  const shared = { rows, markets: model.markets, system, link, good, now };
  return html`
    <div class="markets-tools">
      <input type="search" aria-label="Filter by good" placeholder="Filter goods" value=${text}
        onInput=${(e) => setText(e.target.value)} />
      <label><input type="checkbox" checked=${onlySpread} onChange=${(e) => setOnly(e.target.checked)} />
        Only goods with a spread</label>
      <label class="markets-order">Order <select value=${order} onChange=${(e) => setOrder(e.target.value)}>
        <option value="spread">by spread</option><option value="name">by name</option></select></label>
      <span class="dim">${rows.length} of ${model.rows.length} goods, ${model.markets.length} markets</span>
    </div>
    <${ErrorNote} error=${res.error} onRetry=${res.reload} />
    ${!rows.length ? html`<${Empty} title="No good matches" text="Clear the filter to see the whole board." />`
      : html`<div class="markets-wide" data-tour="market-board"><${Key} /><${PriceMatrix} ...${shared} waypoint=${waypoint} /></div>
          <${GoodList} ...${shared} />`}`;
}
