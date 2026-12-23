// One ship: its state and job, flight, tanks and hold, money and what can be done with it.
import { useNow } from '../../clock.js';
import { time, words } from '../../format.js';
import { html } from '../../lib.js';
import { Button } from '../../parts/Button.js';
import { Empty } from '../../parts/Empty.js';
import { FixButtons } from '../../parts/FixButtons.js';
import { Pane } from '../../parts/Pane.js';
import { State } from '../../parts/State.js';
import { plain, shipWords, shortShip } from '../operations/words.js';
import { Doing } from './columns.js';
import { free } from './data.js';
import { Flight, Hold } from './ShipHold.js';
import { ShipMoney } from './ShipMoney.js';

function Outcome({ ship, now }) {
  const waiting = ship.eligible_at && Date.parse(ship.eligible_at) > now;
  const last = ship.last_outcome || ship.previous_outcome;
  if (!last && !waiting) return null;
  return html`<div class="fleet-outcome">
    ${waiting && html`<p><b>Backing off</b> after ${ship.job_failures} failed job${ship.job_failures === 1 ? '' : 's'};
      a new job can start at ${time(ship.eligible_at, true)}.</p>`}
    ${last && html`<p><span class="dim">${ship.last_outcome ? 'Last job' : 'An earlier job'}: </span>${plain(last)}</p>`}
  </div>`;
}

export function ShipPane({ symbol, fleet, closeHref }) {
  const now = useNow(1000);
  const ship = fleet.ships.data?.find((s) => s.symbol === symbol);
  if (!ship) {
    return html`<${Pane} title=${shortShip(symbol)} closeHref=${closeHref}>
      ${fleet.ships.data && html`<${Empty} title="No such ship" text=${`${symbol} is not in the last fleet scan.`} />`}
    <//>`;
  }
  const { frame, role } = shipWords(ship);
  const data = fleet.shipData.get(symbol);
  const actions = ship.actions.map((a) => ({ ...a, label: words(a.label.replace(/ it$/, ' ship')) }));
  return html`<${Pane} title=${symbol} sub=${`${frame} · ${role.toLowerCase()}`} closeHref=${closeHref}>
    <div class="fleet-now">
      <${State} state=${ship.state} />
      <span><${Doing} ship=${ship} byId=${fleet.byId} kinds=${fleet.kinds} /></span>
    </div>
    <${Outcome} ship=${ship} now=${now} />
    <div class="row fleet-actions">
      <${FixButtons} fix=${actions} small=${false} />
      ${free(ship) && html`<${Button} href=${`#/operations?start=1&ships=${symbol}`}>Start an operation with it<//>`}
    </div>
    <${Flight} ship=${ship} data=${data} now=${now} />
    <${Hold} ship=${ship} data=${data} />
    <${ShipMoney} symbol=${symbol} />
  <//>`;
}
