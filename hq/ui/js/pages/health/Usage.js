// What the requests were for and who sent them.
import { credits } from '../../format.js';
import { html, useState } from '../../lib.js';
import { ErrorNote } from '../../parts/ErrorNote.js';
import { useResource } from '../../store.js';
import { endpoint, source } from './words.js';

function Counts({ head, rows }) {
  const [all, setAll] = useState(false);
  const max = Math.max(1, ...rows.map((r) => r.requests));
  return html`<table class="table health-counts">
    <thead><tr><th scope="col">${head}</th><th class="right">Requests</th><th class="hide-phone"></th>
      <th class="right">Refused</th><th class="right">Errors</th></tr></thead>
    <tbody>${(all ? rows : rows.slice(0, 8)).map((r) => html`<tr key=${r.key}><th scope="row" title=${r.title}>${r.name}</th>
      <td class="right">${credits(r.requests)}</td>
      <td class="health-share hide-phone" aria-hidden="true"><i style=${`width:${(100 * r.requests) / max}%`}></i></td>
      <td class="right">${r.rate_limited || '—'}</td><td class="right">${r.errors || '—'}</td></tr>`)}</tbody>
  </table>
  ${rows.length > 8 && html`<button type="button" class="link" onClick=${() => setAll(!all)}>
    ${all ? 'Show the first 8' : `Show all ${rows.length}`}</button>`}`;
}

export function Usage({ minutes }) {
  const points = useResource('/requests/endpoints', { minutes }, { every: 15000 });
  const summary = useResource('/requests/summary', { minutes }, { every: 10000 });
  const endpoints = (points.data || []).map((e) => ({ ...e, key: `${e.method} ${e.endpoint}`, name: endpoint(e) }));
  const sources = Object.entries(summary.data?.by_source || {}).sort((a, b) => b[1].requests - a[1].requests)
    .map(([kind, g]) => ({ ...g, key: kind, name: source(kind) }));
  const span = minutes === 60 ? 'last hour' : 'last 2 hours';
  return html`<section class="section health-usage">
    <div><h2>What the requests were for <span class="money-total">${span}</span></h2>
    <${ErrorNote} error=${points.error} onRetry=${points.reload} />
    ${points.data && !endpoints.length && html`<p class="chart-empty">No requests in this period.</p>`}
    ${endpoints.length > 0 && html`<${Counts} head="Request" rows=${endpoints} />`}</div>
    ${sources.length > 0 && html`<div><h2>Who sent them <span class="money-total">${span}</span></h2>
      <${Counts} head="Sender" rows=${sources} /></div>`}
  </section>`;
}
