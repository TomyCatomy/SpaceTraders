// The drawn course of each flight: from glyph rim to glyph rim, smooth where it passes the star.
import { radiusOf } from './glyphs.js';
import { glyphScale } from './layout.js';
import { flight } from './projection.js';

const PARTS = 96;
const STAR = 20; // px a course keeps from the star

function end(proj, places, wp) {
  const place = places.get(wp.symbol);
  const [x, y] = proj.at(wp.x, wp.y);
  if (!place) return { dx: 0, dy: 0, r: 4 };
  return { dx: place.x - x, dy: place.y - y, r: radiusOf(place.wp.type) * glyphScale(proj.k) };
}

function smooth(points) {
  const last = points.length - 1;
  return points.map((p, i) => {
    const k = Math.min(10, i, last - i);
    const near = points.slice(i - k, i + k + 1);
    return [0, 1].map((axis) => near.reduce((sum, q) => sum + q[axis], 0) / near.length);
  });
}

function course(proj, places, route) {
  const [a, b] = [end(proj, places, route.from), end(proj, places, route.to)];
  const raw = flight(proj, route.from, route.to, 0, 1, PARTS).map(([x, y], i, all) => {
    const t = i / (all.length - 1);
    const [px, py] = [x + (1 - t) * a.dx + t * b.dx, y + (1 - t) * a.dy + t * b.dy];
    const d = Math.hypot(px - proj.cx, py - proj.cy);
    const out = d > 0 && d < STAR && i > 0 && i < all.length - 1 ? STAR / d : 1;
    return [proj.cx + (px - proj.cx) * out, proj.cy + (py - proj.cy) * out];
  });
  const points = smooth(smooth(raw));
  const lengths = [0];
  for (let i = 1; i < points.length; i += 1) {
    lengths.push(lengths[i - 1] + Math.hypot(points[i][0] - points[i - 1][0], points[i][1] - points[i - 1][1]));
  }
  const total = lengths[lengths.length - 1];
  const [lo, hi] = [a.r + 5, total - b.r - 5];
  const short = lo >= hi; // a hop between bodies that share a place: no room between their glyphs
  return { points, lengths, short, lo: short ? total / 2 : lo, hi: short ? total / 2 : hi };
}

/** The point at arc length `s`, the direction there (degrees) and the index of the segment's start. */
export function along({ points, lengths }, s) {
  let i = 0;
  while (i < points.length - 2 && lengths[i + 1] < s) i += 1;
  const [p, q] = [points[i], points[i + 1]];
  const f = Math.min(1, Math.max(0, (s - lengths[i]) / (lengths[i + 1] - lengths[i] || 1)));
  return { i, x: p[0] + (q[0] - p[0]) * f, y: p[1] + (q[1] - p[1]) * f,
    angle: (Math.atan2(q[1] - p[1], q[0] - p[0]) * 180) / Math.PI };
}

/** Where a ship is at time share `share`: on its course, never on the face of either end's glyph. */
export function shipAt(leg, share) {
  const at = share * (leg.points.length - 1);
  const i = Math.min(leg.points.length - 2, Math.floor(at));
  const s = leg.lengths[i] + (leg.lengths[i + 1] - leg.lengths[i]) * (at - i);
  const clamped = Math.min(leg.hi, Math.max(leg.lo, s));
  const p = along(leg, clamped);
  if (!leg.short) return { s: clamped, ...p };
  const turn = (p.angle * Math.PI) / 180; // step off the line, clear of both glyphs
  return { ...p, s: clamped, x: p.x - Math.sin(turn) * 11, y: p.y + Math.cos(turn) * 11 };
}

/** The course between two arc lengths as points. */
export function stretch(leg, from, to) {
  const [a, b] = [along(leg, from), along(leg, to)];
  return [[a.x, a.y], ...leg.points.slice(a.i + 1, b.i + 1), [b.x, b.y]];
}

export function courses(ships, proj, places) {
  return new Map(ships.filter((s) => s.route).map((s) => [s.symbol, course(proj, places, s.route)]));
}
