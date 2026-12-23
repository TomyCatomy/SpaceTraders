// One operation in full: header and commands, money, its ships, sites and settings.
import { useNow } from '../../clock.js';
import { html } from '../../lib.js';
import { Empty } from '../../parts/Empty.js';
import { ErrorNote } from '../../parts/ErrorNote.js';
import { Button } from '../../parts/Button.js';
import { href } from '../../router.js';
import { useResource } from '../../store.js';
import { changes, useKinds } from './data.js';
import { Header } from './detail/Header.js';
import { Extras } from './detail/Extras.js';
import { Members } from './detail/Members.js';
import { Money } from './detail/Money.js';
import { Settings } from './detail/Settings.js';
import { Sites } from './detail/Sites.js';
import { isOver } from './words.js';

export function Detail({ id }) {
  const now = useNow(1000);
  const op = useResource(`/operations/${encodeURIComponent(id)}`, null, { every: 8000, on: changes });
  const kinds = useKinds();
  const back = html`<a class="ops-back" href=${href('operations')}>← All operations</a>`;
  if (!op.data) {
    return html`<div class="page operations" data-page="operations">${back}
      ${op.loading && html`<p class="dim">Reading the operation…</p>`}
      ${op.error?.status === 404 ? html`<${Empty} title="No such operation" text="It may belong to another database.">
        <${Button} href=${href('operations')}>Show all operations<//><//>`
        : html`<${ErrorNote} error=${op.error} onRetry=${op.reload} />`}</div>`;
  }
  const o = op.data;
  const kind = kinds.data?.find((k) => k.kind === o.kind);
  const over = isOver(o);
  return html`<div class="page operations" data-page="operations">
    ${back}
    <${ErrorNote} error=${op.error} onRetry=${op.reload} />
    <${Header} op=${o} kind=${kind} now=${now} />
    <${Money} op=${o} now=${now} />
    <div class="ops-columns">
      <div>
        <${Members} op=${o} kind=${kind} over=${over} />
        ${o.kind === 'extraction' && !over && html`<${Sites} id=${o.id} />`}
      </div>
      <div>
        <${Settings} op=${o} kind=${kind} over=${over} />
        <${Extras} op=${o} now=${now} />
      </div>
    </div>
  </div>`;
}
