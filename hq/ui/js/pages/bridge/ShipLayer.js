// The ships: chevrons moving along their flights by the server's clock, and the clusters at waypoints.
import { html } from '../../lib.js';
import { useNow } from '../../clock.js';
import { until, waypoint } from '../../format.js';
import { SHIPS } from './glyphs.js';
import { Name } from './Name.js';
import { shipAt } from './legs.js';
import { inTransit, progress } from './ships.js';

function events(ship, onSelect, onHover) {
  return {
    role: 'button', tabindex: 0, 'data-pick': 'ship', 'data-id': ship.symbol,
    onPointerEnter: () => onHover({ ship: ship.symbol }), onPointerLeave: () => onHover(null),
    onFocus: () => onHover({ ship: ship.symbol }), onBlur: () => onHover(null),
    onKeyDown: (e) => e.key === 'Enter' && onSelect({ ship: ship.symbol }),
  };
}

function Transit({ ship, leg, proj, now, lit, selected, onSelect, onHover }) {
  const share = progress(ship, now);
  const r = ship.route;
  if (share === null) return null;
  const { x, y, angle } = shipAt(leg, share);
  const label = `${ship.short}, ${waypoint(r.from.symbol)} to ${waypoint(r.to.symbol)}, arrives ${until(ship.arrival, now)}`;
  return html`<g class="ship tone-${ship.tone} ${lit ? 'lit' : ''} ${selected ? 'selected' : ''}">
    <g ...${events(ship, onSelect, onHover)} aria-label=${label}>
      <g transform=${`translate(${x.toFixed(1)} ${y.toFixed(1)})`}><circle class="hit" r="9" />
        <path class="chevron" d=${SHIPS[ship.tone]} transform=${`rotate(${angle.toFixed(0)}) scale(.8)`} /></g>
    </g>
    ${(lit || selected || proj.k >= 2.2) && html`<${Name} text=${ship.short} x=${x + 9} y=${y - 6} inverted=${selected} />`}
  </g>`;
}

function Berth({ berth, sel, lit, onSelect, onHover }) {
  const { x, y, ships, tones, symbol, left, lead } = berth;
  const one = ships.length === 1 ? ships[0] : null;
  const chosen = ships.find((s) => s.symbol === sel.ship);
  const marked = chosen || ships.find((s) => lit.has(s.symbol));
  const dir = left ? -1 : 1;
  const attrs = one ? events(one, onSelect, onHover) : {
    role: 'button', tabindex: 0, 'data-pick': 'at', 'data-id': symbol,
    onPointerEnter: () => onHover({ at: symbol }), onPointerLeave: () => onHover(null),
    onKeyDown: (e) => e.key === 'Enter' && onSelect({ at: symbol }),
  };
  return html`<g class="berth ${marked ? 'lit' : ''} ${chosen ? 'selected' : ''}" ...${attrs}
    aria-label=${`${ships.map((s) => s.short).join(', ')} at ${waypoint(symbol)}`} transform=${`translate(${x} ${y})`}>
    <circle class="hit" r="7" />
    <path class="leader" d=${lead} />
    ${marked && html`<circle class="halo" r="7" />`}
    ${tones.map((tone, i) => html`<path key=${tone} class="chevron tone-${tone}" d=${SHIPS[tone]}
      transform=${`translate(${dir * i * 7} 0) rotate(-90) scale(.6)`} />`)}
    ${!one && html`<text class="count" x=${dir * (tones.length * 7 - 2)} y="4"
      text-anchor=${left ? 'end' : 'start'}>${ships.length}</text>`}
    ${marked && html`<${Name} text=${marked.short} x=${-6} y=${19} inverted=${!!chosen} />`}
  </g>`;
}

export function ShipLayer({ ships, legs, proj, berths, sel, lit, onSelect, onHover }) {
  const now = useNow(100);
  const flying = ships.filter((s) => inTransit(s, now));
  const top = (s) => (s.symbol === sel.ship ? 2 : lit.has(s.symbol) ? 1 : 0);
  return html`<g class="fleet ${sel.ship || lit.size ? 'focusing' : ''}">
    ${berths.map((b) => html`<${Berth} key=${b.symbol} berth=${b} sel=${sel} lit=${lit} onSelect=${onSelect}
      onHover=${onHover} />`)}
    ${flying.sort((a, b) => top(a) - top(b)).map((s) => html`<${Transit} key=${s.symbol} ship=${s} leg=${legs.get(s.symbol)} proj=${proj} now=${now}
      lit=${lit.has(s.symbol)} selected=${sel.ship === s.symbol} onSelect=${onSelect} onHover=${onHover} />`)}
  </g>`;
}
