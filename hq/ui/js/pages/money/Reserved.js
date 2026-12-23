// The budget's claims in rank order: what each needs, how much it holds and why it waits.
import { credits } from '../../format.js';
import { html } from '../../lib.js';
import { ErrorNote } from '../../parts/ErrorNote.js';
import { href } from '../../router.js';
import { useResource } from '../../store.js';
import { plain, useOperations } from './text.js';

const WHAT = { TRADE: 'Trade round', CONTRACT: 'Contract goods', SHIP: 'Ship purchase', PURCHASE: 'Ship purchase',
  SHIPS: 'Ship purchase', GATE: 'Jump gate materials' };

function Claim({ c, op }) {
  const share = c.need > 0 ? Math.min(1, c.reserved / c.need) : 1;
  const what = plain(c.reason).replace(/^Trade /, '') || WHAT[c.kind] || 'Claim';
  return html`<li>
    <span class="money-rank">${c.rank ?? ''}</span>
    <div class="money-claim">
      <p><b>${WHAT[c.kind] || plain(c.kind)}</b> <span class="muted">${what}</span></p>
      ${op && html`<p class="dim"><a href=${href('operations', op.id)}>${op.title}</a></p>`}
      ${c.waiting && html`<p class="money-waiting"><svg width="10" height="10" aria-hidden="true" class="mark tone-held">
        <rect width="10" height="10" /></svg> Waiting: ${plain(c.waiting)}</p>`}
    </div>
    <div class="money-held">
      <p><b>${credits(c.reserved)}</b> <span class="muted">of ${credits(c.need)}</span></p>
      <div class="money-meter" role="meter" aria-valuemin="0" aria-valuemax=${c.need} aria-valuenow=${c.reserved}
        aria-label="Reserved of need"><i style=${`width:${share * 100}%`}></i></div>
    </div>
  </li>`;
}

export function Reserved() {
  const { data, error, loading, reload } = useResource('/budget', null, { every: 15000 });
  const { byId } = useOperations();
  return html`<section class="section money-reserved">
    <div class="money-bar"><h2>Reserved credits ${data && html`<span class="money-total">${credits(data.reserved)}</span>`}
    </h2></div>
    <${ErrorNote} error=${error} onRetry=${reload} />
    ${loading && html`<p class="muted">Reading the budget.</p>`}
    ${data && !data.claims.length && html`<p class="chart-empty">Nothing is reserved. Trade rounds, contracts, ship
      purchases and the gate hold credits here while they need them.</p>`}
    ${data?.claims.length > 0 && html`<ol class="money-claims ${data.claims.some((c) => c.rank != null) ? '' : 'unranked'}">
      ${data.claims.map((c) => html`<${Claim} key=${c.key} c=${c} op=${byId.get(c.owner)} />`)}</ol>
      <p class="hint">${data.claims.some((c) => c.rank != null) ? 'Numbers are the order in which claims are served. '
        + 'Trade rounds hold their working cash outside that order.'
        : 'Only trade rounds hold credits. Contracts, ship purchases and the gate would be listed here in the order served.'}
      </p>`}
  </section>`;
}
