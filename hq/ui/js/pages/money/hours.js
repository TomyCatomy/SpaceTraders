// The ledger's hourly sums as a gapless run of buckets for the chart.
import { toMs } from '../../format.js';

export const HOUR = 3600e3;

/** One entry per hour of the window, oldest first, hours without movements as zeros; the last is still running. */
export function hourly(rows, hours, now) {
  const found = new Map((rows || []).map((r) => [toMs(r.keys.hour), r]));
  const last = Math.floor(now / HOUR) * HOUR;
  return Array.from({ length: hours }, (_, i) => {
    const at = last - (hours - 1 - i) * HOUR;
    const r = found.get(at);
    return { at, hours: 1, income: r?.income || 0, spending: r?.spending || 0, net: r?.net || 0, count: r?.count || 0 };
  });
}

/** Neighbouring hours joined `size` at a time (counted back from the newest); sums stay sums. */
export function joined(buckets, size) {
  if (size <= 1) return buckets;
  const out = [];
  for (let end = buckets.length; end > 0; end -= size) {
    const part = buckets.slice(Math.max(0, end - size), end);
    out.unshift(part.reduce((a, b) => ({ ...a, hours: a.hours + b.hours, income: a.income + b.income,
      spending: a.spending + b.spending, net: a.net + b.net, count: a.count + b.count })));
  }
  return out;
}

export function running(buckets) {
  let total = 0;
  return buckets.map((b) => [new Date(b.at + HOUR), (total += b.net)]);
}
