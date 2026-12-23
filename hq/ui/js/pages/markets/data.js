// The systems known to us, and small helpers the markets views share.
import { useResource } from '../../store.js';
import { system as systemOf, waypoint } from '../../format.js';

export const STALE_AFTER = 30 * 60 * 1000;
export const isStale = (at, now) => !at || now - Date.parse(at) > STALE_AFTER;

/** 'B7' inside `system`, 'ZQ7·B7' outside it. */
export const place = (symbol, system) => (systemOf(symbol) === system ? waypoint(symbol)
  : `${systemOf(symbol).split('-')[1]}·${waypoint(symbol)}`);

export function useSystems() {
  const agent = useResource('/agent');
  const ships = useResource('/fleet/ships', null, { every: 30000 });
  const fuel = useResource('/markets', { good: 'FUEL' }, { every: 60000 });
  const home = agent.data ? systemOf(agent.data.agent.headquarters) : null;
  const all = new Set([
    ...(home ? [home] : []),
    ...(ships.data || []).map((s) => s.location?.system).filter(Boolean),
    ...(fuel.data || []).map((m) => systemOf(m.symbol)),
  ]);
  const systems = [...all].sort();
  const loading = agent.loading || fuel.loading || ships.loading;
  const reload = () => { agent.reload(); ships.reload(); fuel.reload(); };
  return { systems, home: home || systems[0] || null, loading, reload, error: fuel.error };
}
