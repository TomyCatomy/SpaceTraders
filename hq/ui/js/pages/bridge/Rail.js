// The right column: what needs you, then the running operations.
import { html } from '../../lib.js';
import { rate, signed } from '../../format.js';
import { ErrorNote } from '../../parts/ErrorNote.js';
import { FixButtons } from '../../parts/FixButtons.js';
import { Mark, signalOf } from '../../parts/State.js';
import { href } from '../../router.js';
import { plain } from './words.js';

const ALERTS = ['stalled_operation', 'operation_failed', 'target_cannot_buy'];

function Attention({ items }) {
  if (!items.length) return html`<p class="rail-quiet">Nothing needs you.</p>`;
  return html`<ul class="attention-list">${items.map((a) => html`<li key=${`${a.code} ${a.subject.id}`}>
    <${Mark} state=${ALERTS.includes(a.code) ? 'alert' : 'held'} />
    <div><p title=${a.message}>${plain(a.message)}</p><${FixButtons} fix=${a.fix} /></div>
  </li>`)}</ul>`;
}

function Operations({ rows, full, onHover }) {
  if (!rows.length) {
    return html`<p class="rail-quiet">Nothing running. <a href=${href('prospects')}>See what would earn most.</a></p>`;
  }
  return html`<table class="ops"><thead><tr><th scope="col">Operation</th><th scope="col">Ships</th>
    <th scope="col" title="Credits earned less spent over the last hour">Net, 1 h</th></tr></thead><tbody>
    ${rows.map((o) => {
    const ships = full.get(o.id)?.ships.map((s) => s.ship) || [];
    const light = () => onHover({ ships });
    return html`<tr key=${o.id} onPointerEnter=${light} onPointerLeave=${() => onHover(null)}>
        <th scope="row"><a href=${href('operations', o.id)} onFocus=${light} onBlur=${() => onHover(null)}>
          <${Mark} state=${signalOf(o.status)} /><span class="op-title">${o.title}</span>
          <span class="sr">, ${o.status}</span></a></th>
        <td>${o.ships}</td><td class=${o.net_last_hour ? '' : 'nil'}>${signed(o.net_last_hour, true)}</td></tr>`;
  })}</tbody></table>`;
}

export function Rail({ data, onHover }) {
  const { overview, operations } = data;
  const full = new Map((operations.data || []).map((o) => [o.id, o]));
  const rows = (overview.data?.operations || []).filter((o) => !full.get(o.id)?.internal)
    .sort((a, b) => b.net_last_hour - a.net_last_hour || b.ships - a.ships);
  const attention = overview.data?.attention || [];
  return html`<div class="bridge-rail" data-tour="rail">
    ${overview.error && html`<${ErrorNote} error=${overview.error} onRetry=${overview.reload} />`}
    ${!overview.data && !overview.error && html`<p class="rail-quiet">Reading…</p>`}
    ${overview.data && html`
      <section data-tour="attention"><h2>Attention ${attention.length > 0 && html`<span>${attention.length}</span>`}</h2>
        <${Attention} items=${attention} /></section>
      <section><h2>Operations <span title="Net per hour, all credits">${rate(overview.data.net_per_hour?.last_hour, true)}</span></h2>
        <${Operations} rows=${rows} full=${full} onHover=${onHover} /></section>`}
  </div>`;
}
