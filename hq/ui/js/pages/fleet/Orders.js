// Ship orders that are running: what is being bought, where, and how far they are.
import { credits, shipType, waypoint, words } from '../../format.js';
import { html } from '../../lib.js';
import { href } from '../../router.js';
import { useResource } from '../../store.js';
import { plain } from '../operations/words.js';

export const useOrders = () => useResource('/ships/orders', null,
  { every: 10000, on: (e) => e.type.startsWith('dispatcher.') });

export const orderText = (order) => Object.entries(order.order)
  .map(([type, n]) => `${n} ${shipType(type).toLowerCase()}${n === 1 ? '' : 's'}`).join(', ');

export function orderState(order) {
  if (order.paused) return 'paused';
  if (order.last_error) return plain(order.last_error);
  const skipped = Object.values(order.skipped)[0];
  if (skipped) return plain(skipped);
  return `${order.bought.length} bought, ${credits(order.spent)} spent`;
}

export function OrderLine({ query }) {
  const orders = useOrders();
  if (!orders.data?.length) return null;
  return html`<div class="fleet-orders">
    ${orders.data.map((o) => html`<p key=${o.actor_id}>
      <b>Buying ${orderText(o)}</b>
      <span class="dim">${' '}${Object.values(o.yards).map((y) => `at ${waypoint(y)}`).join(', ')}
        ${' · '}${orderState(o)}</span>
      <a href=${href('fleet', null, { ...query, buy: 1 })}>Orders</a>
    </p>`)}
  </div>`;
}

export function OrderList() {
  const orders = useOrders();
  if (!orders.data?.length) return null;
  return html`<section class="section"><h3>Ship orders running</h3>
    <ul class="list">${orders.data.map((o) => html`<li key=${o.actor_id}>
      <p><b>${orderText(o)}</b> <span class="dim">${words(o.status)}</span></p>
      <p class="dim">${Object.entries(o.yards).map(([t, y]) => `${shipType(t)} at ${waypoint(y)}`).join(', ')
        || 'Choosing a shipyard'} · ${orderState(o)}
        ${o.then?.hold ? ' · will be held' : ''}${o.then?.actor ? ' · will join an operation' : ''}</p>
      ${o.bought.map((b) => html`<p key=${b.symbol} class="dim">
        <a href=${href('fleet', b.symbol)}>${b.symbol}</a> bought for ${credits(b.price)}</p>`)}
    </li>`)}</ul>
  </section>`;
}
