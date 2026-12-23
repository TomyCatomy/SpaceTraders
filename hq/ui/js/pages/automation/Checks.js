// A group of checkboxes over a list of symbols.
import { html } from '../../lib.js';
import { CheckField } from '../../parts/Fields.js';

export function Checks({ legend, options, value = [], label, onChange }) {
  const all = [...new Set([...options, ...value])].sort();
  if (!all.length) return null;
  const flip = (o, on) => onChange(on ? [...value, o] : value.filter((v) => v !== o));
  return html`<fieldset class="field-group automation-checks"><legend>${legend}</legend>
    ${all.map((o) => html`<${CheckField} key=${o} label=${label(o)} checked=${value.includes(o)}
      onInput=${(on) => flip(o, on)} />`)}
  </fieldset>`;
}
