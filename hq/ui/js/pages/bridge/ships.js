// The ships as the Bridge draws them: the fleet view merged with the routes and cooldowns the leases carry.
import { toMs } from '../../format.js';

export const shortName = (symbol) => symbol.slice(symbol.lastIndexOf('-') + 1);

/** The flight the fleet view and the ship's cached data tell of. The cache is written after every action, the
 * fleet view at the dispatcher's last scan: the later arrival is the current leg. */
function leg(ship, data) {
  const scanned = ship.nav.status === 'IN_TRANSIT' && ship.nav.arrival ? toMs(ship.nav.arrival) : null;
  const r = data?.nav?.route;
  const arrival = r && data.nav.status === 'IN_TRANSIT' ? toMs(r.arrival) : null;
  if (arrival === null || arrival < (scanned ?? 0)) return { arrival: scanned, route: null, waypoint: ship.location.waypoint };
  const route = { depart: toMs(r.departureTime), from: r.origin, to: r.destination };
  return { arrival, route, waypoint: r.destination.symbol };
}

export function shipModels(fleet, leases, operations) {
  const cached = new Map((leases || []).filter((l) => l.ship && l.ship_data).map((l) => [l.ship, l.ship_data]));
  const titles = new Map((operations || []).map((o) => [o.id, o.title]));
  return (fleet || []).map((s) => {
    const data = cached.get(s.symbol);
    const cooldown = data?.cooldown?.expiration;
    return {
      ...s, ...leg(s, data), short: shortName(s.symbol), system: s.location.system,
      tone: s.state === 'idle' && s.job_failures ? 'alert' : s.state, // working | incoming | held | idle | alert
      title: titles.get(s.operation_id) || null, cooldownUntil: cooldown ? toMs(cooldown) : null,
    };
  });
}

export const inTransit = (ship, now) => ship.arrival !== null && ship.arrival > now;

/** The share of the trip flown, 0..1; null when the start is not known. */
export function progress(ship, now) {
  const r = ship.route;
  if (!r || !(ship.arrival > r.depart)) return null;
  return Math.min(1, Math.max(0, (now - r.depart) / (ship.arrival - r.depart)));
}

export function systemsOf(ships) {
  const counts = new Map();
  for (const s of ships) counts.set(s.system, (counts.get(s.system) || 0) + 1);
  return [...counts].map(([symbol, count]) => ({ symbol, count }))
    .sort((a, b) => b.count - a.count || a.symbol.localeCompare(b.symbol));
}
