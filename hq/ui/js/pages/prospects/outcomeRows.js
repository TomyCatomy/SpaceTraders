// The table of opportunities taken.
import { html } from '../../lib.js';
import { ago, good, signed, shipType } from '../../format.js';
import { useNow } from '../../clock.js';
import { Table } from '../../parts/Table.js';
import { State } from '../../parts/State.js';
import { KIND } from './kindSummary.js';
import { namer } from './words.js';

function inputs(row) {
  try { return JSON.parse(row.inputs) || {}; } catch { return {}; }
}

function what(i, place) {
  if (i.buy_market) return `${good(i.good)}, ${place(i.buy_market)} to ${place(i.sell_market)}`;
  if (i.good && i.market) return `${good(i.good)} into ${place(i.market)}`;
  if (i.gate) return `Gate at ${place(i.gate)}`;
  if (i.ship_type) return shipType(i.ship_type);
  return null;
}

export function OutcomeRows({ rows }) {
  const now = useNow(30000);
  const place = namer(rows.map(inputs).flatMap((i) => [i.buy_market, i.sell_market, i.market, i.gate])
    .filter(Boolean));
  const columns = [
    { key: 'what', label: 'What', render: (r) => {
      const name = what(inputs(r), place);
      return html`${name || KIND[r.kind] || r.kind} ${name && html`<span class="dim">${KIND[r.kind] || r.kind}</span>`}`;
    } },
    { key: 'ship', label: 'Ship', hide: 'phone', render: (r) => r.ship || '—' },
    { key: 'expected', label: 'Expected', align: 'right', sort: true, render: (r) => signed(r.expected) },
    { key: 'actual', label: 'Actual', align: 'right', sort: true, render: (r) => signed(r.actual) },
    { key: 'error_pct', label: 'Off by', align: 'right', sort: true, hide: 'phone', render: (r) => (r.status === 'open'
      || r.error_pct == null ? '—' : `${signed(r.error_pct)}%`) },
    { key: 'started_at', label: 'Started', align: 'right', hide: 'phone', render: (r) => (r.status === 'open'
      ? html`<${State} state="running" label="Running" />` : ago(r.started_at, now)) },
  ];
  return html`<${Table} columns=${columns} rows=${rows} rowKey="key" label="Past estimates" />`;
}
