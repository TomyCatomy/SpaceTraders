// What moves across the chart now, as weighted points: a label would rather not sit on them.
import { serverNow } from '../../clock.js';
import { shipAt, stretch } from './legs.js';
import { inTransit, progress } from './ships.js';

export function crowding(ships, legs) {
  const now = serverNow();
  const points = [];
  for (const ship of ships) {
    const leg = legs.get(ship.symbol);
    if (!leg || !inTransit(ship, now) || progress(ship, now) === null) continue;
    const { x, y } = shipAt(leg, progress(ship, now));
    points.push([x, y, 6]);
    const line = stretch(leg, leg.lo, leg.hi);
    for (let i = 1; i < line.length; i += 1) {
      const [[a, b], [c, d]] = [line[i - 1], line[i]];
      const n = Math.ceil(Math.hypot(c - a, d - b) / 6);
      for (let j = 0; j < n; j += 1) points.push([a + ((c - a) * j) / n, b + ((d - b) * j) / n, 1]);
    }
  }
  return points;
}
