// What the Bridge reads: the fleet, the overview and the operations; per system the chart's waypoints.
import { useMemo } from '../../lib.js';
import { useResource } from '../../store.js';
import { shipModels, systemsOf } from './ships.js';

const MOVES = ['actor.started', 'actor.finished', 'actor.updated', 'actor.paused', 'actor.resumed', 'dispatcher.*'];
const step = (e) => e.type === 'actor.step' || MOVES.some((t) => e.type === t || e.type.startsWith('dispatcher.'));

export function useBridge() {
  const fleet = useResource('/fleet/ships', null, { every: 5000, on: step });
  const leases = useResource('/leases', null, { every: 5000, on: step });
  const operations = useResource('/operations', null, { every: 10000, on: MOVES });
  const overview = useResource('/overview', null, { every: 15000, on: MOVES });
  const ships = useMemo(() => shipModels(fleet.data, leases.data, operations.data),
    [fleet.data, leases.data, operations.data]);
  const systems = useMemo(() => systemsOf(ships), [ships]);
  return { fleet, operations, overview, ships, systems };
}

export function useSystem(system) {
  const base = system ? `/systems/${system}` : null;
  const slow = { every: 60000, on: 'actor.finished' };
  const waypoints = useResource(base && `${base}/waypoints`, null, slow);
  const markets = useResource(base && `${base}/markets`, null, slow);
  const gate = useResource(base && `${base}/jump-gate`, null, slow);
  return { waypoints, markets, gate };
}
