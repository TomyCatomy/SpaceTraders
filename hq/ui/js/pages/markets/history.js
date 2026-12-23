// How a good's price moved over the last day, at up to four chosen markets.
import { html, useState } from '../../lib.js';
import { useResource } from '../../store.js';
import { credits } from '../../format.js';
import { LineChart } from '../../parts/LineChart.js';
import { ErrorNote } from '../../parts/ErrorNote.js';
import { place } from './data.js';

const TONES = ['incoming', 'held', 'extra', 'working'];

export function History({ good, system, buy, sell }) {
  const res = useResource('/price-history', { good, hours: 24, limit: 20000 }, { every: 60000 });
  const [chosen, setChosen] = useState(null); // market per colour slot, so a colour stays with its market
  const selling = new Set(sell.filter((p) => p.listing === 'IMPORT').map((p) => p.market));
  const known = [...new Set((res.data || []).map((p) => p.market))].sort();
  const first = [...new Set([...buy.slice(0, 2), ...sell.slice(0, 2)].map((p) => p.market))];
  const slots = chosen || TONES.map((_, i) => first.filter((m) => known.includes(m))[i] || null);
  const toggle = (market) => {
    const at = slots.indexOf(market);
    const free = at >= 0 ? at : slots.indexOf(null);
    if (free < 0) return;
    setChosen(slots.map((m, i) => (i === free ? (at >= 0 ? null : market) : m)));
  };
  const series = slots.flatMap((market, i) => (market ? [{
    name: `${place(market, system)} ${selling.has(market) ? 'get' : 'pay'}`, tone: TONES[i],
    points: res.data.filter((p) => p.market === market)
      .map((p) => [p.at, selling.has(market) ? p.sell_price : p.purchase_price]),
  }] : []));
  return html`<section class="section"><h3>Last 24 hours</h3>
    <${ErrorNote} error=${res.error} onRetry=${res.reload} />
    ${res.data && html`<${LineChart} series=${series} height=${200} format=${credits}
      label=${`Price of ${good} over the last day`} empty=${known.length ? 'Choose a market below.'
        : 'No prices recorded in the last day.'} />`}
    ${known.length > 0 && html`<div class="markets-chips" role="group" aria-label="Markets in the chart">
      ${known.map((m) => html`<button key=${m} type="button" aria-pressed=${slots.includes(m)}
        disabled=${!slots.includes(m) && !slots.includes(null)} onClick=${() => toggle(m)}>${
          place(m, system)}</button>`)}
    </div><p class="hint">Up to four markets. Turn one off to add another.</p>`}
  </section>`;
}
