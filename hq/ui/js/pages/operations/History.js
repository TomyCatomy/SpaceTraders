// Finished operations: how each ended and what it made.
import { useNow } from '../../clock.js';
import { ago, signed } from '../../format.js';
import { html, useState } from '../../lib.js';
import { Button } from '../../parts/Button.js';
import { ErrorNote } from '../../parts/ErrorNote.js';
import { State } from '../../parts/State.js';
import { Table } from '../../parts/Table.js';
import { href } from '../../router.js';
import { useResource } from '../../store.js';
import { Ships } from './columns.js';
import { age, changes, span, useNets } from './data.js';
import { isOver, kindTitle, plain, statusWord } from './words.js';

function Finished({ kinds }) {
  const now = useNow(30000);
  const all = useResource('/operations', { finished: true }, { every: 30000, on: changes });
  const { nets } = useNets();
  const rows = all.data && all.data.filter(isOver).sort((a, b) => Date.parse(b.finished_at) - Date.parse(a.finished_at));
  const columns = [
    { key: 'title', label: 'Operation', sort: true, render: (o) => html`<span class="ops-title">${o.title}</span>` },
    { key: 'kind', label: 'Kind', hide: 'phone', sort: true, render: (o) => kindTitle(kinds, o.kind) },
    { key: 'status', label: 'Outcome', sort: true, render: (o) => html`<span class="ops-state">
      <${State} state=${o.status} label=${statusWord(o)} />
      ${o.status !== 'done' && o.outcome?.reason && html`<span class="ops-reason" title=${plain(o.outcome.reason)}>
        ${plain(o.outcome.reason)}</span>`}</span>` },
    { key: 'ships', label: 'Ships', hide: 'phone', render: (o) => html`<${Ships} ships=${o.ships} />` },
    { key: 'net', label: 'Net', align: 'right', sort: (o) => nets?.get(o.id),
      render: (o) => signed(nets?.get(o.id) ?? (nets ? 0 : null)) },
    { key: 'ran', label: 'Ran for', align: 'right', hide: 'phone', sort: (o) => age(o, now),
      render: (o) => span(age(o, now)) },
    { key: 'finished_at', label: 'Ended', align: 'right', hide: 'phone', sort: true,
      render: (o) => ago(o.finished_at, now) },
  ];
  return html`<div>
    <${ErrorNote} error=${all.error} onRetry=${all.reload} />
    <${Table} label="Finished operations" rows=${rows} columns=${columns} href=${(o) => href('operations', o.id)}
      empty=${html`<p class="muted">No operation has finished yet.</p>`} />
  </div>`;
}

export function History({ kinds, open }) {
  const [shown, setShown] = useState(open);
  return html`<section class="section ops-history">
    <div class="row"><h2>Finished</h2>
      <${Button} small onClick=${() => setShown(!shown)} aria-expanded=${shown ? 'true' : 'false'}>
        ${shown ? 'Hide' : 'Show history'}<//></div>
    ${shown && html`<${Finished} kinds=${kinds} />`}
  </section>`;
}
