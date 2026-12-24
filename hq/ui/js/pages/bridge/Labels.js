// The waypoint labels that fit. They step aside from ships and courses, and stay where they are while clear.
import { html, useMemo, useRef } from '../../lib.js';
import { useNow } from '../../clock.js';
import { waypoint } from '../../format.js';
import { radiusOf } from './glyphs.js';
import { placeLabels } from './labelPlaces.js';
import { glyphScale } from './layout.js';
import { crowding } from './crowding.js';

const RANK = { JUMP_GATE: 90, ENGINEERED_ASTEROID: 85, GAS_GIANT: 80, PLANET: 75, ASTEROID_BASE: 70,
  ORBITAL_STATION: 40, FUEL_STATION: 35, MOON: 30, ASTEROID: 10 };
const FROM_ZOOM = { MOON: 1.5, ORBITAL_STATION: 1.3, FUEL_STATION: 1, ASTEROID: 2.4 };

/** The boxes of the glyphs and parked ships, which no text may cover. */
export function occupied(places, proj, berths) {
  const s = glyphScale(proj.k);
  const boxes = [[proj.cx - 14, proj.cy - 14, proj.cx + 14, proj.cy + 14]];
  for (const { wp, x, y } of places.values()) {
    const r = radiusOf(wp.type) * s;
    boxes.push([x - r, y - r, x + r, y + r + 2]);
  }
  for (const b of berths) boxes.push(b.left ? [b.x - b.width, b.y - 6, b.x + 4, b.y + 6] : [b.x - 4, b.y - 6, b.x + b.width, b.y + 6]);
  return boxes;
}

function items(places, proj, lit) {
  const s = glyphScale(proj.k);
  return [...places.values()].filter(({ wp }) => lit.has(wp.symbol) || proj.k >= (FROM_ZOOM[wp.type] || 0))
    .map(({ wp, x, y }) => ({ key: wp.symbol, x, y, r: radiusOf(wp.type) * s, text: waypoint(wp.symbol),
      force: lit.has(wp.symbol), priority: (lit.has(wp.symbol) ? 1000 : 0) + (RANK[wp.type] || 0)
        + (wp.traits.includes('MARKETPLACE') ? 5 : 0) }));
}

export function Labels({ places, proj, sel, hover, taken, ships, legs, berthKey }) {
  const tick = Math.floor(useNow(1000) / 3000);
  const memory = useRef(new Map());
  const placed = useMemo(() => placeLabels(items(places, proj, new Set([sel.at, hover?.at].filter(Boolean))), taken,
    { ...proj, crowd: crowding(ships, legs), memory: memory.current }),
  [places, proj, sel.at, hover?.at, legs, berthKey, tick]);
  return html`<g class="labels">${placed.map((l) => html`<g key=${l.key} data-pick="at" data-id=${l.key}
    class="label ${sel.at === l.key ? 'selected' : ''} ${l.priority % 1000 < 50 ? 'minor' : ''}">
    ${sel.at === l.key && html`<rect x=${l.box[0] - 2} y=${l.box[1] - 1} width=${l.box[2] - l.box[0] + 4} height="14" />`}
    <text x=${l.x} y=${l.y} text-anchor=${l.anchor}>${l.text}</text></g>`)}</g>`;
}
