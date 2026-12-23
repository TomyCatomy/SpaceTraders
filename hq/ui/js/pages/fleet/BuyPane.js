// Buy ships: the type and cheapest yard, how many, the price limits and where each one goes.
import { send } from '../../api.js';
import { credits, shipType, waypoint } from '../../format.js';
import { html, useState } from '../../lib.js';
import { ConfirmButton } from '../../parts/ConfirmButton.js';
import { Empty } from '../../parts/Empty.js';
import { ErrorNote } from '../../parts/ErrorNote.js';
import { NumberField, SelectField } from '../../parts/Fields.js';
import { Pane } from '../../parts/Pane.js';
import { useResource } from '../../store.js';
import { OrderList, useOrders } from './Orders.js';
import { useReceivers, ReceiverFields, thenOf } from './Receiver.js';
import { friendly } from '../operations/words.js';

export function BuyPane({ closeHref, fleet, type }) {
  const prices = useResource('/prospects/ships', null, { every: 30000 });
  const agent = useResource('/agent', null, { every: 10000 });
  const [form, setForm] = useState({ type, count: 1, max: null, reserve: 0, to: 'hold' });
  const [error, setError] = useState(null);
  const set = (key) => (value) => { setForm((f) => ({ ...f, [key]: value })); setError(null); };
  const receivers = useReceivers(fleet);
  const waiting = !!useOrders().data?.length;
  const types = prices.data?.ship_types || [];
  const chosen = types.find((t) => t.ship_type === form.type) || types[0];
  const price = chosen?.cheapest?.price;
  const count = Math.max(1, form.count || 1);
  const cost = price ? price * count : null;
  const then = thenOf(form, receivers);
  const credit = agent.data?.credits;
  const name = chosen ? `${count} ${shipType(chosen.ship_type).toLowerCase()}${count === 1 ? '' : 's'}` : '';
  async function buy() {
    setError(null);
    try {
      await send('POST', '/ships/buy', { ship_type: chosen.ship_type, count, max_price: form.max,
        credit_reserve: form.reserve || 0, then });
    } catch (e) {
      setError(e);
      throw e;
    }
  }
  return html`<${Pane} title="Buy ships" closeHref=${closeHref}>
    <${ErrorNote} error=${prices.error} onRetry=${prices.reload} />
    ${prices.data && !types.length && html`<${Empty} title="No ship prices yet"
      text="A shipyard's prices are read once one of your ships has docked there." />`}
    ${type && form.type === type && prices.data && types.length > 0 && !types.some((t) => t.ship_type === type)
      && html`<p class="muted">No known shipyard sells a ${shipType(type).toLowerCase()}.</p>`}
    ${chosen && html`<div class="stack fleet-buy">
      <${SelectField} label="Ship type" value=${chosen.ship_type} onInput=${set('type')}
        options=${types.map((t) => ({ value: t.ship_type,
          label: `${shipType(t.ship_type)}, ${credits(t.cheapest?.price)} at ${waypoint(t.cheapest?.shipyard)}` }))} />
      <div class="fleet-buy-row">
        <${NumberField} label="How many" value=${form.count} onInput=${set('count')} min="1" step="1" />
        <${NumberField} label="Highest price per ship" value=${form.max} onInput=${set('max')} placeholder="No limit" />
        <${NumberField} label="Keep in credits" value=${form.reserve} onInput=${set('reserve')} min="0" />
      </div>
      <${ReceiverFields} form=${form} set=${set} receivers=${receivers} />
      <div class="fleet-cost">
        <p class="dim">About, at ${waypoint(chosen.cheapest?.shipyard)}</p>
        <p class="fleet-cost-figure">${credits(cost)}</p>
        ${credit != null && cost != null && html`<p class="dim">You have ${credits(credit)};
          ${cost > credit - (form.reserve || 0) ? ' not enough for all of them.' : ` ${credits(credit - cost)} after.`}</p>`}
      </div>
      <${ErrorNote} error=${friendly(error)} onDone=${() => setError(null)} />
      ${waiting && html`<p class="muted">One ship order runs at a time. This one can start when the order below is done.</p>`}
      <div><${ConfirmButton} kind="primary" label=${`Buy ${name}`} confirm=${`Spend about ${credits(cost)}`}
        onConfirm=${buy} done="Ship order placed" disabled=${then === undefined || waiting} /></div>
    </div>`}
    <${OrderList} />
  <//>`;
}
