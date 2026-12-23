// The shipyard board: ship types down, yards across, the cheapest of each type at the right.
import { html } from '../../lib.js';
import { useResource } from '../../store.js';
import { useNow } from '../../clock.js';
import { Empty } from '../../parts/Empty.js';
import { ErrorNote } from '../../parts/ErrorNote.js';
import { yardBoard } from './yardModel.js';
import { YardMatrix } from './yardMatrix.js';
import { YardList } from './yardList.js';

export function Yards({ system, link, waypoint }) {
  const res = useResource(`/systems/${system}/shipyards`, null, { every: 30000 });
  const now = useNow(30000);
  if (res.loading) return html`<p class="muted">Reading shipyards…</p>`;
  if (!res.data) return html`<${ErrorNote} error=${res.error} onRetry=${res.reload} />`;
  if (!res.data.length) {
    return html`<${Empty} title="No shipyard known in ${system}"
      text="Scout the system: its shipyards list their ship types, and prices once a ship has docked there." />`;
  }
  const model = yardBoard(res.data);
  return html`<${ErrorNote} error=${res.error} onRetry=${res.reload} />
    <p class="markets-key"><span>Prices are what a ship costs at that yard</span>
      <span><b>Heavy</b> figure: the cheapest</span><span>"listed": sold there, price not read yet</span></p>
    <div class="markets-wide"><${YardMatrix} ...${model} system=${system} link=${link} waypoint=${waypoint}
      now=${now} /></div>
    <${YardList} ...${model} system=${system} link=${link} />`;
}
