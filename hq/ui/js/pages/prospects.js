// Prospects: what would earn most, how each estimate is made, and how past ones turned out.
import { html, useState } from '../lib.js';
import { Split } from '../parts/Page.js';
import { href } from '../router.js';
import { Head } from './prospects/head.js';
import { useProspects } from './prospects/data.js';
import { Ranked } from './prospects/list.js';
import { ShipPrices } from './prospects/ships.js';
import { Outcomes } from './prospects/outcomes.js';
import { DetailPane } from './prospects/pane.js';

export default function Prospects({ route }) {
  const tab = route.query.tab || 'all';
  const { system, ship } = route.query;
  const data = useProspects(tab, system, ship);
  const keep = { tab: route.query.tab, system, ship };
  const link = (id) => href('prospects', id, keep);
  const item = route.id && data.items?.find((i) => i.key === route.id);
  const pane = route.id && tab !== 'past' && html`<${DetailPane} key=${route.id} item=${item} data=${data}
    ship=${ship} closeHref=${link(null)} />`;
  const body = tab === 'past' ? html`<${Outcomes} />`
    : tab === 'ships' ? html`<${ShipPrices} data=${data} link=${link} selected=${route.id} />`
    : html`<${Ranked} data=${data} tab=${tab} ship=${ship} link=${link} selected=${route.id} />`;
  return html`<div class="page prospects" data-tour="prospects-page"><${Split} pane=${pane}>
    <${Head} tab=${tab} system=${system} ship=${ship} />
    ${body}
  <//></div>`;
}
