// Net per hour as columns above and below a zero line, with a tooltip by pointer or arrow keys.
import { compact, dateTime, signed, time } from '../../format.js';
import { html, useState } from '../../lib.js';
import { linear, niceTicks } from '../../parts/chart/scale.js';
import { useWidth } from '../../parts/chart/useWidth.js';
import { HOUR, joined } from './hours.js';

const H = 260;
const LEFT = 52;

function column(x, w, y0, y1) {
  const r = Math.min(3, w / 2, Math.abs(y1 - y0));
  const d = y1 < y0 ? 1 : -1; // up or down from the zero line
  return `M${x} ${y0}V${y1 + d * r}Q${x} ${y1} ${x + r} ${y1}H${x + w - r}Q${x + w} ${y1} ${x + w} ${y1 + d * r}V${y0}Z`;
}

/** Hours per column so that each stays at least 6px wide. */
const sizeFor = (n, width) => [1, 2, 3, 4, 6, 8, 12].find((s) => (width - LEFT) / Math.ceil(n / s) >= 6) || 24;

function Tip({ b, x, width }) {
  const side = x > width / 2 ? `right:${width - x + 8}px` : `left:${x + 8}px`;
  return html`<div class="chart-tip" style=${side} role="status">
    <p>${dateTime(b.at)}–${time(b.at + b.hours * HOUR)}</p>
    <div><span>Net${b.hours > 1 ? ' per hour' : ''}</span><b>${signed(b.net / b.hours)}</b></div>
    <div><span>In</span><b>${signed(b.income)}</b></div>
    <div><span>Out</span><b>${signed(-b.spending)}</b></div>
    <div><span>Movements</span><b>${b.count}</b></div>
  </div>`;
}

function Plot({ data, width, at, setAt }) {
  const values = data.map((b) => b.net / b.hours).concat(0);
  const ticks = niceTicks(Math.min(...values), Math.max(...values));
  const y = linear(ticks[0], ticks.at(-1), H - 24, 8);
  const slot = (width - LEFT) / data.length;
  const w = Math.max(2, Math.min(28, slot - 2));
  const x = (i) => LEFT + i * slot + (slot - w) / 2;
  const span = data.length * data[0].hours;
  const fit = Math.ceil(data.length / Math.max(2, Math.floor((width - LEFT) / 90)));
  const day = Math.ceil(24 / data[0].hours);
  const every = span > 72 ? Math.ceil(fit / day) * day : fit; // dates must not repeat
  const label = (b) => (span > 72 ? dateTime(b.at).split(',')[0] : time(b.at));
  return html`<svg width=${width} height=${H} aria-hidden="true">
    ${ticks.map((v) => html`<g key=${v}><line class=${v === 0 ? 'baseline' : 'grid'} x1=${LEFT} x2=${width}
      y1=${y(v)} y2=${y(v)} /><text class="tick" x=${LEFT - 8} y=${y(v)} text-anchor="end" dy="0.35em">
      ${compact(v)}</text></g>`)}
    ${data.map((b, i) => html`<g key=${b.at}>
      ${b.net !== 0 && html`<path d=${column(x(i), w, y(0), y(b.net / b.hours))}
        class=${`money-col ${b.net < 0 ? 'loss' : ''} ${i === data.length - 1 ? 'now' : ''} ${at === i ? 'at' : ''}`} />`}
      <rect class="money-hit" x=${LEFT + i * slot} y="0" width=${slot} height=${H - 24} onPointerEnter=${() => setAt(i)}
        onPointerDown=${() => setAt(i)} />
    </g>`)}
    ${data.map((b, i) => (data.length - 1 - i) % every === 0 && html`<text key=${`t${b.at}`} class="tick"
      x=${Math.min(x(i) + w / 2, width - 18)} y=${H - 6} text-anchor="middle">${label(b)}</text>`)}
  </svg>`;
}

export function Columns({ buckets }) {
  const [ref, width] = useWidth();
  const [at, setAt] = useState(null);
  const size = width ? sizeFor(buckets.length, width) : 1;
  const data = joined(buckets, size);
  const key = (e) => {
    const by = { ArrowLeft: -1, ArrowRight: 1 }[e.key];
    if (!by) return;
    e.preventDefault();
    setAt(Math.max(0, Math.min(data.length - 1, at == null ? data.length - 1 : at + by)));
  };
  const slot = (width - LEFT) / data.length;
  return html`<figure class="chart" ref=${ref}>
    <div class="chart-plot" tabindex="0" role="img" aria-label="Net credits per hour, column chart"
      onKeyDown=${key} onPointerLeave=${() => setAt(null)} onBlur=${() => setAt(null)}>
      ${width > 0 && html`<${Plot} data=${data} width=${width} at=${at} setAt=${setAt} />`}
      ${at != null && data[at] && html`<${Tip} b=${data[at]} x=${LEFT + (at + 0.5) * slot} width=${width} />`}
    </div>
    <p class="hint">${size > 1 ? `Each column is the hourly average of ${size} hours. ` : ''}
      The last column, drawn hollow, is still running.</p>
  </figure>`;
}
