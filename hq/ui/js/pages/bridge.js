// The Bridge page (docs/design/ui.md): star chart, attention and operations, the horizon.
import { html, useCallback, useState } from '../lib.js';
import { go, href } from '../router.js';
import { Chart } from './bridge/Chart.js';
import { useBridge } from './bridge/data.js';
import { Horizon } from './bridge/Horizon.js';
import { Rail } from './bridge/Rail.js';

export default function Bridge({ route }) {
  const data = useBridge();
  const [hover, setHover] = useState(null); // {ship} | {at} | {ships: [..]}
  const sel = { ship: route.query.ship || null, at: route.query.at || null };
  const picked = sel.ship ? data.ships.find((s) => s.symbol === sel.ship) : null;
  const wanted = route.query.sys || picked?.system || sel.at?.split('-').slice(0, 2).join('-');
  const system = data.systems.some((s) => s.symbol === wanted) ? wanted : data.systems[0]?.symbol ?? null;

  const select = useCallback((next) => {
    const sys = next?.sys ?? (next?.ship || next?.at ? undefined : system);
    go(href('bridge', null, { ship: next?.ship, at: next?.at, sys: next?.ship ? undefined : sys }), { replace: true });
  }, [system]);

  return html`<div class="page bridge" data-page="bridge">
    <h1 class="bridge-title">Bridge</h1>
    <${Chart} data=${data} system=${system} sel=${sel} hover=${hover} onHover=${setHover} onSelect=${select} />
    <${Horizon} data=${data} system=${system} sel=${sel} hover=${hover} onHover=${setHover} onSelect=${select} />
    <${Rail} data=${data} onHover=${setHover} />
  </div>`;
}
