// The main chart with its range and view switches and the figures behind it.
import { compact, dateTime, signed, toMs } from '../../format.js';
import { html, useState } from '../../lib.js';
import { useNow } from '../../clock.js';
import { ErrorNote } from '../../parts/ErrorNote.js';
import { LineChart } from '../../parts/LineChart.js';
import { useResource } from '../../store.js';
import { Columns } from './Columns.js';
import { hourly, running } from './hours.js';
import { Switch } from './Switch.js';

export const RANGES = [{ value: 24, label: '24 hours' }, { value: 48, label: '48 hours' }, { value: 168, label: '7 days' }];

function Figures({ buckets }) {
  return html`<details class="money-figures"><summary>Hourly figures</summary>
    <div class="table-scroll"><table class="table" aria-label="Net per hour">
      <thead><tr><th>Hour from</th><th class="right">In</th><th class="right">Out</th><th class="right">Net</th></tr></thead>
      <tbody>${[...buckets].reverse().filter((b) => b.count).map((b) => html`<tr key=${b.at}><td>${dateTime(b.at)}</td>
        <td class="right">${signed(b.income)}</td><td class="right">${signed(-b.spending)}</td>
        <td class="right">${signed(b.net)}</td></tr>`)}</tbody>
    </table></div></details>`;
}

export function History({ range, setRange }) {
  const [view, setView] = useState('hour');
  const now = useNow(30000);
  const { data, error, loading, reload } = useResource('/ledger', { hours: range, group: 'hour' }, { every: 15000 });
  const buckets = data && hourly(data.rows, range, now);
  const total = data?.total.net;
  return html`<section class="section money-history">
    <div class="money-bar">
      <h2>${view === 'hour' ? 'Net per hour' : 'Net, added up'}
        ${data && html`<span class="money-total">${signed(total)} in ${RANGES.find((r) => r.value === range).label}</span>`}
      </h2>
      <${Switch} label="Chart" value=${view} onChange=${setView}
        options=${[{ value: 'hour', label: 'Per hour' }, { value: 'sum', label: 'Added up' }]} />
      <${Switch} label="Period" value=${range} onChange=${setRange} options=${RANGES} />
    </div>
    <${ErrorNote} error=${error} onRetry=${reload} />
    ${loading && html`<p class="chart-empty">Reading the ledger.</p>`}
    ${data && !data.total.count && html`<p class="chart-empty">No credits moved in this period. Sales, purchases and
      contract payments appear here as ships make them.</p>`}
    ${data && data.total.count > 0 && (view === 'hour' ? html`<${Columns} buckets=${buckets} />`
      : html`<${LineChart} key=${range} height=${260} zero format=${compact} label="Net added up"
        series=${[{ name: 'Net', tone: 'bone', points: [[new Date(toMs(buckets[0].at)), 0], ...running(buckets)] }]} />`)}
    ${data && data.total.count > 0 && html`<${Figures} buckets=${buckets} />`}
  </section>`;
}
