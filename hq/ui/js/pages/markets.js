// Markets: the price board and shipyard board of a system, with a pane for one good or one waypoint.
import { html } from '../lib.js';
import { Split } from '../parts/Page.js';
import { Empty } from '../parts/Empty.js';
import { ErrorNote } from '../parts/ErrorNote.js';
import { href } from '../router.js';
import { useSystems } from './markets/data.js';
import { Head } from './markets/head.js';
import { Prices } from './markets/prices.js';
import { Yards } from './markets/yards.js';
import { GoodPane } from './markets/goodPane.js';
import { WaypointPane } from './markets/waypointPane.js';

export default function Markets({ route }) {
  const { systems, home, error, loading, reload } = useSystems();
  const view = route.query.view === 'shipyards' ? 'shipyards' : 'prices';
  const system = route.query.system || (route.id ? route.id.split('-').slice(0, 2).join('-') : home);
  const keep = { system: route.query.system, view: route.query.view };
  const link = (id, extra) => href('markets', id, { ...keep, ...extra });
  const close = link(null);
  const pane = route.id
    ? html`<${WaypointPane} key=${route.id} waypoint=${route.id} closeHref=${close} link=${link} />`
    : route.query.good && html`<${GoodPane} key=${route.query.good} good=${route.query.good} system=${system}
        closeHref=${close} link=${link} />`;
  const Board = view === 'shipyards' ? Yards : Prices;
  return html`<div class="page markets" data-tour="markets-page">
    <${Split} pane=${pane}>
      <${Head} systems=${systems} system=${system} view=${view} />
      ${error && !systems.length ? html`<${ErrorNote} error=${error} onRetry=${reload} />`
        : !system ? (loading ? html`<p class="muted">Reading markets…</p>`
          : html`<${Empty} title="No markets known yet"
              text="A ship at a market reads its prices. Scout a system to fill this board." />`)
        : html`<${Board} key=${system} system=${system} link=${link} good=${route.query.good}
            waypoint=${route.id} />`}
    <//>
  </div>`;
}
