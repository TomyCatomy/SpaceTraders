// The "then" half of the rule form: join, start or hold, with their settings.
import { html } from '../../lib.js';
import { CheckField, SelectField, TextAreaField } from '../../parts/Fields.js';
import { lower, sentence } from '../money/text.js';

const MODES = [{ value: 'join', label: 'Join a running operation' }, { value: 'start', label: 'Start an operation' },
  { value: 'hold', label: 'Hold it (give it no work)' }];

function StartFields({ form, set, kinds }) {
  const kind = kinds.find((k) => k.kind === form.start.kind);
  const params = Object.keys(kind?.params_schema?.properties || {});
  const change = (key) => (v) => set({ start: { ...form.start, [key]: v } });
  return html`
    <${SelectField} label="Operation to start" value=${form.start.kind} onInput=${change('kind')}
      options=${kinds.map((k) => ({ value: k.kind, label: k.title }))} />
    ${kind?.run_mode === 'copies' && html`<${CheckField} label="As a pool that later ships can join"
      checked=${form.start.pool} onInput=${change('pool')} />`}
    <${TextAreaField} label="Settings (JSON)" rows="4" value=${form.params} onInput=${(params_) => set({ params: params_ })}
      hint=${params.length ? `Can set: ${params.join(', ')}` : 'This kind has no settings.'} />`;
}

function JoinFields({ form, set, kinds, operations }) {
  const change = (key) => (v) => set({ join: { ...form.join, [key]: v } });
  const op = operations.find((o) => o.id === form.join.operation);
  const kind = kinds.find((k) => k.kind === (op?.kind || form.join.kind));
  const live = Object.entries(kind?.roles || {}).filter(([, r]) => r.live).map(([name]) => name);
  return html`
    <${SelectField} label="Which operation" empty="Any running one of a kind" value=${form.join.operation}
      onInput=${change('operation')} options=${operations.filter((o) => !o.finished_at)
        .map((o) => ({ value: o.id, label: o.title }))} />
    ${!form.join.operation && html`<${SelectField} label="Kind" value=${form.join.kind} onInput=${change('kind')}
      options=${kinds.map((k) => ({ value: k.kind, label: k.title }))} />`}
    <${SelectField} label="Role" empty="The operation's usual role" value=${form.join.role} onInput=${change('role')}
      options=${live.map((r) => ({ value: r, label: sentence(lower(r)) }))} />
    <${CheckField} label="Only an operation in the ship's system" checked=${form.join.same_system}
      onInput=${change('same_system')} />
    <${CheckField} label="If none can take it, start one" checked=${form.other} onInput=${(other) => set({ other })} />
    ${form.other && html`<${StartFields} form=${form} set=${set} kinds=${kinds} />`}`;
}

export function DoFields(props) {
  const { form, set } = props;
  return html`<h3>Then</h3>
    <${SelectField} label="Action" options=${MODES} value=${form.mode} onInput=${(mode) => set({ mode })} />
    ${form.mode === 'start' && html`<${StartFields} ...${props} />`}
    ${form.mode === 'join' && html`<${JoinFields} ...${props} />`}
    ${form.mode === 'hold' && html`<p class="hint">Later rules never see these ships.</p>`}`;
}
