// Start an operation: the kind, its ships by role, its settings and a title.
import { send } from '../../../api.js';
import { html, useState } from '../../../lib.js';
import { Button } from '../../../parts/Button.js';
import { ErrorNote } from '../../../parts/ErrorNote.js';
import { TextField } from '../../../parts/Fields.js';
import { toast } from '../../../parts/Toasts.js';
import { go, href } from '../../../router.js';
import { useResource } from '../../../store.js';
import { useKinds } from '../data.js';
import { body, initial, missing } from './build.js';
import { KindList } from './KindList.js';
import { Params } from './Params.js';
import { Roles } from './Roles.js';
import { friendly } from '../words.js';

function Form({ kind, query, fleet }) {
  const [form, setForm] = useState(() => initial(kind, query));
  const [error, setError] = useState(null);
  const [busy, setBusy] = useState(false);
  const set = (change) => { setForm((f) => ({ ...f, ...change })); setError(null); };
  const lack = missing(kind, form);
  const submit = async () => {
    setError(null);
    setBusy(true);
    try {
      const made = await send('POST', '/operations', body(kind, form));
      toast('Operation started');
      go(href('operations', made.id));
    } catch (e) {
      setError(e);
    }
    setBusy(false);
  };
  return html`<div class="ops-form">
    <${Roles} kind=${kind} form=${form} set=${set} fleet=${fleet} />
    <${Params} kind=${kind} form=${form} set=${set} />
    <section class="section">
      <${TextField} label="Title (optional)" value=${form.title} onInput=${(title) => set({ title })}
        placeholder=${kind.title} maxlength="200" />
    </section>
    <div class="ops-submit">
      <${ErrorNote} error=${friendly(error)} onDone=${() => go(href('operations'))} />
      ${lack && html`<p class="muted">${lack}</p>`}
      <${Button} kind="primary" busy=${busy} disabled=${!!lack} onClick=${submit}>Start ${kind.title.toLowerCase()}<//>
    </div>
  </div>`;
}

export function Start({ query }) {
  const kinds = useKinds();
  const fleet = useResource('/fleet/ships', null, { every: 10000 });
  const list = kinds.data?.filter((k) => k.startable && !k.internal);
  const kind = list?.find((k) => k.kind === query.kind);
  return html`<div class="page operations" data-page="operations" data-tour="start-page">
    <a class="ops-back" href=${href('operations')}>← All operations</a>
    <header class="page-head"><h1>Start an operation</h1></header>
    <${ErrorNote} error=${kinds.error || fleet.error} onRetry=${kinds.reload} />
    ${kinds.loading && html`<p class="dim">Reading the kinds…</p>`}
    ${query.kind && list && !kind && html`<p class="muted">That kind cannot be started from here. Choose one.</p>`}
    ${list && html`<div class="ops-start">
      <${KindList} kinds=${list} selected=${kind?.kind} query=${query} />
      ${kind ? html`<${Form} key=${kind.kind} kind=${kind} query=${query} fleet=${fleet.data} />`
        : html`<p class="muted ops-pickkind">Choose what the ships should do.</p>`}
    </div>`}
  </div>`;
}
