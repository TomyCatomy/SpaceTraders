// The waypoints: orbit circles, symbols and market ticks.
import { html } from '../../lib.js';
import { waypoint } from '../../format.js';
import { Glyph, radiusOf } from './glyphs.js';
import { glyphScale } from './layout.js';
import { typeName } from './words.js';

const isMarket = (wp) => wp.traits.includes('MARKETPLACE');

const seedOf = (symbol) => [...symbol].reduce((n, c) => (n * 31 + c.charCodeAt(0)) % 9973, 7);

function Body({ place, s, building, selected, onSelect, onHover }) {
  const { wp, x, y } = place;
  const r = radiusOf(wp.type);
  const name = `${typeName(wp.type)} ${waypoint(wp.symbol)}${isMarket(wp) ? ', market' : ''}`;
  return html`<g class="body t-${wp.type.toLowerCase()} ${selected ? 'selected' : ''}" role="button"
    tabindex=${wp.type === 'ASTEROID' ? -1 : 0} aria-label=${name} transform=${`translate(${x} ${y}) scale(${s})`}
    data-pick="at" data-id=${wp.symbol}
    onPointerEnter=${() => onHover({ at: wp.symbol })} onPointerLeave=${() => onHover(null)}
    onKeyDown=${(e) => e.key === 'Enter' && onSelect({ at: wp.symbol })}
    onFocus=${() => onHover({ at: wp.symbol })} onBlur=${() => onHover(null)}>
    <circle class="hit" r=${Math.max(8, r + 2)} />
    <${Glyph} type=${wp.type} seed=${seedOf(wp.symbol)} building=${building} />
    ${isMarket(wp) && html`<path class="market" d=${`M-3 ${r + 3}h6`} />`}
  </g>`;
}

export function Bodies({ places, proj, building, sel, onSelect, onHover }) {
  const s = glyphScale(proj.k);
  const all = [...places.values()];
  return html`<g class="bodies">
    ${all.filter((p) => p.orbit).map((p) => html`<circle key=${p.wp.symbol} class="orbit" cx=${p.x} cy=${p.y}
      r=${p.orbit} />`)}
    ${all.map((place) => html`<${Body} key=${place.wp.symbol} place=${place} s=${s}
      building=${building && place.wp.type === 'JUMP_GATE'} selected=${sel.at === place.wp.symbol}
      onSelect=${onSelect} onHover=${onHover} />`)}
  </g>`;
}
