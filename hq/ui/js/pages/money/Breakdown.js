// Where the money came from and went: by operation, kind, good or ship, as bars from a common zero.
import { credits, good, signed } from '../../format.js';
import { html, useState } from '../../lib.js';
import { ErrorNote } from '../../parts/ErrorNote.js';
import { href } from '../../router.js';
import { useResource } from '../../store.js';
import { RANGES } from './History.js';
import { Switch } from './Switch.js';
import { isGood, ledgerKind, useOperations } from './text.js';

const BY = [{ value: 'operation_id', label: 'Operation' }, { value: 'kind', label: 'Kind' },
  { value: 'good', label: 'Good' }, { value: 'ship', label: 'Ship' }];

function naming(by, byId) {
  if (by === 'operation_id') {
    return (id) => (byId.has(id) ? html`<a href=${href('operations', id)}>${byId.get(id).title}</a>`
      : id ? 'An operation no longer listed' : 'Not made for an operation');
  }
  if (by === 'ship') return (s) => (s ? html`<a href=${href('fleet', s)}>${s}</a>` : 'No ship');
  if (by === 'good') return (g) => (g ? good(g) : 'Not a good (contracts, ships)');
  return ledgerKind;
}

/** Rows of the good grouping whose "good" is no good (a contract's id) become one row with the others of none. */
function goodsOnly(rows) {
  const goods = rows.filter((r) => isGood(r.keys.good));
  const rest = rows.filter((r) => !isGood(r.keys.good));
  if (!rest.length) return rows;
  const sum = (key) => rest.reduce((n, r) => n + r[key], 0);
  const other = { keys: { good: null }, income: sum('income'), spending: sum('spending'), net: sum('net') };
  return [...goods, other].sort((a, b) => b.net - a.net);
}

function Row({ name, row, max }) {
  const width = (v) => `width:${(100 * v) / max}%`;
  return html`<tr>
    <th scope="row">${name}</th>
    <td class="right hide-phone">${row.income ? credits(row.income) : '—'}</td>
    <td class="right hide-phone">${row.spending ? credits(row.spending) : '—'}</td>
    <td class="right money-net">${signed(row.net)}</td>
    <td class="money-bars" aria-hidden="true"><span class="out"><i style=${width(row.spending)}></i></span><span
      class="in"><i style=${width(row.income)}></i></span></td>
  </tr>`;
}

export function Breakdown({ range }) {
  const [by, setBy] = useState('operation_id');
  const [all, setAll] = useState(false);
  const { byId } = useOperations();
  const { data, error, loading, reload } = useResource('/ledger', { hours: range, group: by }, { every: 15000 });
  const rows = by === 'good' ? goodsOnly(data?.rows || []) : data?.rows || [];
  const max = Math.max(1, ...rows.map((r) => Math.max(r.income, r.spending)));
  const name = naming(by, byId);
  return html`<section class="section money-breakdown">
    <div class="money-bar">
      <h2>Where it came from and went <span class="money-total">last ${RANGES.find((r) => r.value === range).label}</span></h2>
      <${Switch} label="Group by" value=${by} options=${BY} onChange=${(v) => { setBy(v); setAll(false); }} />
    </div>
    <${ErrorNote} error=${error} onRetry=${reload} />
    ${loading && html`<p class="muted">Reading the ledger.</p>`}
    ${data && !rows.length && html`<p class="chart-empty">Nothing moved in this period.</p>`}
    ${rows.length > 0 && html`<div class="money-scroll"><table class="table money-table">
      <thead><tr><th scope="col">${BY.find((o) => o.value === by).label}</th><th class="right hide-phone">In</th>
        <th class="right hide-phone">Out</th><th class="right">Net</th>
        <th scope="col" class="money-bars"><span class="out">Spent</span><span class="in">Earned</span></th></tr></thead>
      <tbody>${(all ? rows : rows.slice(0, 10)).map((r) => html`<${Row} key=${r.keys[by]} name=${name(r.keys[by])}
        row=${r} max=${max} />`)}</tbody>
      <tfoot><tr><th scope="row">All</th><td class="right hide-phone">${credits(data.total.income)}</td>
        <td class="right hide-phone">${credits(data.total.spending)}</td>
        <td class="right money-net">${signed(data.total.net)}</td><td></td></tr></tfoot>
    </table></div>`}
    ${rows.length > 10 && html`<button type="button" class="link" onClick=${() => setAll(!all)}>
      ${all ? 'Show the first 10' : `Show all ${rows.length}`}</button>`}
  </section>`;
}
