// The table: sortable headers, rows that link, arrow keys, group rows, an empty slot.
import { html, useState } from '../lib.js';
import { go } from '../router.js';
import { TableRow, cellClass } from './TableRow.js';
import { groupRows, sortRows } from './sorting.js';

function arrows(e) {
  if (e.key !== 'ArrowDown' && e.key !== 'ArrowUp') return;
  const links = [...e.currentTarget.querySelectorAll('a.row-link')];
  const at = links.indexOf(document.activeElement);
  if (at < 0) return;
  e.preventDefault();
  links[at + (e.key === 'ArrowDown' ? 1 : -1)]?.focus();
}

export function Table({ columns, rows, rowKey = 'id', href, selected, groupBy, groupLabel, empty, initialSort,
  label }) {
  const [sort, setSort] = useState(initialSort || null);
  const keyOf = typeof rowKey === 'function' ? rowKey : (row) => row[rowKey];
  if (!rows) return null; // not read yet
  if (!rows.length) return empty || null;
  const sorted = sortRows(rows, columns, sort);
  const turn = (key) => setSort(sort?.key === key ? { key, dir: sort.dir === 'asc' ? 'desc' : 'asc' }
    : { key, dir: 'asc' });
  const aria = (c) => (sort?.key === c.key ? (sort.dir === 'asc' ? 'ascending' : 'descending') : null);
  const line = (row) => html`<${TableRow} key=${keyOf(row)} row=${row} columns=${columns} href=${href?.(row)}
    selected=${selected != null && keyOf(row) === selected} go=${go} />`;
  return html`<div class="table-scroll">
    <table class="table" aria-label=${label}>
      <thead><tr>${columns.map((c) => html`<th key=${c.key} scope="col" class=${cellClass(c)} aria-sort=${aria(c)}
        style=${c.width ? `width:${c.width}` : null}>
        ${c.sort ? html`<button type="button" onClick=${() => turn(c.key)}>${c.label}
          <span class="sort" aria-hidden="true">${sort?.key === c.key ? (sort.dir === 'asc' ? '▲' : '▼') : ''}</span>
        </button>` : c.label}
      </th>`)}</tr></thead>
      <tbody onKeyDown=${arrows}>
        ${!groupBy ? sorted.map(line) : groupRows(sorted, groupBy).flatMap(([group, members]) => [
          html`<tr class="group" key=${`group ${group}`}><th colspan=${columns.length} scope="colgroup">
            ${groupLabel ? groupLabel(group, members) : group}</th></tr>`,
          ...members.map(line),
        ])}
      </tbody>
    </table>
  </div>`;
}
