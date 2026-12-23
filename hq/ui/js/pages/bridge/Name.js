// A ship's name beside its mark; inverted when it is the selection.
import { html } from '../../lib.js';

export function Name({ text, x, y, inverted }) {
  return html`<g class="ship-name ${inverted ? 'inverted' : ''}" transform=${`translate(${x} ${y})`}>
    ${inverted && html`<rect x="-3" y="-11" width=${text.length * 6.6 + 6} height="15" />`}<text>${text}</text></g>`;
}
