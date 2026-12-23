// A form from a JSON Schema object; yields only the changed values.
import { html, useEffect, useState } from '../lib.js';
import { Button } from './Button.js';
import { SchemaField } from './schema/SchemaField.js';
import { collect } from './schema/collect.js';

export function SchemaForm({ schema, values, only, onChange, onSubmit, submitLabel = 'Save', disabled, children }) {
  const [edits, setEdits] = useState({});
  const [tried, setTried] = useState(false);
  const [busy, setBusy] = useState(false);
  const root = schema || {};
  const { changed, errors } = collect(root, root, values, edits, only);
  const valid = !Object.keys(errors).length;
  useEffect(() => { setEdits({}); setTried(false); }, [JSON.stringify(schema)]);
  useEffect(() => { onChange?.(changed, { valid, errors }); }, [JSON.stringify([changed, errors])]);

  async function submit(event) {
    event.preventDefault();
    setTried(true);
    if (!valid || !onSubmit) return;
    setBusy(true);
    try {
      await onSubmit(changed);
      setEdits({});
      setTried(false);
    } finally {
      setBusy(false);
    }
  }

  const entries = Object.entries(root.properties || {}).filter(([name]) => !only || only.includes(name));
  const fields = entries.map(([name, sub]) => html`<${SchemaField} key=${name} name=${name} schema=${sub}
    root=${root} value=${values?.[name]} edit=${edits[name]} required=${root.required?.includes(name)}
    error=${tried || name in edits ? errors[name] : undefined}
    onEdit=${(v) => setEdits((old) => ({ ...old, [name]: v }))} />`);
  // Without onSubmit it is a part of the caller's own form.
  if (!onSubmit) return html`<div class="schema-form">${fields}${children}</div>`;
  return html`<form class="schema-form" onSubmit=${submit} novalidate>
    ${fields}
    ${children}
    <div class="form-actions">
      <${Button} kind="primary" type="submit" busy=${busy} disabled=${disabled}>${submitLabel}<//>
    </div>
  </form>`;
}
