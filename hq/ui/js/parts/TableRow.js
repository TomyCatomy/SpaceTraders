// One row of Table: its first cell links, and a click anywhere on the row follows.
import { html } from '../lib.js';

export const cellClass = (c) => `${c.align === 'right' ? 'right' : ''} ${c.hide === 'phone' ? 'hide-phone' : ''}`;

export function TableRow({ row, columns, href, selected, go }) {
  const click = (e) => {
    if (!href || e.target.closest('a, button, input, select, label') || String(getSelection())) return;
    go(href);
  };
  const cell = (c, i) => {
    const content = c.render ? c.render(row) : row[c.key] ?? '—';
    if (i || !href) return content;
    return html`<a class="row-link" href=${href} aria-current=${selected ? 'true' : null}>${content}</a>`;
  };
  return html`<tr class="${href ? 'linked' : ''} ${selected ? 'selected' : ''}" onClick=${click}>
    ${columns.map((c, i) => html`<td key=${c.key} class=${cellClass(c)}>${cell(c, i)}</td>`)}
  </tr>`;
}
