// The list: what is running, what each earns, and the finished ones behind a toggle.
import { useNow } from '../../clock.js';
import { signed } from '../../format.js';
import { html } from '../../lib.js';
import { Button } from '../../parts/Button.js';
import { Empty } from '../../parts/Empty.js';
import { ErrorNote } from '../../parts/ErrorNote.js';
import { PageHead } from '../../parts/Page.js';
import { Table } from '../../parts/Table.js';
import { href } from '../../router.js';
import { useResource } from '../../store.js';
import { columns } from './columns.js';
import { changes, useKinds, useNets } from './data.js';
import { History } from './History.js';
import { isOver } from './words.js';

const GROUPS = ['Earning and working', 'Needs a look', 'Paused', 'Standing by'];
const groupOf = (op) => {
  if (op.status === 'paused') return GROUPS[2];
  if (op.waiting_on?.parked) return GROUPS[3];
  return op.status === 'waiting' || op.target?.message ? GROUPS[1] : GROUPS[0];
};

function Headline({ total, running }) {
  return html`<div class="ops-headline">
    <p class="ops-headline-figure">${total === undefined ? '—' : signed(total)}</p>
    <p class="dim">net in the last hour, ${running} operation${running === 1 ? '' : 's'} running</p>
  </div>`;
}

export function List({ route }) {
  const now = useNow(5000);
  const ops = useResource('/operations', null, { every: 10000, on: changes });
  const kinds = useKinds();
  const { nets, total } = useNets(1);
  const rows = ops.data && ops.data.filter((o) => !isOver(o))
    .sort((a, b) => GROUPS.indexOf(groupOf(a)) - GROUPS.indexOf(groupOf(b))
      || (nets?.get(b.id) || 0) - (nets?.get(a.id) || 0));
  const max = Math.max(1, ...(rows || []).map((o) => Math.abs(nets?.get(o.id) || 0)));
  return html`<div class="page operations" data-page="operations" data-tour="operations-page">
    <${PageHead} title="Operations">
      <${Button} kind="primary" href=${href('operations', null, { start: 1 })}>Start an operation<//>
    <//>
    <${ErrorNote} error=${ops.error} onRetry=${ops.reload} />
    ${ops.loading && html`<p class="dim">Reading the operations…</p>`}
    ${rows && rows.length > 0 && html`<${Headline} total=${total} running=${rows.length} />`}
    <div data-tour="operations-list"><${Table} label="Running operations" rows=${rows} href=${(o) => href('operations', o.id)} groupBy=${groupOf}
      groupLabel=${(g, m) => html`${g} <span class="dim">${m.length}</span>`}
      columns=${columns({ kinds: kinds.data, nets, max, now })}
      empty=${html`<${Empty} title="Nothing is running"
        text="Operations put your ships to work: trading, mining, scouting, contracts, building the gate.">
        <${Button} kind="primary" href=${href('operations', null, { start: 1 })}>Start an operation<//><//>`} /></div>
    <${History} kinds=${kinds.data} open=${route.query.history === '1'} />
  </div>`;
}
