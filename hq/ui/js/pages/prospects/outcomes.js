// How past estimates turned out: expected against actual, per kind and one by one.
import { html, useState } from '../../lib.js';
import { useResource } from '../../store.js';
import { Empty } from '../../parts/Empty.js';
import { ErrorNote } from '../../parts/ErrorNote.js';
import { Button } from '../../parts/Button.js';
import { KindSummary } from './kindSummary.js';
import { OutcomeRows } from './outcomeRows.js';

export function Outcomes() {
  const res = useResource('/opportunities/outcomes', { limit: 500 }, { every: 60000 });
  const [count, setCount] = useState(25);
  if (res.loading) return html`<p class="muted">Reading past estimates…</p>`;
  if (!res.data) return html`<${ErrorNote} error=${res.error} onRetry=${res.reload} />`;
  const { rows, summary, cut } = res.data;
  if (!rows.length) {
    return html`<${Empty} title="Nothing taken yet"
      text="Once operations trade, deliver or buy, what was expected is set here against what came in." />`;
  }
  return html`<${ErrorNote} error=${res.error} onRetry=${res.reload} />
    <${KindSummary} summary=${summary} />
    <section class="section"><h3>One by one</h3>
      <${OutcomeRows} rows=${rows.slice(0, count)} />
      <div class="prospects-foot">
        ${rows.length > count && html`<${Button} onClick=${() => setCount(count + 50)}>Show more<//>`}
        ${cut && html`<p class="dim">Only the newest 500 are counted.</p>`}
      </div>
    </section>`;
}
