// A net figure with a bar from a common zero: earned to the right (solid), lost to the left (hollow).
import { signed } from '../../format.js';
import { html } from '../../lib.js';

export function NetBar({ net, max }) {
  if (net === undefined || net === null) return html`<span class="dim">—</span>`;
  const width = max ? (50 * Math.abs(net)) / max : 0;
  return html`<span class="ops-net">
    <span class="ops-net-track" aria-hidden="true">
      ${net !== 0 && html`<i class=${net < 0 ? 'loss' : 'gain'} style=${`width:${width}%`}></i>`}</span>
    <span class="ops-net-value">${signed(net)}</span>
  </span>`;
}
