// LineChart's SVG: gridlines, axis labels, lines, end labels and the crosshair.
import { html } from '../../lib.js';
import { path, timeLabel, valueAt } from './scale.js';

export function Plot({ series, frame, x, y, ticks, step, zero, format, at, ends }) {
  const { width, height, left, right, top, bottom, t0, t1 } = frame;
  const times = width < 420 ? [t0, t1] : [t0, t0 + (t1 - t0) / 2, t1];
  const anchor = (i) => (i === 0 ? 'start' : i === times.length - 1 ? 'end' : 'middle');
  return html`<svg width=${width} height=${height} aria-hidden="true">
    ${ticks.map((v) => html`<g key=${v}>
      <line class=${zero && v === 0 ? 'baseline' : 'grid'} x1=${left} x2=${width - right} y1=${y(v)} y2=${y(v)} />
      <text class="tick" x=${left - 8} y=${y(v)} text-anchor="end" dy="0.35em">${format(v)}</text>
    </g>`)}
    ${times.map((t, i) => html`<text key=${i} class="tick" x=${x(t)} y=${height - bottom + 18}
      text-anchor=${anchor(i)}>${timeLabel(t, t1 - t0)}</text>`)}
    ${series.map((s) => html`<g key=${s.name} class="tone-${s.tone || 'bone'}">
      <path class="line" d=${path(s.points, x, y, step)} />
      ${s.points.length === 1 && html`<circle class="dot" cx=${x(s.points[0][0])} cy=${y(s.points[0][1])} r="4" />`}
    </g>`)}
    ${ends.map((e) => html`<text key=${e.name} class="end-label" x=${width - right + 8} y=${e.y} dy="0.35em">
      ${e.name}</text>`)}
    ${at != null && html`<g>
      <line class="crosshair" x1=${x(at)} x2=${x(at)} y1=${top} y2=${height - bottom} />
      ${series.map((s) => {
        const v = valueAt(s.points, at, step);
        return v != null && html`<circle key=${s.name} class="dot tone-${s.tone || 'bone'}" cx=${x(at)} cy=${y(v)}
          r="4" />`;
      })}
    </g>`}
  </svg>`;
}
