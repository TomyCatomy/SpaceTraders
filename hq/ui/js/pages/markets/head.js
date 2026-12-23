// The Markets heading: price or shipyard board, and which system.
import { html } from '../../lib.js';
import { go, href } from '../../router.js';

export function Head({ systems, system, view }) {
  const tab = (name, label) => html`<a class="markets-tab" aria-current=${view === name ? 'page' : null}
    href=${href('markets', null, { system, view: name === 'prices' ? null : name })}>${label}</a>`;
  const pick = (e) => go(href('markets', null, { system: e.target.value, view: view === 'prices' ? null : view }));
  return html`<header class="markets-head">
    <h1>Markets</h1>
    <nav class="markets-tabs" aria-label="Board">${tab('prices', 'Prices')}${tab('shipyards', 'Shipyards')}</nav>
    ${system && html`<label class="markets-system"><span>System</span>
      <select value=${system} onChange=${pick}>
        ${(systems.includes(system) ? systems : [system, ...systems]).map((s) => html`<option key=${s} value=${s}
          selected=${s === system}>${s}</option>`)}
      </select></label>`}
  </header>`;
}
