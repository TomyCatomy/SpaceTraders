// The control for one property of a schema.
import { words } from '../../format.js';
import { html } from '../../lib.js';
import { CheckField, NumberField, SelectField, TextAreaField, TextField } from '../Fields.js';
import { initialOf, resolve } from './model.js';

const text = (field, value) => {
  if (value === undefined || value === null || typeof value === 'string') return value ?? '';
  return field.type === 'list' ? value.join(', ') : JSON.stringify(value, null, 2);
};

export function SchemaField({ name, schema, root, value, edit, error, required, onEdit }) {
  const field = resolve(schema, root);
  const { type, node, nullable } = field;
  const initial = initialOf(field, value);
  const current = edit !== undefined ? edit : initial;
  const base = node.title && node.title.toLowerCase() !== name.replace(/_/g, ' ') ? node.title : words(name);
  const label = required ? `${base} (required)` : base;
  const hint = node.description && node.description.charAt(0).toUpperCase() + node.description.slice(1);
  const props = { label, hint, error: typeof error === 'string' ? error : undefined, name };

  if (type === 'object') {
    return html`<fieldset class="field-group"><legend>${label}</legend>
      ${hint && html`<p class="hint">${hint}</p>`}
      ${Object.entries(node.properties).map(([key, sub]) => html`<${SchemaField} key=${key} name=${key} schema=${sub}
        root=${root} value=${initial?.[key]} edit=${edit?.[key]} error=${error?.[key]}
        required=${node.required?.includes(key)} onEdit=${(v) => onEdit({ ...(edit || {}), [key]: v })} />`)}
    </fieldset>`;
  }
  if (type === 'boolean' && !nullable) return html`<${CheckField} ...${props} checked=${current} onInput=${onEdit} />`;
  if (type === 'boolean' || type === 'enum') {
    const options = type === 'boolean' ? [{ value: true, label: 'Yes' }, { value: false, label: 'No' }]
      : (node.enum || [node.const]).map((v) => ({ value: v, label: words(v) }));
    const empty = nullable || initial === undefined ? 'Default' : undefined;
    return html`<${SelectField} ...${props} value=${current} options=${options} empty=${empty} onInput=${onEdit} />`;
  }
  if (type === 'choices') {
    const options = resolve(node.items, root).node.enum;
    const toggle = (o, on) => onEdit(options.filter((v) => (v === o ? on : (current || []).includes(v))));
    return html`<fieldset class="field-group"><legend>${label}</legend>
      ${options.map((o) => html`<${CheckField} key=${o} label=${words(o)} checked=${(current || []).includes(o)}
        onInput=${(on) => toggle(o, on)} />`)}
      ${props.error && html`<p class="field-error">${props.error}</p>`}
    </fieldset>`;
  }
  if (type === 'integer' || type === 'number') {
    return html`<${NumberField} ...${props} value=${current} onInput=${onEdit} inputmode="decimal"
      step=${type === 'integer' ? 1 : 'any'} placeholder=${nullable && initial === null ? 'Not set' : null} />`;
  }
  if (type === 'string') return html`<${TextField} ...${props} value=${current} onInput=${onEdit} />`;
  if (type === 'list') {
    return html`<${TextField} ...${props} hint=${[hint, 'Separate with commas.'].filter(Boolean).join(' ')}
      value=${text(field, current)} onInput=${onEdit} />`;
  }
  return html`<${TextAreaField} ...${props} hint=${[hint, 'JSON.'].filter(Boolean).join(' ')}
    value=${text(field, current)} onInput=${onEdit} spellcheck="false" />`;
}
