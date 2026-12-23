// What else belongs to it: ship routines, loans, ship orders, and its history.
import { credits, dateTime, shipType, waypoint, words } from '../../../format.js';
import { html } from '../../../lib.js';
import { State } from '../../../parts/State.js';
import { plain, shortShip } from '../words.js';

const EVENTS = { started: 'Started', adopted: 'Found running', paused: 'Paused', resumed: 'Resumed',
  finished: 'Finished' };

function Orders({ orders }) {
  return html`<section class="section"><h2>Ship orders</h2>
    <ul class="list">${orders.flatMap((o, i) => {
      const bought = o.bought || [];
      const yards = Object.entries(o.yards || {}).map(([t, y]) => `${shipType(t)} at ${waypoint(y)}`);
      return [html`<li key=${i}><p>${yards.join(', ') || 'Choosing a shipyard'}</p>
        <p class="dim">${bought.length ? bought.map((b) => `${shortShip(b.symbol)} for ${credits(b.price)}`).join(', ')
          : 'Nothing bought yet'}</p></li>`];
    })}</ul></section>`;
}

function Routines({ children }) {
  const counts = new Map();
  for (const c of children) counts.set(c.status, (counts.get(c.status) || 0) + 1);
  return html`<section class="section"><h2>Ship routines</h2>
    <p class="row">${[...counts].map(([status, n]) => html`<${State} key=${status}
      state=${status.toLowerCase() === 'running' ? 'working' : status.toLowerCase()}
      label=${`${n} ${words(status).toLowerCase()}`} />`)}</p></section>`;
}

export function Extras({ op }) {
  return html`
    ${op.loans?.length > 0 && html`<section class="section"><h2>Borrowed and lent</h2>
      <ul class="list">${op.loans.map((l) => html`<li key=${l.ship}>Ship ${shortShip(l.ship)}${l.borrower === op.id
        ? ' is borrowed' : ' is lent out'}</li>`)}</ul></section>`}
    ${op.orders?.length > 0 && html`<${Orders} orders=${op.orders} />`}
    ${op.children?.length > 0 && html`<${Routines} children=${op.children} />`}
    <section class="section"><h2>History</h2>
      ${!op.history?.length && html`<p class="muted">Nothing recorded yet.</p>`}
      <ol class="ops-timeline">${(op.history || []).slice().reverse().map((h, i) => html`<li key=${i}>
        <time class="dim">${h.at ? dateTime(h.at) : 'Earlier'}</time>
        <span>${EVENTS[h.event] || words(h.event)}${h.event === 'finished' ? `, ${words(h.status).toLowerCase()}` : ''}
          ${h.note && html`<span class="dim"> ${plain(h.note)}</span>`}</span></li>`)}</ol>
    </section>`;
}
