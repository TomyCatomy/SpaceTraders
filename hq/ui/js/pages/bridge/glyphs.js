// The engraved symbols of the waypoint types, drawn around 0,0.
import { html } from '../../lib.js';

const RADII = { PLANET: 6, GAS_GIANT: 9.5, MOON: 3.2, ORBITAL_STATION: 4, ASTEROID: 2.2, ENGINEERED_ASTEROID: 7,
  ASTEROID_BASE: 6, FUEL_STATION: 4.5, JUMP_GATE: 9 };
export const radiusOf = (type) => RADII[type] ?? 3;

const hatch = (r) => [-0.6, -0.2, 0.2, 0.6].map((t) => {
  const half = r * Math.sqrt(1 - t * t);
  return `M${(half * 0.1).toFixed(1)} ${(t * r).toFixed(1)}H${half.toFixed(1)}`;
}).join('');

const ROCKS = ['M-2.4 -.5 -.4 -2 2.2 -1 1.4 1.2 -1 1.6Z', 'M-1.8 -1.6 1 -1.8 2.8 .4 .2 1.4 -2 .6Z',
  'M-.8 -2.4 1.6 -.9 .8 2.2 -1.4 1.2 -1.2 -.6Z', 'M-3 0 -1 -1.4 1.2 -.6 2.6 -1.2 2 1.2 -.8 1Z',
  'M-1.6 -1 .6 -2.2 1.8 0 .2 .4 1 2 -1.4 1.4Z'];
const SIZES = [0.55, 0.75, 0.9, 1.05, 1.3, 1.6];
const arc = (r, from, to) => {
  const p = (a) => `${(r * Math.cos(a)).toFixed(2)} ${(r * Math.sin(a)).toFixed(2)}`;
  return `M${p(from)}A${r} ${r} 0 0 1 ${p(to)}`;
};
const GATE = [0, 1, 2, 3].map((i) => arc(9, (i * Math.PI) / 2 + 0.28, ((i + 1) * Math.PI) / 2 - 0.28)).join('');

const SHAPES = {
  PLANET: () => html`<circle class="g-body" r="6" /><path class="g-hair" d=${`M0 -6V6${hatch(6)}`} />`,
  GAS_GIANT: () => html`<circle class="g-body" r="9.5" />
    <path class="g-hair" d="M-8.9 -3.4H8.9M-9.5 0H9.5M-8.9 3.4H8.9M-6.4 6.6H6.4M-6.4 -6.6H6.4" />`,
  MOON: () => html`<circle class="g-body" r="3.2" />`,
  ORBITAL_STATION: () => html`<path class="g-body" d="M-3.2 -3.2H3.2V3.2H-3.2Z" /><path class="g-line"
    d="M0 -3.2V-5.5M0 3.2V5.5M-3.2 0H-5.5M3.2 0H5.5" />`,
  ASTEROID: (seed) => html`<path class="g-rock" d=${ROCKS[seed % ROCKS.length]}
    transform=${`rotate(${seed % 360}) scale(${SIZES[seed % SIZES.length]})`} />`,
  ENGINEERED_ASTEROID: () => html`<path class="g-body" d="M-6 -2 -2 -6.5 4 -5 7 0 4 5.5 -3 6 -6.5 2Z" />
    <path class="g-line" d="M-2.5 -2.5 2.5 2.5M2.5 -2.5 -2.5 2.5" />`,
  ASTEROID_BASE: () => html`<path class="g-body" d="M-5 -2 -2 -5.5 3.5 -4.5 5.5 0 3 4.5 -3 5 -5.5 1.5Z" />
    <path class="g-solid" d="M-2 -2H2V2H-2Z" />`,
  FUEL_STATION: () => html`<path class="g-body" d="M0 -5 4.6 3.4H-4.6Z" />`,
  JUMP_GATE: (seed, building) => html`<circle class="g-clear" r="9" />
    <path class="g-gate ${building ? 'building' : ''}" d=${GATE} /><circle class="g-solid" r="2" />`,
};

export function Glyph({ type, seed = 0, building }) {
  return (SHAPES[type] || SHAPES.MOON)(seed, building);
}

/** Ship marks by signal, pointing right: shape says the state as well as colour does. */
export const SHIPS = {
  working: 'M6.5 0 -5 -5 -2.2 0 -5 5Z',
  incoming: 'M6.5 0 -3 -5V5ZM-6 -4.5H-4.6V4.5H-6Z',
  held: 'M-4 -5H-1V5H-4ZM1 -5H4V5H1Z',
  idle: 'M6 0 -4.5 -4.4 -2.4 0 -4.5 4.4Z',
  alert: 'M0 -6 6 0 0 6 -6 0Z',
};
