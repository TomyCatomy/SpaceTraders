// An extraction's sites: who works them, what they yield and who sells it.
import { send } from '../../../api.js';
import { compact, credits, good, waypoint, words } from '../../../format.js';
import { html, useState } from '../../../lib.js';
import { ErrorNote } from '../../../parts/ErrorNote.js';
import { toast } from '../../../parts/Toasts.js';
import { useResource } from '../../../store.js';
import { changes } from '../data.js';
import { friendly } from '../words.js';

const SALE = {
  transport: 'Transports haul and sell', here: 'Sell on the spot', auto: 'Whichever pays more',
  best: 'Each drone flies to the best market (stops mining)',
};

function Site({ id, site }) {
  const [error, setError] = useState(null);
  const change = async (sale) => {
    setError(null);
    try {
      await send('PATCH', `/operations/${id}/sites/${site.waypoint}`, { sale });
      toast(`Selling changed at ${waypoint(site.waypoint)}`);
    } catch (e) {
      setError(e);
    }
  };
  const modes = [...new Set([site.sale, ...(site.available || []).filter((m) => SALE[m])])];
  const held = Object.entries(site.held || {}).filter(([, n]) => n);
  return html`<div class="ops-site">
    <div class="ops-site-head">
      <h3>${waypoint(site.waypoint)} <span class="dim">${site.mode === 'SIPHON' ? 'siphon' : 'mine'}</span></h3>
      <label class="ops-sale"><span class="dim">Selling</span>
        <select value=${site.sale} onChange=${(e) => change(e.target.value)}>
          ${modes.map((m) => html`<option key=${m} value=${m} selected=${m === site.sale}>${SALE[m] || words(m)}</option>`)}
        </select></label>
    </div>
    <dl class="ops-site-figures">
      <div><dt>Extractors</dt><dd>${site.extractors.length}</dd></div>
      <div><dt>Units per hour</dt><dd>${credits(site.units_per_hour)}</dd></div>
      <div><dt>Credits per hour</dt><dd>${compact(site.credits_per_hour)}</dd></div>
      <div><dt>Store</dt><dd>${site.store ? site.store.split('-').pop() : '—'}</dd></div>
    </dl>
    ${site.no_transport && html`<p class="muted">No transport yet: drones keep selling here until one comes.</p>`}
    ${held.length > 0 && html`<p class="muted">In store: ${held.map(([g, n]) => `${n} ${good(g).toLowerCase()}`)
      .join(', ')}</p>`}
    <${ErrorNote} error=${friendly(error)} onDone=${() => setError(null)} />
  </div>`;
}

export function Sites({ id }) {
  const sites = useResource(`/operations/${id}/sites`, null, { every: 10000, on: changes });
  return html`<section class="section"><h2>Sites</h2>
    <${ErrorNote} error=${sites.error} onRetry=${sites.reload} />
    ${sites.data?.length === 0 && html`<p class="muted">No sites yet.</p>`}
    ${sites.data?.map((s) => html`<${Site} key=${s.waypoint} id=${id} site=${s} />`)}
  </section>`;
}
