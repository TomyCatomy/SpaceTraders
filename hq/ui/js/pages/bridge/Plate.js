// The chart plate under everything: range rings at real distances, the bearing scale and the star.
import { html } from '../../lib.js';
import { ringsFor } from './projection.js';

const ANGLES = [-0.36, -0.64, 0.36, 0.64, -0.14, 0.86].map((a) => a * Math.PI);
const hits = (x, y, [a, b, c, d]) => x + 11 > a && x - 11 < c && y + 6 > b && y - 6 < d;

/** One label per ring, at the first of a few bearings where it touches nothing in `taken`; else none. */
export function ringLabels(proj, taken) {
  let last = 0;
  return ringsFor(proj).flatMap((d) => {
    const r = proj.radius(d);
    if (r - last < 17) return [];
    const at = ANGLES.map((a) => [proj.cx + r * Math.cos(a), proj.cy + r * Math.sin(a)])
      .find(([x, y]) => !taken.some((box) => hits(x, y, box)));
    if (!at) return [];
    last = r;
    return [{ d, x: at[0], y: at[1] }];
  });
}

function scaleTicks(r) {
  let d = '';
  for (let deg = 0; deg < 360; deg += 2) {
    const a = (deg * Math.PI) / 180;
    const len = deg % 30 === 0 ? 10 : deg % 10 === 0 ? 6 : 3;
    d += `M${(r * Math.cos(a)).toFixed(1)} ${(r * Math.sin(a)).toFixed(1)}L${((r + len) * Math.cos(a)).toFixed(1)} ${
      ((r + len) * Math.sin(a)).toFixed(1)}`;
  }
  return d;
}

const RAYS = Array.from({ length: 16 }, (_, i) => {
  const a = (i * Math.PI) / 8;
  const [from, to] = [7.5, i % 2 ? 10.5 : 14];
  return `M${(from * Math.cos(a)).toFixed(1)} ${(from * Math.sin(a)).toFixed(1)}L${(to * Math.cos(a)).toFixed(1)} ${
    (to * Math.sin(a)).toFixed(1)}`;
}).join('');

export function Plate({ proj, labels }) {
  const outer = proj.radius(proj.rmax) + 14;
  const rings = ringsFor(proj);
  return html`<g class="plate" aria-hidden="true">
    <g transform=${`translate(${proj.cx} ${proj.cy})`}>
      <path class="axis" d=${`M${-outer} 0H${outer}M0 ${-outer}V${outer}`} />
      ${rings.map((d) => html`<circle key=${d} class="ring" r=${proj.radius(d)} />`)}
      <circle class="rim" r=${outer} />
      <path class="bearing" d=${scaleTicks(outer)} />
      <circle class="star" r="5" /><circle class="star-ring" r="7.5" /><path class="star-rays" d=${RAYS} />
    </g>
    ${labels.map((l) => html`<text key=${l.d} class="ring-label" x=${l.x} y=${l.y + 4}>${l.d}</text>`)}
  </g>`;
}
