// The latest movements, filtered by ship, good and kind, grouped by hour.
import { credits, dateTime, good, signed, time, toMs, waypoint } from '../../format.js';
import { html, useState } from '../../lib.js';
import { Button } from '../../parts/Button.js';
import { Empty } from '../../parts/Empty.js';
import { ErrorNote } from '../../parts/ErrorNote.js';
import { SelectField } from '../../parts/Fields.js';
import { Table } from '../../parts/Table.js';
import { href } from '../../router.js';
import { useResource } from '../../store.js';
import { HOUR } from './hours.js';
import { isGood, ledgerKind, useOperations } from './text.js';

const columns = (byId) => [
  { key: 'at', label: 'Time', render: (r) => time(r.at, true), width: '6rem' },
  { key: 'kind', label: 'What', render: (r) => `${ledgerKind(r.kind)}${isGood(r.good) ? `: ${good(r.good)}` : ''}` },
  { key: 'units', label: 'Units', align: 'right', render: (r) => (r.units ? credits(r.units) : '—'), hide: 'phone' },
  { key: 'ship', label: 'Ship', hide: 'phone',
    render: (r) => (r.ship ? html`<a href=${href('fleet', r.ship)}>${r.ship}</a>` : '—') },
  { key: 'waypoint', label: 'At', hide: 'phone',
    render: (r) => (r.waypoint ? html`<a href=${href('markets', r.waypoint)}>${waypoint(r.waypoint)}</a>` : '—') },
  { key: 'op', label: 'For', hide: 'phone', render: (r) => (byId.has(r.operation_id)
    ? html`<a href=${href('operations', r.operation_id)}>${byId.get(r.operation_id).title}</a>` : '—') },
  { key: 'amount', label: 'Credits', align: 'right', render: (r) => signed(r.amount) },
];

function useKeys(range, key) {
  const { data } = useResource('/ledger', { hours: range, group: key }, { every: 60000 });
  return (data?.rows || []).map((r) => r.keys[key]).filter(Boolean).sort();
}

export function Recent({ range }) {
  const [filter, setFilter] = useState({ ship: null, good: null, kind: null });
  const [limit, setLimit] = useState(50);
  const { byId } = useOperations();
  const { data, error, loading, reload } = useResource('/ledger', { hours: range, limit: limit + 1, ...filter },
    { every: 10000 });
  const rows = data?.slice(0, limit).map((r, i) => ({ ...r, id: `${r.at} ${r.ship} ${r.amount} ${i}` }));
  const cut = data && data.length > limit;
  const pick = (label, key, options, name) => html`<${SelectField} label=${label} empty="All" value=${filter[key]}
    options=${options.map((v) => ({ value: v, label: name(v) }))}
    onInput=${(v) => { setFilter({ ...filter, [key]: v }); setLimit(50); }} />`;
  return html`<section class="section money-recent">
    <div class="money-bar"><h2>Ledger</h2>
      <div class="money-filters">
        ${pick('Kind', 'kind', useKeys(range, 'kind'), ledgerKind)}
        ${pick('Good', 'good', useKeys(range, 'good').filter(isGood), good)}
        ${pick('Ship', 'ship', useKeys(range, 'ship'), String)}
      </div>
    </div>
    <${ErrorNote} error=${error} onRetry=${reload} />
    ${loading && html`<p class="muted">Reading the ledger.</p>`}
    <${Table} label="Ledger" columns=${columns(byId)} rows=${rows} rowKey="id"
      groupBy=${(r) => Math.floor(toMs(r.at) / HOUR) * HOUR}
      groupLabel=${(at, members) => html`${dateTime(Number(at))}–${time(Number(at) + HOUR)}
        <span class="money-total">${signed(members.reduce((n, r) => n + r.amount, 0))} shown</span>`}
      empty=${html`<${Empty} text="No movements match. Choose a longer period above or clear the filters." />`} />
    ${cut && html`<p class="money-cut">Showing the newest ${limit}; older ones are left out.
      ${limit < 4999 && html`<${Button} small onClick=${() => setLimit(Math.min(4999, limit + 200))}>Show 200 more<//>`}</p>`}
  </section>`;
}
