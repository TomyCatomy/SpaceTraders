// The kind's settings from its schema, or as raw JSON.
import { html } from '../../../lib.js';
import { TextAreaField } from '../../../parts/Fields.js';
import { SchemaForm } from '../../../parts/SchemaForm.js';
import { labelled } from '../labels.js';
import { paramsOf } from './build.js';

/** Settings the form sets elsewhere (the role pickers and the site). */
const HIDDEN = { extraction: ['sites', 'transports'], explore: ['probes', 'handover'], contract: ['buyers'],
  supply_market: ['buyers'], gate: ['buyers'] };

export function Params({ kind, form, set }) {
  const properties = Object.keys(kind.params_schema?.properties || {});
  if (!properties.length) return null;
  const only = properties.filter((p) => !HIDDEN[kind.kind]?.includes(p));
  const raw = form.raw !== null;
  const toggle = () => set({ raw: raw ? null : JSON.stringify(paramsOf(form) || {}, null, 2),
    ...(raw ? { prefill: paramsOf(form) || form.prefill, changed: {} } : {}) });
  return html`<section class="section"><div class="row"><h2>Settings</h2>
      <button type="button" class="link" onClick=${toggle}>${raw ? 'Use the form' : 'Edit as JSON'}</button></div>
    ${raw ? html`<${TextAreaField} label="Settings as JSON" value=${form.raw} rows=${10} spellcheck="false"
        onInput=${(text) => set({ raw: text })} error=${paramsOf(form) ? undefined : 'Not a JSON object'} />`
      : html`<div class="ops-params"><${SchemaForm} key=${kind.kind} schema=${labelled(kind.params_schema)}
          values=${form.prefill} only=${only} onChange=${(changed, { errors }) => {
            const tried = Object.fromEntries(Object.entries(errors).filter(([, v]) => v !== 'Required'));
            set({ changed, errors: tried });
          }} /></div>`}
  </section>`;
}
