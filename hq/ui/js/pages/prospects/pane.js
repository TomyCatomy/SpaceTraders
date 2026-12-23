// The pane of one prospect: how the estimate is made and how to act on it.
import { html } from '../../lib.js';
import { good, shipType, waypoint } from '../../format.js';
import { Pane } from '../../parts/Pane.js';
import { ErrorNote } from '../../parts/ErrorNote.js';
import { TradeDetail } from './tradeDetail.js';
import { ExtractionDetail } from './extractionDetail.js';
import { ShipDetail } from './shipDetail.js';

export function DetailPane({ item, data, ship, closeHref }) {
  const route = location.hash.split('?')[0].split('/').pop();
  const type = data.types?.find((t) => `ship:${t.ship_type}` === decodeURIComponent(route));
  if (type) {
    return html`<${Pane} title=${shipType(type.ship_type)} sub="What each yard asks" closeHref=${closeHref}>
      <${ShipDetail} type=${type} /><//>`;
  }
  if (!item && data.errors.length) {
    return html`<${Pane} title="Prospect" closeHref=${closeHref}>
      <${ErrorNote} error=${data.errors[0]} onRetry=${data.reload} /><//>`;
  }
  if (!item) {
    return html`<${Pane} title="Prospect" closeHref=${closeHref}>
      <p class="muted">${data.loading ? 'Reading…' : 'This prospect is gone: prices have moved since it was listed.'}</p>
    <//>`;
  }
  const r = item.raw;
  if (item.kind === 'trade') {
    return html`<${Pane} title=${good(r.plan.good)} closeHref=${closeHref}
      sub=${`${waypoint(r.plan.buy_market)} to ${waypoint(r.plan.sell_market)}`}>
      <${TradeDetail} item=${item} assumptions=${data.assumptions} ship=${ship} /><//>`;
  }
  return html`<${Pane} title=${`${r.mode === 'SIPHON' ? 'Siphon' : 'Mine'} at ${waypoint(r.waypoint)}`}
    sub=${r.waypoint} closeHref=${closeHref}><${ExtractionDetail} item=${item} /><//>`;
}
