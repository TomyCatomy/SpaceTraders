// LineChart's scales, ticks and paths.
import { dateTime, time, toMs } from '../../format.js';

export const prepare = (series) => series.map((s) => ({
  ...s, points: s.points.map(([at, v]) => [toMs(at), v]).filter(([, v]) => v != null).sort((a, b) => a[0] - b[0]),
}));

export function niceTicks(low, high, count = 4) {
  if (low === high) { low -= Math.abs(low) * 0.05 || 1; high += Math.abs(high) * 0.05 || 1; }
  const rough = (high - low) / count;
  const power = 10 ** Math.floor(Math.log10(rough));
  const step = [1, 2, 2.5, 5, 10].map((m) => m * power).find((s) => s >= rough);
  const ticks = [];
  for (let v = Math.floor(low / step) * step; v < high + step * 0.999; v += step) ticks.push(Number(v.toPrecision(12)));
  return ticks;
}

export const linear = (d0, d1, r0, r1) => (v) => (d1 === d0 ? (r0 + r1) / 2 : r0 + ((v - d0) / (d1 - d0)) * (r1 - r0));

export const timeLabel = (at, span) => (span > 36 * 3600e3 ? dateTime(at).split(',')[0] : time(at, span < 300e3));

export function path(points, x, y, step) {
  return points.map(([at, v], i) => {
    if (!i) return `M${x(at)} ${y(v)}`;
    return step ? `H${x(at)}V${y(v)}` : `L${x(at)} ${y(v)}`;
  }).join('');
}

/** A series' value at time `at`: the last one (step) or the nearest one. */
export function valueAt(points, at, step) {
  if (!points.length) return null;
  if (step) return points.findLast(([t]) => t <= at)?.[1] ?? null;
  return points.reduce((best, p) => (Math.abs(p[0] - at) < Math.abs(best[0] - at) ? p : best))[1];
}
