// The ships lying at waypoints, grouped per place: what is drawn and how much room it takes.
import { radiusOf } from './glyphs.js';
import { berth, glyphScale } from './layout.js';
import { inTransit, progress } from './ships.js';

export function berthsOf(ships, places, now, k) {
  const groups = new Map();
  for (const ship of ships) {
    if ((inTransit(ship, now) && progress(ship, now) !== null) || !places.has(ship.waypoint)) continue;
    groups.set(ship.waypoint, [...(groups.get(ship.waypoint) || []), ship]);
  }
  return [...groups].map(([symbol, list]) => {
    const place = places.get(symbol);
    const at = berth(place, radiusOf(place.wp.type) * glyphScale(k));
    const tones = [...new Set(list.map((s) => s.tone))];
    const left = !place.out || place.out[0] < 0; // the count reads away from the body
    return { symbol, ...at, ships: list, tones, left, width: list.length > 1 ? tones.length * 7 + 8 : 4 };
  });
}

export const berthKey = (berths) => berths.map((b) => `${b.symbol}:${b.ships.map((s) => s.symbol + s.tone).join()}`).join('|');
