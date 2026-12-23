// The prospect views a tab needs, as one ranked list of items.
import { useResource } from '../../store.js';
import { extractionItem, tradeItem } from './items.js';

export function useProspects(tab, system, ship) {
  const wants = (name) => tab === 'all' || tab === name;
  const every = 60000;
  const trade = useResource(wants('trade') ? '/prospects/trade' : null,
    { system, ship, rank: ship ? 'first_cycle' : null, limit: 300 }, { every });
  const mine = useResource(wants('extraction') ? '/prospects/extraction' : null, { system, limit: 200 }, { every });
  const ships = useResource(wants('ships') ? '/prospects/ships' : null, { system }, { every });
  const used = [trade, mine, ships].filter((r) => r.data || r.error || r.loading);
  const routes = trade.data?.routes || [];
  // A route between systems with no jump on it cannot be flown (no open gate): leave it out.
  const flyable = routes.filter((r) => !(r.kind === 'inter' && !r.jumps));
  const sites = mine.data?.sites || [];
  const items = [...flyable.map((r) => tradeItem(r, ship)), ...sites.filter((s) => s.value_known).map(extractionItem)]
    .filter((i) => i.rate != null)
    .sort((a, b) => b.rate - a.rate);
  return {
    items, types: ships.data?.ship_types || null, factor: ships.data?.outlier_factor,
    assumptions: trade.data?.assumptions || mine.data?.assumptions,
    unsurveyed: sites.filter((s) => !s.value_known).length, unflyable: routes.length - flyable.length,
    loading: used.some((r) => r.loading), errors: [...new Map(used.filter((r) => r.error).map((r) => [r.error.message, r.error])).values()],
    reload: () => used.forEach((r) => r.reload()),
  };
}
