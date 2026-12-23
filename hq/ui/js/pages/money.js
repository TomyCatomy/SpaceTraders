// The Money page (docs/design/ui.md): balance, earnings over time, where they came from, reservations, ledger.
import { html, useState } from '../lib.js';
import { PageHead } from '../parts/Page.js';
import { Breakdown } from './money/Breakdown.js';
import { Headline } from './money/Headline.js';
import { History } from './money/History.js';
import { Recent } from './money/Recent.js';
import { Reserved } from './money/Reserved.js';

export default function Money({ route }) {
  const [range, setRange] = useState(48);
  return html`<div class="page money" data-page=${route.page}>
    <${PageHead} title="Money" />
    <${Headline} />
    <${History} range=${range} setRange=${setRange} />
    <div class="money-pair">
      <${Breakdown} range=${range} />
      <${Reserved} />
    </div>
    <${Recent} range=${range} />
  </div>`;
}
