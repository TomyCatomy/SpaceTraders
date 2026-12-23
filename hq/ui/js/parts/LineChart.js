// Lines over time with one y axis, a crosshair with a tooltip, a legend and end labels.
import { compact } from '../format.js';
import { html, useState } from '../lib.js';
import { Plot } from './chart/Plot.js';
import { Tooltip } from './chart/Tooltip.js';
import { linear, niceTicks, prepare, valueAt } from './chart/scale.js';
import { useWidth } from './chart/useWidth.js';

function frameOf(series, width, height, ends) {
  const times = series.flatMap((s) => s.points.map((p) => p[0]));
  const label = ends ? Math.max(...series.map((s) => s.name.length)) * 7 + 12 : 8;
  return { width, height, left: 56, right: label, top: 10, bottom: 26, t0: Math.min(...times), t1: Math.max(...times) };
}

/** Labels at the lines' ends, or none if any two would collide. */
function endLabels(series, y) {
  const ends = series.map((s) => ({ name: s.name, y: y(s.points.at(-1)[1]) })).sort((a, b) => a.y - b.y);
  return ends.some((e, i) => i && e.y - ends[i - 1].y < 15) ? [] : ends;
}

function Chart({ series, width, height, step, zero, format, label }) {
  const [at, setAt] = useState(null);
  const direct = series.length > 1 && width > 520;
  const frame = frameOf(series, width, height, direct);
  const values = series.flatMap((s) => s.points.map((p) => p[1])).concat(zero ? [0] : []);
  const ticks = niceTicks(Math.min(...values), Math.max(...values));
  const x = linear(frame.t0, frame.t1, frame.left, width - frame.right);
  const y = linear(ticks[0], ticks.at(-1), height - frame.bottom, frame.top);
  const times = [...new Set(series.flatMap((s) => s.points.map((p) => p[0])))].sort((a, b) => a - b);
  const nearest = (px) => times.reduce((best, t) => (Math.abs(x(t) - px) < Math.abs(x(best) - px) ? t : best));
  const move = (e) => setAt(nearest(e.clientX - e.currentTarget.getBoundingClientRect().left));
  const key = (e) => {
    const by = { ArrowLeft: -1, ArrowRight: 1 }[e.key];
    if (!by) return;
    e.preventDefault();
    const i = at == null ? times.length - 1 : times.indexOf(at) + by;
    setAt(times[Math.max(0, Math.min(times.length - 1, i))]);
  };
  const summary = series.map((s) => `${s.name} now ${format(valueAt(s.points, frame.t1, step))}`).join(', ');
  return html`<div class="chart-plot" tabindex="0" role="img" aria-label=${`${label || 'Chart'}: ${summary}`}
    onPointerMove=${move} onPointerDown=${move} onPointerLeave=${() => setAt(null)} onKeyDown=${key}
    onBlur=${() => setAt(null)}>
    <${Plot} series=${series} frame=${frame} x=${x} y=${y} ticks=${ticks} step=${step} zero=${zero} format=${format}
      at=${at} ends=${direct ? endLabels(series, y) : []} />
    ${at != null && html`<${Tooltip} series=${series} at=${at} step=${step} format=${format} x=${x(at)}
      width=${width} />`}
  </div>`;
}

export function LineChart({ series, height = 220, step = false, zero = false, format = compact, label,
  empty = 'No history yet.' }) {
  const [ref, width] = useWidth();
  const shown = prepare(series || []).filter((s) => s.points.length);
  return html`<figure class="chart" ref=${ref}>
    ${shown.length > 1 && html`<figcaption class="legend">
      ${shown.map((s) => html`<span key=${s.name} class="tone-${s.tone || 'bone'}"><i class="key"></i>${s.name}</span>`)}
    </figcaption>`}
    ${!shown.length ? html`<p class="chart-empty">${empty}</p>`
      : width > 0 && html`<${Chart} series=${shown} width=${width} height=${height} step=${step} zero=${zero}
          format=${format} label=${label} />`}
  </figure>`;
}
