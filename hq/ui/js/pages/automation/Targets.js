// Operations that ask for a number of ships, and how far they are from it.
import { send } from '../../api.js';
import { html } from '../../lib.js';
import { ConfirmButton } from '../../parts/ConfirmButton.js';
import { href } from '../../router.js';
import { lower, plain } from '../money/text.js';

function Target({ op }) {
  const t = op.target;
  const want = t.ships ?? Object.values(t.roles || {}).reduce((a, b) => a + b, 0);
  const missing = Object.entries(t.shortfall || {});
  return html`<li>
    <div><p><a href=${href('operations', op.id)}><b>${op.title}</b></a></p>
      <p class="muted">${missing.length ? `Short of ${missing.map(([role, n]) => `${n} ${lower(role)}${n > 1 ? 's' : ''}`)
        .join(', ')}. ${t.last_error ? `Cannot buy: ${plain(t.last_error)}` : t.order ? 'Buying now.'
        : t.buy ? 'Buys what idle ships do not cover.' : 'Waiting for an idle ship that fits; it does not buy.'}`
        : 'At its target.'}</p></div>
    <div class="automation-count"><p><b>${t.members}</b> of ${want} ships</p>
      <div class="automation-meter"><i style=${`width:${want ? Math.min(100, (100 * t.members) / want) : 100}%`}></i></div></div>
    <${ConfirmButton} small kind="quiet" label="Clear target" confirm="Clear this target" done="Target cleared"
      onConfirm=${() => send('PATCH', `/operations/${op.id}`, { target: {} })} />
  </li>`;
}

export function Targets({ operations }) {
  const list = operations.filter((o) => o.target);
  return html`<section class="section automation-targets">
    <h2>Ship targets</h2>
    <p class="muted">Filled before any rule is tried.</p>
    ${!list.length ? html`<p class="chart-empty">No operation asks for a number of ships.</p>`
      : html`<ul>${list.map((o) => html`<${Target} key=${o.id} op=${o} />`)}</ul>`}
  </section>`;
}
