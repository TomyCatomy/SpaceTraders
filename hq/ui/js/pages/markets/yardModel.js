// From a system's shipyards to rows of ship types with their price at each yard.
import { shipType, waypoint } from '../../format.js';

export function yardBoard(views) {
  const yards = [...views].sort((a, b) => waypoint(a.symbol).localeCompare(waypoint(b.symbol), 'en',
    { numeric: true }));
  const types = new Map();
  for (const view of yards) {
    const priced = new Map((view.shipyard.ships || []).map((s) => [s.type, s]));
    for (const { type } of view.shipyard.shipTypes) {
      if (!types.has(type)) types.set(type, new Map());
      types.get(type).set(view.symbol, { price: priced.get(type)?.purchasePrice ?? null, at: view.prices_at });
    }
  }
  const rows = [...types].map(([type, cells]) => {
    const offers = [...cells].filter(([, c]) => c.price != null).map(([yard, c]) => ({ yard, ...c }))
      .sort((a, b) => a.price - b.price);
    return { type, name: shipType(type), cells, offers, cheapest: offers[0] || null };
  }).sort((a, b) => (a.cheapest?.price ?? Infinity) - (b.cheapest?.price ?? Infinity));
  return { yards, rows };
}
