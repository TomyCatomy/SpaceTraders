// A row of choices of which one is selected (inverted).
import { html } from '../../lib.js';

export function Switch({ label, value, options, onChange }) {
  return html`<div class="money-switch" role="group" aria-label=${label}>
    ${options.map((o) => html`<button type="button" key=${o.value} aria-pressed=${o.value === value ? 'true' : 'false'}
      onClick=${() => onChange(o.value)}>${o.label}</button>`)}
  </div>`;
}
