// Form fields: a label, a hint, an error and a control whose onInput gets the value.
import { html, useRef, useState } from '../lib.js';

let count = 0;
export function useId() {
  const id = useRef(null);
  if (!id.current) id.current = `f${++count}`;
  return id.current;
}

export function Field({ id, label, hint, error, children }) {
  return html`<div class="field ${error ? 'invalid' : ''}">
    <label for=${id}>${label}</label>
    ${children}
    ${hint && html`<p class="hint" id=${`${id}-hint`}>${hint}</p>`}
    ${error && html`<p class="field-error">${error}</p>`}
  </div>`;
}

const input = (type, read) => function Input({ label, hint, error, value, onInput, ...rest }) {
  const id = useId();
  return html`<${Field} id=${id} label=${label} hint=${hint} error=${error}>
    <input id=${id} type=${type} value=${value ?? ''} aria-invalid=${error ? 'true' : null}
      aria-describedby=${hint ? `${id}-hint` : null} onInput=${(e) => onInput(read(e.target.value))} ...${rest} />
  <//>`;
};

export const TextField = input('text', (v) => v);

const parse = (text) => (text === '' ? null : Number(text));

/** Keeps what is typed ("1.0" on the way to "1.05") while it means the given number. */
export function NumberField({ label, hint, error, value, onInput, ...rest }) {
  const id = useId();
  const [text, setText] = useState(String(value ?? ''));
  const shown = parse(text) === (value ?? null) ? text : String(value ?? '');
  return html`<${Field} id=${id} label=${label} hint=${hint} error=${error}>
    <input id=${id} type="number" value=${shown} aria-invalid=${error ? 'true' : null}
      aria-describedby=${hint ? `${id}-hint` : null}
      onInput=${(e) => { setText(e.target.value); onInput(parse(e.target.value)); }} ...${rest} />
  <//>`;
}

export function TextAreaField({ label, hint, error, value, onInput, rows = 4, ...rest }) {
  const id = useId();
  return html`<${Field} id=${id} label=${label} hint=${hint} error=${error}>
    <textarea id=${id} rows=${rows} value=${value ?? ''} aria-invalid=${error ? 'true' : null}
      onInput=${(e) => onInput(e.target.value)} ...${rest}></textarea>
  <//>`;
}

/** `options`: strings or {value, label}. `empty`: the label of a first option whose value is null. */
export function SelectField({ label, hint, error, value, options, empty, onInput, ...rest }) {
  const id = useId();
  const list = options.map((o) => (typeof o === 'object' ? o : { value: o, label: String(o) }));
  const all = empty === undefined ? list : [{ value: null, label: empty }, ...list];
  const at = all.findIndex((o) => o.value === (value ?? null));
  return html`<${Field} id=${id} label=${label} hint=${hint} error=${error}>
    <select id=${id} value=${String(Math.max(at, 0))} onChange=${(e) => onInput(all[Number(e.target.value)].value)}
      ...${rest}>
      ${all.map((o, i) => html`<option key=${i} value=${String(i)} selected=${i === Math.max(at, 0)}>${o.label}</option>`)}
    </select>
  <//>`;
}

export function CheckField({ label, hint, error, checked, onInput, ...rest }) {
  const id = useId();
  return html`<div class="field check">
    <label for=${id}><input id=${id} type="checkbox" checked=${!!checked}
      onChange=${(e) => onInput(e.target.checked)} ...${rest} /><span>${label}</span></label>
    ${hint && html`<p class="hint">${hint}</p>`}
    ${error && html`<p class="field-error">${error}</p>`}
  </div>`;
}
