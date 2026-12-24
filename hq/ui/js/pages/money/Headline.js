// Credits as the hero figure, the rate of earning, and how much of the money is spoken for.
import { credits, rate } from '../../format.js';
import { html } from '../../lib.js';
import { Figure } from '../../parts/Figure.js';
import { useResource } from '../../store.js';

export function Headline() {
  const agent = useResource('/agent', null, { every: 15000, on: 'actor.finished' }).data?.agent;
  const over = useResource('/overview', null, { every: 15000 }).data;
  const budget = useResource('/budget', null, { every: 15000 }).data;
  const cash = agent?.credits ?? budget?.credits ?? over?.credits;
  const share = budget?.credits ? Math.min(100, (100 * budget.reserved) / budget.credits) : 0;
  return html`<section class="money-head" data-tour="money-head" aria-label="Balance">
    <div class="money-hero"><${Figure} big label="Credits" value=${credits(cash)} /></div>
    <div class="figures">
      <${Figure} label="Net per hour, last hour" value=${rate(over?.net_per_hour.last_hour)} />
      <${Figure} label="Net per hour, last 24 hours" value=${rate(over?.net_per_hour.last_24h)} />
      <${Figure} label="Free to spend" value=${credits(budget?.free)} />
      <${Figure} label="Reserved" value=${credits(budget?.reserved)} />
    </div>
    ${budget?.credits != null && html`<div class="money-split" role="img"
      aria-label=${`${share.toFixed(1)}% of the credits are reserved`}>
      <i style=${`width:${share}%`}></i></div>
      <p class="hint">${share < 0.05 ? 'Nothing is reserved.' : `${share < 1 ? 'Under 1' : Math.round(share)}% of
        the credits are reserved (the bright part of the line).`}</p>`}
  </section>`;
}
