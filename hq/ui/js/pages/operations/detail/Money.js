// Net total, net last hour and ships, with the running total over time.
import { signed } from '../../../format.js';
import { html } from '../../../lib.js';
import { ErrorNote } from '../../../parts/ErrorNote.js';
import { Figure } from '../../../parts/Figure.js';
import { LineChart } from '../../../parts/LineChart.js';
import { useResource } from '../../../store.js';
import { age, span, useNets } from '../data.js';

const HOUR = 3600e3;

/** The running total at each hour's end, from hourly rows. */
function running(rows, until) {
  const sorted = rows.map((r) => [Date.parse(r.keys.hour), r.net]).sort((a, b) => a[0] - b[0]);
  if (!sorted.length) return [];
  let sum = 0;
  const points = sorted.map(([at, net]) => [Math.min(at + HOUR, until), (sum += net)]);
  return [[sorted[0][0], 0], ...points];
}

export function Money({ op, now }) {
  const hourly = useResource('/ledger', { operation_id: op.id, group: 'hour' }, { every: 30000 });
  const last = useNets(1);
  const points = hourly.data ? running(hourly.data.rows, op.finished_at ? Date.parse(op.finished_at) : now) : [];
  return html`<section class="ops-money">
    <div class="ops-figures">
      <${Figure} big label="Net so far" value=${signed(hourly.data?.total?.net)} />
      <${Figure} label="Net, last hour" value=${signed(last.nets ? last.nets.get(op.id) || 0 : null)} />
      <${Figure} label="Ships" value=${String(op.ships.length)} />
      <${Figure} label=${op.finished_at ? 'Ran for' : 'Running for'} value=${span(age(op, now))} />
    </div>
    <div class="ops-chart">
      <${ErrorNote} error=${hourly.error} onRetry=${hourly.reload} />
      <${LineChart} height=${200} zero label="Net credits so far" empty="No money has moved yet."
        series=${[{ name: 'Net so far', tone: 'bone', points }]} />
    </div>
  </section>`;
}
