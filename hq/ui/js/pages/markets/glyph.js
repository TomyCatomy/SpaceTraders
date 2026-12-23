// The market's side of a good as a shape: solid up (export), hollow down (import), diamond (exchange).
import { html } from '../../lib.js';

const SHAPES = {
  export: html`<path d="M5 1 9.5 9H.5Z" />`,
  import: html`<path class="hollow" d="M1.3 1.8h7.4L5 8.4Z" />`,
  exchange: html`<path class="hollow" d="M5 .9 9.1 5 5 9.1.9 5Z" />`,
};
export const SIDE = { export: 'Export', import: 'Import', exchange: 'Exchange' };

export function Glyph({ kind }) {
  return html`<svg class="markets-glyph" viewBox="0 0 10 10" width="8" height="8" role="img"
    aria-label=${SIDE[kind]}>${SHAPES[kind]}</svg>`;
}

export function Key() {
  return html`<p class="markets-key">
    <span><${Glyph} kind="export" /> Export: what you pay</span>
    <span><${Glyph} kind="import" /> Import: what you get</span>
    <span><${Glyph} kind="exchange" /> Exchange: pay / get</span>
    <span><b>Heavy</b> figures: cheapest to buy, best to sell</span>
  </p>`;
}
