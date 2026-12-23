// One waypoint: its market's goods, its shipyard and our ships there.
import { html } from '../../lib.js';
import { useResource } from '../../store.js';
import { useNow } from '../../clock.js';
import { ago } from '../../format.js';
import { Pane } from '../../parts/Pane.js';
import { ErrorNote } from '../../parts/ErrorNote.js';
import { isStale } from './data.js';
import { MarketGoods } from './marketGoods.js';
import { YardShips } from './yardShips.js';
import { ShipsHere } from './shipsHere.js';

export function WaypointPane({ waypoint, closeHref, link }) {
  const market = useResource(`/markets/${encodeURIComponent(waypoint)}`, null, { every: 30000 });
  const system = waypoint.split('-').slice(0, 2).join('-');
  // The system's list, not /shipyards/{waypoint}: most markets have no yard, and that would be a 404 each time.
  const yards = useResource(`/systems/${encodeURIComponent(system)}/shipyards`, null, { every: 30000 });
  const yard = yards.data?.find((y) => y.symbol === waypoint);
  const now = useNow(30000);
  const at = market.data?.prices_at;
  const gone = market.error?.status === 404; // no market here
  const failed = market.error && !gone;
  const sub = market.loading ? 'Reading…' : !market.data ? (failed ? 'Could not be read' : 'Market not read')
    : !at ? 'Goods listed, no prices yet' : `Prices ${isStale(at, now) ? 'are old, ' : ''}read ${ago(at, now)}`;
  return html`<${Pane} title=${waypoint} sub=${sub} closeHref=${closeHref}>
    ${!gone && html`<${ErrorNote} error=${market.error} onRetry=${market.reload} />`}
    ${gone && yards.data && !yard && html`<p class="muted">Nothing has been read here yet.</p>`}
    <${ShipsHere} waypoint=${waypoint} />
    ${market.data && html`<${MarketGoods} view=${market.data} link=${link} />`}
    ${yard && html`<${YardShips} view=${yard} />`}
    ${yards.error?.message !== market.error?.message && html`<${ErrorNote} error=${yards.error} onRetry=${yards.reload} />`}
  <//>`;
}
