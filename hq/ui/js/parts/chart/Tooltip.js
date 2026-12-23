// The values of every series at the crosshair's time.
import { dateTime } from '../../format.js';
import { html } from '../../lib.js';
import { valueAt } from './scale.js';

export function Tooltip({ series, at, step, format, x, width }) {
  const side = x > width / 2 ? `right:${width - x + 12}px` : `left:${x + 12}px`;
  return html`<div class="chart-tip" style=${side} role="status">
    <p>${dateTime(at)}</p>
    ${series.map((s) => {
      const v = valueAt(s.points, at, step);
      return html`<div key=${s.name} class="tone-${s.tone || 'bone'}">
        <i class="key"></i><span>${s.name}</span><b>${v == null ? '—' : format(v)}</b></div>`;
    })}
  </div>`;
}
