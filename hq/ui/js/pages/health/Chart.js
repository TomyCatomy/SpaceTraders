// Requests per minute, stacked by priority, against the limit; a mark over minutes the server refused some.
import { time, toMs } from '../../format.js';
import { html, useState } from '../../lib.js';
import { linear, niceTicks } from '../../parts/chart/scale.js';
import { useWidth } from '../../parts/chart/useWidth.js';
import { BANDS, banded } from './words.js';

const H = 240;
const LEFT = 36;

function Tip({ m, x, width }) {
  const side = x > width / 2 ? `right:${width - x + 8}px` : `left:${x + 8}px`;
  const counts = banded(m.by_priority);
  return html`<div class="chart-tip" style=${side} role="status">
    <p>${time(m.minute)}</p>
    <div><span>Requests</span><b>${m.requests}</b></div>
    ${BANDS.map((b, i) => counts[i] > 0 && html`<div key=${b.key}><span>${b.label}</span><b>${counts[i]}</b></div>`)}
    <div><span>Refused as too fast</span><b>${m.rate_limited}</b></div>
    <div><span>Longest wait</span><b>${m.wait_max.toFixed(1)} s</b></div>
  </div>`;
}

function Plot({ minutes, limit, width, setAt, at }) {
  const ticks = niceTicks(0, Math.max(limit * 1.1, ...minutes.map((m) => m.requests)));
  const y = linear(0, ticks.at(-1), H - 22, 8);
  const slot = (width - LEFT) / minutes.length;
  const w = Math.max(1, slot - (slot > 4 ? 2 : 0.5));
  const x = (i) => LEFT + i * slot;
  const every = Math.ceil(minutes.length / Math.max(2, Math.floor((width - LEFT) / 90)));
  return html`<svg width=${width} height=${H} aria-hidden="true">
    ${ticks.map((v) => html`<g key=${v}><line class=${v ? 'grid' : 'baseline'} x1=${LEFT} x2=${width} y1=${y(v)}
      y2=${y(v)} /><text class="tick" x=${LEFT - 8} y=${y(v)} text-anchor="end" dy="0.35em">${v}</text></g>`)}
    ${minutes.map((m, i) => {
      let base = 0;
      return html`<g key=${m.minute} class=${at === i ? 'health-at' : ''}>
        ${banded(m.by_priority).map((n, band) => {
          const from = base;
          base += n;
          return n > 0 && html`<rect key=${band} class=${`health-band-${band}`} x=${x(i)} width=${w} y=${y(base)}
            height=${Math.max(1, y(from) - y(base) - (from ? 1 : 0))} />`;
        })}
        ${m.rate_limited > 0 && html`<rect class="health-refused" x=${x(i)} width=${Math.max(3, w)}
          y=${y(m.requests) - 8} height="4" />`}
        <rect class="money-hit" x=${x(i)} width=${slot} y="0" height=${H - 22} onPointerEnter=${() => setAt(i)}
          onPointerDown=${() => setAt(i)} />
      </g>`;
    })}
    <line class="health-limit" x1=${LEFT} x2=${width} y1=${y(limit)} y2=${y(limit)} />
    <text class="health-limit-label" x=${LEFT + 4} y=${y(limit) - 5}>Limit ${limit} a minute</text>
    ${minutes.map((m, i) => (minutes.length - 1 - i) % every === 0 && html`<text key=${`t${m.minute}`} class="tick"
      x=${Math.min(x(i), width - 18)} y=${H - 5} text-anchor="middle">${time(toMs(m.minute))}</text>`)}
  </svg>`;
}

export function Chart({ minutes, limit }) {
  const [ref, width] = useWidth();
  const [at, setAt] = useState(null);
  const slot = (width - LEFT) / minutes.length;
  const key = (e) => {
    const by = { ArrowLeft: -1, ArrowRight: 1 }[e.key];
    if (!by) return;
    e.preventDefault();
    setAt(Math.max(0, Math.min(minutes.length - 1, at == null ? minutes.length - 1 : at + by)));
  };
  return html`<figure class="chart" ref=${ref}>
    <figcaption class="legend">${BANDS.map((b, i) => html`<span key=${b.key}><i class=${`health-key health-band-${i}`}></i>
      ${b.label}</span>`)}<span><i class="health-key health-refused"></i>Some refused</span></figcaption>
    <div class="chart-plot" tabindex="0" role="img" aria-label="Requests per minute, column chart" onKeyDown=${key}
      onPointerLeave=${() => setAt(null)} onBlur=${() => setAt(null)}>
      ${width > 0 && html`<${Plot} minutes=${minutes} limit=${limit} width=${width} at=${at} setAt=${setAt} />`}
      ${at != null && minutes[at] && html`<${Tip} m=${minutes[at]} x=${LEFT + (at + 0.5) * slot} width=${width} />`}
    </div>
  </figure>`;
}
