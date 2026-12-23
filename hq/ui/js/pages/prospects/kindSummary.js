// Per kind: the expected and the actual total as two bars on the pair's own scale.
import { html } from '../../lib.js';
import { signed } from '../../format.js';

export const KIND = {
  trade: 'Trade rounds', contract: 'Contracts', extraction: 'Extraction', supply_market: 'Market supply',
  gate: 'Gate building', purchase: 'Ship purchases',
};

function off(error) {
  if (error == null) return 'none finished yet';
  if (Math.abs(error) < 1) return 'finished ones came in as expected';
  return `finished ones came in ${Math.round(Math.abs(error))}% ${error > 0 ? 'above' : 'below'} on average`;
}

const bar = (label, value, top, cls) => html`<div class="prospects-pair ${cls}">
  <span>${label}</span><i><b style=${`width:${top ? (Math.abs(value) / top) * 100 : 0}%`}></b></i>
  <em>${signed(value)}</em></div>`;

export function KindSummary({ summary }) {
  return html`<ul class="prospects-kinds">${summary.map((s) => {
    const top = Math.max(Math.abs(s.expected), Math.abs(s.actual));
    return html`<li key=${s.kind}>
      <h3>${KIND[s.kind] || s.kind}</h3>
      <p class="dim">${s.count} taken${s.open ? `, ${s.open} still running` : ''}; ${off(s.mean_error_pct)}</p>
      ${bar('Expected', s.expected, top, 'expected')}${bar('Actual', s.actual, top, 'actual')}
    </li>`;
  })}</ul>
  <p class="dim">Each pair has its own scale. Running ones count what they have made so far.</p>`;
}
