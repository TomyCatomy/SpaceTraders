// The Automation page (docs/design/ui.md): the switch, the rules that give idle ships work, and ship targets.
import { html } from '../lib.js';
import { Empty } from '../parts/Empty.js';
import { ErrorNote } from '../parts/ErrorNote.js';
import { PageHead, Split } from '../parts/Page.js';
import { Pane } from '../parts/Pane.js';
import { href } from '../router.js';
import { useResource } from '../store.js';
import { usePreview } from './automation/api.js';
import { Editor } from './automation/Editor.js';
import { Master } from './automation/Master.js';
import { Rules } from './automation/Rules.js';
import { Targets } from './automation/Targets.js';
import { useOperations } from './money/text.js';

export default function Automation({ route }) {
  const settings = useResource('/automation', null, { every: 15000, on: 'actor.updated' });
  const rules = useResource('/automation/rules', null, { every: 10000, on: 'dispatcher.*' });
  const kinds = useResource('/operations/kinds').data || [];
  const ships = useResource('/fleet/ships', null, { every: 60000 }).data || [];
  const { list, byId } = useOperations();
  const preview = usePreview();
  const titles = new Map(kinds.map((k) => [k.kind, k.title]));
  const index = (rules.data || []).findIndex((r) => r.id === route.id);
  const rule = index < 0 ? null : rules.data[index];
  const fresh = route.id === 'new';
  const pane = route.id && rules.data && html`<${Pane} title=${fresh ? 'Add a rule' : rule ? 'Edit rule' : 'No such rule'}
    closeHref=${href('automation')}>
    ${fresh || rule ? html`<${Editor} key=${route.id} rule=${rule} index=${index} titles=${titles}
      operationsById=${byId} kinds=${kinds.filter((k) => !k.internal)} operations=${list} ships=${ships} />`
      : html`<${Empty} text="It may have been deleted." />`}
  <//>`;
  return html`<div class="page automation" data-page=${route.page} data-tour="automation-page">
    <${Split} pane=${pane}>
      <${PageHead} title="Automation" />
      <${ErrorNote} error=${settings.error || rules.error} onRetry=${() => { settings.reload(); rules.reload(); }} />
      ${(settings.loading || rules.loading) && html`<p class="muted">Reading the rules.</p>`}
      ${settings.data && html`<${Master} settings=${settings.data} preview=${preview} />`}
      ${rules.data && html`<${Rules} rules=${rules.data} selected=${route.id} titles=${titles} operations=${byId} />`}
      <${Targets} operations=${list.filter((o) => !o.finished_at)} />
    <//>
  </div>`;
}
