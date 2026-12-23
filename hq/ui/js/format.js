// Numbers, times, symbols and names as the UI writes them.
import { serverNow } from './clock.js';

export const DASH = '—';
export const MINUS = '−';
const whole = new Intl.NumberFormat('en-US', { maximumFractionDigits: 0 });
const missing = (n) => n === null || n === undefined || Number.isNaN(n);
export const toMs = (at) => (at instanceof Date ? at.getTime() : typeof at === 'number' ? at : Date.parse(at));

export const credits = (n) => (missing(n) ? DASH : whole.format(n).replace('-', MINUS));

export function compact(n) {
  if (missing(n)) return DASH;
  const size = Math.abs(n);
  const [unit, div] = size >= 999.5e6 ? ['B', 1e9] : size >= 999500 ? ['M', 1e6] : size >= 9999.5 ? ['k', 1e3] : ['', 1];
  const text = unit ? String(Number((size / div).toPrecision(3))) : whole.format(size);
  return (n < 0 && text !== '0' ? MINUS : '') + text + unit;
}

/** With a sign: +1,234, −56, 0. `short` uses the compact form. */
export function signed(n, short = false) {
  if (missing(n)) return DASH;
  const text = (short ? compact : credits)(Math.abs(Math.round(n)));
  return Math.round(n) === 0 ? text : (n > 0 ? '+' : MINUS) + text;
}
export const rate = (n, short = false) => (missing(n) ? DASH : `${signed(n, short)}/h`);

export function duration(seconds) {
  if (missing(seconds)) return DASH;
  const s = Math.max(0, Math.round(seconds));
  const [d, h, m] = [Math.floor(s / 86400), Math.floor(s / 3600) % 24, Math.floor(s / 60) % 60];
  if (d) return `${d} d ${h} h`;
  if (h) return `${h} h ${m} min`;
  return m ? `${m} min ${s % 60} s` : `${s} s`;
}

export function ago(at, now = serverNow()) {
  if (!at) return DASH;
  const s = (now - toMs(at)) / 1000;
  if (s < 5) return 'just now';
  return `${duration(s < 60 ? s : s - (s % 60)).replace(/ 0 (s|min|h)$/, '')} ago`;
}

export function until(at, now = serverNow()) {
  if (!at) return DASH;
  const s = (toMs(at) - now) / 1000;
  return s <= 0 ? 'now' : `in ${duration(Math.ceil(s))}`;
}

const pad = (n) => String(n).padStart(2, '0');
export function time(at, seconds = false) {
  if (!at) return DASH;
  const d = new Date(toMs(at));
  return `${pad(d.getHours())}:${pad(d.getMinutes())}${seconds ? `:${pad(d.getSeconds())}` : ''}`;
}
export function dateTime(at) {
  if (!at) return DASH;
  return `${new Date(toMs(at)).toLocaleDateString('en-GB', { day: 'numeric', month: 'short' })}, ${time(at)}`;
}

/** IRON_ORE -> Iron ore; also supply_market -> Supply market. */
export function words(symbol) {
  if (!symbol) return DASH;
  const text = String(symbol).replace(/[_.]+/g, ' ').trim().toLowerCase();
  return text.charAt(0).toUpperCase() + text.slice(1);
}
export const good = words;
export const kind = words;
export const shipType = (type) => (type ? words(String(type).replace(/^SHIP_/, '')) : DASH);
/** X1-DH7-B15E -> B15E; a system or anything else stays as it is. */
export function waypoint(symbol) {
  if (!symbol) return DASH;
  const parts = String(symbol).split('-');
  return parts.length === 3 ? parts[2] : String(symbol);
}
export const system = (symbol) => (symbol ? String(symbol).split('-').slice(0, 2).join('-') : DASH);
