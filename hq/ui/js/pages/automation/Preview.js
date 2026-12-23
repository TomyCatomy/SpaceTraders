// What a rule would do with today's idle ships (a dry run; nothing changes).
import { html } from '../../lib.js';
import { href } from '../../router.js';
import { lower } from '../money/text.js';

function words(e, titles, operations) {
  if (e.would === 'hold') return 'would be held';
  if (e.would === 'join') {
    const op = operations.get(e.operation);
    return html`would join ${op ? html`<a href=${href('operations', op.id)}>${op.title}</a>` : 'an operation'}
      ${e.role ? ` as ${lower(e.role)}` : ''}`;
  }
  if (e.would === 'start') return `would start ${(titles.get(e.job) || lower(e.job)).toLowerCase()}`;
  return 'matches, but the rule cannot act on it now';
}

export function Preview({ result, titles, operations, ruleId }) {
  const ships = result.ships.filter((s) => s.rule === ruleId || s.rule == null);
  const mine = ships.filter((s) => s.rule === ruleId);
  return html`<div class="automation-preview" role="status">
    ${!mine.length ? html`<p>No idle ship would be taken by this rule now.</p>`
      : html`<ul>${mine.map((e) => html`<li key=${e.ship}><a href=${href('fleet', e.ship)}>${e.ship}</a>
          ${words(e, titles, operations)}</li>`)}</ul>`}
  </div>`;
}
