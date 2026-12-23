// A board that scrolls inside itself: sticky first column, header and last column, row and column crosshair.
import { html, useRef } from '../../lib.js';
import { useCutColumns } from './cutColumns.js';

export function Matrix({ label, corner, columns, last, rows, variant = '' }) {
  const table = useRef(null);
  const scroller = useRef(null);
  const at = useRef(-1);
  useCutColumns(scroller, table);
  const hot = (index) => {
    if (!table.current || at.current === index) return;
    const cols = table.current.querySelectorAll('col');
    cols[at.current]?.classList.remove('hot');
    if (index > 0 && index <= columns.length) cols[index]?.classList.add('hot');
    at.current = index;
  };
  const over = (e) => hot(e.target.closest('td, th')?.cellIndex ?? -1);
  return html`<div class="markets-scroll" ref=${scroller}>
    <table class=${`markets-matrix ${variant}`} aria-label=${label} ref=${table} onPointerOver=${over}
      onPointerLeave=${() => hot(-1)}>
      <colgroup><col class="markets-first" />${columns.map((c) => html`<col key=${c.key} />`)}<col /></colgroup>
      <thead><tr>
        <th scope="col" class="markets-corner">${corner}</th>
        ${columns.map((c) => html`<th key=${c.key} scope="col" class=${c.class}>${c.head}</th>`)}
        <th scope="col" class="markets-last">${last}</th>
      </tr></thead>
      <tbody>${rows.map((r) => html`<tr key=${r.key} class=${r.class}>
        <th scope="row">${r.head}</th>
        ${r.cells.map((cell, i) => html`<td key=${columns[i].key} class=${cell.class} title=${cell.title}
          onClick=${r.open}>${cell.body}</td>`)}
        <td class="markets-last">${r.last}</td>
      </tr>`)}</tbody>
    </table>
  </div>`;
}
