// The running operations' columns.
import { html } from '../../lib.js';
import { age, span } from './data.js';
import { NetBar } from './NetBar.js';
import { StateCell } from './StateCell.js';
import { byShip, kindTitle, shortShip } from './words.js';

export function Ships({ ships }) {
  if (!ships.length) return html`<span class="dim">none yet</span>`;
  const names = ships.map((s) => s.ship).sort(byShip).map(shortShip);
  const shown = names.slice(0, 16);
  return html`<span title=${names.join(', ')}><b>${ships.length}</b>
    <span class="dim">${' '}${shown.join(' ')}${names.length > shown.length ? ` +${names.length - shown.length}` : ''}</span></span>`;
}

export const columns = ({ kinds, nets, max, now }) => [
  { key: 'title', label: 'Operation', sort: true, render: (o) => html`<span class="ops-title">${o.title}</span>` },
  { key: 'kind', label: 'Kind', sort: true, hide: 'phone', render: (o) => kindTitle(kinds, o.kind) },
  { key: 'status', label: 'State', sort: true, render: (o) => html`<${StateCell} op=${o} now=${now} />` },
  { key: 'ships', label: 'Ships', hide: 'phone', sort: (o) => o.ships.length,
    render: (o) => html`<${Ships} ships=${o.ships} />` },
  { key: 'net', label: 'Net, last hour', align: 'right', sort: (o) => nets?.get(o.id),
    render: (o) => html`<${NetBar} net=${nets?.get(o.id) ?? (nets ? 0 : null)} max=${max} />` },
  { key: 'age', label: 'Age', align: 'right', hide: 'phone', sort: (o) => age(o, now),
    render: (o) => span(age(o, now)) },
];
