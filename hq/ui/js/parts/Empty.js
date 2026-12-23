// An empty state: what would fill it, and the action that does.
import { html } from '../lib.js';

export function Empty({ title, text, children }) {
  return html`<div class="empty">
    ${title && html`<p class="empty-title">${title}</p>`}
    ${text && html`<p>${text}</p>`}
    ${children && html`<div class="empty-action">${children}</div>`}
  </div>`;
}
