// Table's sorting and grouping.
export function sortRows(rows, columns, sort) {
  const column = sort && columns.find((c) => c.key === sort.key);
  if (!column) return rows;
  const value = typeof column.sort === 'function' ? column.sort : (row) => row[column.key];
  const sign = sort.dir === 'desc' ? -1 : 1;
  return [...rows].sort((a, b) => {
    const [x, y] = [value(a), value(b)];
    if (x == null || y == null) return (x == null) - (y == null); // no value: always last
    if (typeof x === 'number' && typeof y === 'number') return sign * (x - y);
    return sign * String(x).localeCompare(String(y), 'en', { numeric: true });
  });
}

/** [[group, rows]] in the order the groups first appear. */
export function groupRows(rows, groupBy) {
  const groups = new Map();
  for (const row of rows) {
    const group = groupBy(row);
    if (!groups.has(group)) groups.set(group, []);
    groups.get(group).push(row);
  }
  return [...groups];
}
