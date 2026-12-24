// The Fleet page: where each ship is, what it does, and what can be done with it.
import { html, useState } from '../lib.js';
import { useNow } from '../clock.js';
import { Button } from '../parts/Button.js';
import { Empty } from '../parts/Empty.js';
import { ErrorNote } from '../parts/ErrorNote.js';
import { PageHead, Split } from '../parts/Page.js';
import { Table } from '../parts/Table.js';
import { go, href } from '../router.js';
import { FleetBar, STATES } from './fleet/Bar.js';
import { BuyPane } from './fleet/BuyPane.js';
import { columns } from './fleet/columns.js';
import { useFleet } from './fleet/data.js';
import { grouping, matches } from './fleet/grouping.js';
import { OrderLine } from './fleet/Orders.js';
import { ShipPane } from './fleet/ShipPane.js';
import { Toolbar } from './fleet/Toolbar.js';

export default function Fleet({ route }) {
  const fleet = useFleet();
  const now = useNow(1000);
  const [search, setSearch] = useState('');
  const [picked, setPicked] = useState(new Set());
  const { group = 'operation', state = null, buy } = route.query;
  const query = { group: route.query.group, state: route.query.state };
  const set = (change) => go(href('fleet', route.id, { ...query, buy, ...change }), { replace: true });
  const all = fleet.ships.data;
  const rows = all && all.filter((s) => (!STATES.includes(state) || s.state === state) && matches(s, search, fleet));
  const narrow = !!(route.id || buy);
  const { groupBy, groupLabel, order } = grouping(group, fleet);
  const sorted = rows && order(rows);
  const picks = new Set((all || []).filter((s) => picked.has(s.symbol) && (s.state === 'idle' || s.state === 'held'))
    .map((s) => s.symbol));
  const open = (e) => {
    if (e.target.closest('a, button, input, label')) return;
    const link = e.target.closest('tr')?.querySelector('a.row-link');
    if (link) go(link.getAttribute('href'));
  };
  const close = href('fleet', null, query);
  const pane = buy ? html`<${BuyPane} key=${buy} closeHref=${close} fleet=${fleet}
      type=${buy.startsWith('SHIP_') ? buy : null} />`
    : route.id ? html`<${ShipPane} key=${route.id} symbol=${route.id} fleet=${fleet} closeHref=${close} />` : null;
  return html`<div class="page fleet-page" data-page="fleet">
    <${PageHead} title="Fleet" sub=${all && `${all.length} ship${all.length === 1 ? '' : 's'}`}>
      <${Button} kind="primary" href=${href('fleet', null, { ...query, buy: 1 })}>Buy ships<//>
    <//>
    ${all && all.length > 0 && html`<${FleetBar} ships=${all} state=${state} onPick=${(s) => set({ state: s })} />`}
    <${OrderLine} query=${query} />
    <${ErrorNote} error=${fleet.ships.error} onRetry=${fleet.ships.reload} />
    <${Split} pane=${pane}>
      ${fleet.ships.loading && html`<p class="dim">Reading the fleet…</p>`}
      ${all && all.length > 0 && html`<${Toolbar} search=${search} setSearch=${setSearch} group=${group}
        setGroup=${(g) => set({ group: g === 'operation' ? null : g })} ships=${all} picked=${picks}
        setPicked=${setPicked} />`}
      <div class="fleet-table" data-tour="fleet-list" onClick=${open}>
        <${Table} label="Ships" rows=${sorted} rowKey="symbol" selected=${route.id} groupBy=${groupBy}
          groupLabel=${groupLabel} columns=${columns({ rows: sorted || [], picked: picks, setPicked, narrow, query, grouped: group === 'operation',
            now, byId: fleet.byId, kinds: fleet.kinds, shipData: fleet.shipData })}
          empty=${all && all.length ? html`<${Empty} title="No ship matches" text="Clear the search or the state filter.">
              <${Button} onClick=${() => { setSearch(''); set({ state: null }); }}>Show every ship<//><//>`
            : html`<${Empty} title="No ships yet" text="Ships appear here after HQ's first scan of the fleet." />`} />
      </div>
    <//>
  </div>`;
}
