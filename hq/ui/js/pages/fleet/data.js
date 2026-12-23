// The Fleet page's data: ships, operation titles and the routes of ships in transit.
import { toMs } from '../../format.js';
import { useMemo } from '../../lib.js';
import { useResource } from '../../store.js';
import { byShip } from '../operations/words.js';

export function useFleet() {
  const on = (e) => e.type.startsWith('dispatcher.') || e.type.startsWith('operation.');
  const ships = useResource('/fleet/ships', null, { every: 10000, on });
  const ops = useResource('/operations', null, { every: 30000, on });
  const kinds = useResource('/operations/kinds', { include: 'internal' });
  const leases = useResource('/leases', null, { every: 10000 });
  const byId = useMemo(() => new Map((ops.data || []).map((o) => [o.id, o])), [ops.data]);
  const shipData = useMemo(() => new Map((leases.data || []).filter((l) => l.ship && l.ship_data)
    .map((l) => [l.ship, l.ship_data])), [leases.data]);
  const merged = useMemo(() => ships.data && ships.data.map((s) => fresh(s, shipData.get(s.symbol)))
    .sort((a, b) => byShip(a.symbol, b.symbol)), [ships.data, shipData]);
  return { ships: { ...ships, data: merged }, ops: ops.data, kinds: kinds.data, byId, shipData };
}

/** The last fleet scan lags the ship cache (/leases): take fuel, cargo and flight from the cache where it has them. */
function fresh(ship, data) {
  if (!data?.nav) return ship;
  const { nav, fuel, cargo } = data;
  return { ...ship, fuel: fuel || ship.fuel, cargo: cargo || ship.cargo,
    nav: { status: nav.status, arrival: nav.route?.arrival || ship.nav.arrival },
    location: { system: nav.systemSymbol, waypoint: nav.waypointSymbol } };
}

/** The flight a ship is on now: its arrival, and with a route from /leases its origin and progress. */
export function transit(ship, data, now) {
  if (ship.nav.status !== 'IN_TRANSIT' || !ship.nav.arrival || toMs(ship.nav.arrival) <= now) return null;
  const route = data?.nav?.route;
  const known = route && route.destination.symbol === ship.location.waypoint && toMs(route.arrival) > now;
  const arrival = toMs(ship.nav.arrival);
  if (!known) return { arrival };
  const departed = toMs(route.departureTime);
  return { arrival, departed, from: route.origin.symbol, mode: data.nav.flightMode,
    done: Math.min(1, Math.max(0, (now - departed) / (toMs(route.arrival) - departed))) };
}

export const free = (ship) => ship.state === 'idle' || ship.state === 'held';
