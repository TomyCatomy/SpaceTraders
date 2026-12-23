// Our ships at a waypoint.
import { html } from '../../lib.js';
import { useResource } from '../../store.js';
import { State } from '../../parts/State.js';
import { href } from '../../router.js';

export function ShipsHere({ waypoint }) {
  const { data } = useResource('/fleet/ships', null, { every: 30000 });
  if (!data) return null;
  const here = data.filter((s) => s.location?.waypoint === waypoint && s.nav?.status !== 'IN_TRANSIT');
  return html`<section class="section"><h3>Our ships here</h3>
    ${!here.length ? html`<p class="muted">None.</p>` : html`<p class="markets-here">${here.map((s) => html`<a
      key=${s.symbol} href=${href('fleet', s.symbol)}><${State} state=${s.state} label=${s.symbol} /></a>`)}</p>`}
  </section>`;
}
