// The page frame: a heading with actions, and a list with its detail pane at the right.
import { html } from '../lib.js';

export function PageHead({ title, sub, children }) {
  return html`<header class="page-head">
    <h1>${title}</h1>
    ${sub && html`<p class="page-sub">${sub}</p>`}
    ${children && html`<div class="page-actions">${children}</div>`}
  </header>`;
}

/** `pane`: a <Pane> or null; `children`: the list. */
export function Split({ pane, children }) {
  return html`<div class="split ${pane ? 'open' : ''}">
    <div class="split-list">${children}</div>
    ${pane}
  </div>`;
}
