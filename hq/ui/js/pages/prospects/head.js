// The heading: the kind tabs, the system, and the ship whose first round to rank by.
import { html, useEffect, useRef } from '../../lib.js';
import { go, href } from '../../router.js';
import { useResource } from '../../store.js';

const TABS = [['all', 'All'], ['trade', 'Trade routes'], ['extraction', 'Extraction'], ['ships', 'Ship prices'],
  ['past', 'Past estimates']];

export function Head({ tab, system, ship }) {
  const fleet = useResource('/fleet/ships', null, { every: 60000 });
  const markets = useResource('/markets', { good: 'FUEL' });
  const systems = [...new Set([...(system ? [system] : []),
    ...(markets.data || []).map((m) => m.symbol.split('-').slice(0, 2).join('-'))])].sort();
  const traders = (fleet.data || []).filter((s) => s.cargo?.capacity > 0).map((s) => s.symbol)
    .sort((a, b) => a.localeCompare(b, 'en', { numeric: true }));
  const set = (change) => go(href('prospects', null, { tab: tab === 'all' ? null : tab, system, ship, ...change }));
  const nav = useRef(null);
  useEffect(() => {
    const current = nav.current.querySelector('[aria-current]');
    nav.current.scrollLeft = current.offsetLeft - (nav.current.clientWidth - current.offsetWidth) / 2;
  }, [tab]);
  const select = (label, value, options, none, name) => html`<label><span>${label}</span>
    <select value=${value || ''} onChange=${(e) => set({ [name]: e.target.value })}>
      <option value="">${none}</option>
      ${options.map((o) => html`<option key=${o} value=${o} selected=${o === value}>${o}</option>`)}
    </select></label>`;
  return html`<header class="prospects-head">
    <h1>Prospects</h1>
    <nav aria-label="Kind" ref=${nav}>${TABS.map(([name, label]) => html`<a key=${name} aria-current=${tab === name
      ? 'page' : null} href=${href('prospects', null, { tab: name === 'all' ? null : name, system, ship })}>${label}</a>`)}
    </nav>
    ${tab !== 'past' && html`<div class="prospects-filters">
      ${select('System', system, systems, 'All known', 'system')}
      ${(tab === 'all' || tab === 'trade') && select('From ship', ship, traders, 'Any ship', 'ship')}
    </div>`}
  </header>`;
}
