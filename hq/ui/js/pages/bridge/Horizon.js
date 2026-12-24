// The horizon: every arrival and cooldown in any system as a mark sliding left towards now.
import { html, useEffect, useRef, useState } from '../../lib.js';
import { useNow } from '../../clock.js';
import { duration, system as systemOf, waypoint } from '../../format.js';
import { SHIPS } from './glyphs.js';
import { lanes, scale, SPAN, ticks } from './horizonModel.js';
import { inTransit } from './ships.js';

const TOP = 22;
const LANE = 17;
const AXIS = 24;

function useBox(ref) {
  const [box, setBox] = useState({ width: 0, height: 0 });
  useEffect(() => {
    const seen = new ResizeObserver(([e]) => setBox({ width: e.contentRect.width, height: e.contentRect.height }));
    seen.observe(ref.current);
    return () => seen.disconnect();
  }, []);
  return box;
}

function Arrival({ item, x, y, sel, lit, onSelect, onHover }) {
  const { ship, text, labelled, left } = item;
  const on = sel.ship === ship.symbol;
  const hot = on || lit;
  return html`<g transform=${`translate(0 ${y})`}>
  <g class="due tone-${ship.tone} ${hot ? 'lit' : ''} ${on ? 'selected' : ''}" role="button" tabindex="0"
    style=${`transform: translateX(${x.toFixed(1)}px)`}
    aria-label=${`${ship.short} arrives at ${waypoint(ship.waypoint)} in ${duration(left)}`}
    onClick=${() => onSelect({ ship: ship.symbol })} onKeyDown=${(e) => e.key === 'Enter' && onSelect({ ship: ship.symbol })}
    onPointerEnter=${() => onHover({ ship: ship.symbol })} onPointerLeave=${() => onHover(null)}
    onFocus=${() => onHover({ ship: ship.symbol })} onBlur=${() => onHover(null)}>
    <title>${ship.symbol} arrives at ${ship.waypoint} in ${duration(left)}</title>
    ${on && labelled && html`<rect class="due-back" x="-7" y="-8" width=${item.width + 6} height="16" />`}
    <rect class="hit" x="-7" y="-8" width=${labelled ? item.width + 6 : 14} height="16" />
    <path class="chevron" d=${SHIPS[ship.tone]} transform=${labelled ? 'rotate(180) scale(.8)' : 'rotate(180) scale(.5)'} />
    ${(labelled || hot) && html`<text x="9" y="4">${text}</text>`}
  </g></g>`;
}

export function Horizon({ data, system, sel, hover, onSelect, onHover }) {
  const ref = useRef(null);
  const memory = useRef(new Map());
  const { width, height } = useBox(ref);
  const now = useNow(1000);
  const axis = scale(width);
  const base = height - AXIS;
  const count = Math.max(1, Math.floor((base - TOP - 6) / LANE));
  const flying = data.ships.filter((s) => inTransit(s, now));
  const items = flying.filter((s) => s.arrival - now <= SPAN * 1000).map((ship) => {
    const elsewhere = ship.system === system ? '' : `${systemOf(ship.waypoint).split('-')[1]} `;
    const text = `${ship.short} → ${elsewhere}${waypoint(ship.waypoint)}`;
    const left = (ship.arrival - now) / 1000;
    return { key: ship.symbol, ship, text, left, x: axis.x(left), width: text.length * 6.1 + 20 };
  });
  const later = flying.length - items.length;
  const cooling = data.ships.filter((s) => s.cooldownUntil > now && s.cooldownUntil - now <= SPAN * 1000);
  const lit = new Set(hover?.ships || (hover?.ship ? [hover.ship] : []));

  return html`<section class="bridge-horizon" data-tour="horizon" aria-label="Horizon: arrivals and cooldowns in the next hour" ref=${ref}>
    ${width > 0 && html`<svg width=${width} height=${height}>
      ${ticks(axis).map((m) => html`<g key=${m} class="hz-tick" transform=${`translate(${axis.x(m * 60)} 0)`}>
        <line y1=${TOP - 6} y2=${base + 5} /><text y=${base + 18}>${m} min</text></g>`)}
      <line class="hz-axis" x1="0" x2=${width} y1=${base} y2=${base} />
      <g class="hz-now" transform=${`translate(${axis.now} 0)`}><line y1=${TOP - 2} y2=${base + 6} />
        <text y=${base + 18}>Now</text></g>
      ${cooling.map((s) => html`<g key=${s.symbol} class="hz-cool ${lit.has(s.symbol) || sel.ship === s.symbol ? 'lit' : ''}"
        style=${`transform: translate(${axis.x((s.cooldownUntil - now) / 1000).toFixed(1)}px, ${base}px)`}
        onClick=${() => onSelect({ ship: s.symbol })} onPointerEnter=${() => onHover({ ship: s.symbol })}
        onPointerLeave=${() => onHover(null)}>
        <title>${s.symbol} cooldown ends in ${duration((s.cooldownUntil - now) / 1000)}</title>
        <line y1="-6" y2="0" /><rect class="hit" x="-3" y="-8" width="6" height="10" /></g>`)}
      ${lanes(items, count, memory.current).map((item) => html`<${Arrival} key=${item.key} item=${item} x=${item.x}
        y=${item.labelled ? base - 14 - item.lane * LANE : base - 4} sel=${sel} lit=${lit.has(item.key)} onSelect=${onSelect} onHover=${onHover} />`)}
      ${later > 0 && html`<text class="hz-later" x=${width - 10} y=${base - 8}>${later} later</text>`}
    </svg>`}
    ${data.fleet.data && !flying.length && html`<p class="hz-empty">Nothing in flight.</p>`}
    ${!data.fleet.data && html`<p class="hz-empty">${data.fleet.error ? 'The fleet could not be read.' : 'Reading the fleet…'}</p>`}
    <p class="hz-title">Arrivals</p>
  </section>`;
}
