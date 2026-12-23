// Blanks any board column a sticky edge covers in part, so half a figure is never read as a whole one.
import { useEffect, useLayoutEffect } from '../../lib.js';

function mark(table) {
  const [head, ...body] = table.rows;
  const cells = [...head.cells];
  const from = cells[0].getBoundingClientRect().right;
  const to = cells.at(-1).getBoundingClientRect().left;
  cells.slice(1, -1).forEach((th, i) => {
    const box = th.getBoundingClientRect();
    const side = box.right > to + 2 ? 'after' : box.left < from - 2 ? 'before' : null;
    for (const row of [head, ...body]) {
      row.cells[i + 1].classList.toggle('cut', !!side);
      row.cells[i + 1].classList.toggle('cut-before', side === 'before');
    }
  });
}

export function useCutColumns(scroller, table) {
  useLayoutEffect(() => { if (table.current) mark(table.current); });
  useEffect(() => {
    const update = () => mark(table.current);
    const box = scroller.current;
    const observer = new ResizeObserver(update);
    observer.observe(box);
    box.addEventListener('scroll', update, { passive: true });
    return () => { observer.disconnect(); box.removeEventListener('scroll', update); };
  }, []);
}
