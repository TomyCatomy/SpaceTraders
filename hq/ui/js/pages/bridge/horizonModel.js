// The horizon's scale and lanes: square-root time from now to an hour, marks kept apart.
export const SPAN = 3600; // seconds
const TICKS = [1, 2, 5, 10, 20, 40, 60];
const LATER = 74; // room at the right edge for what is beyond the span

/** The ticks whose labels have room. */
export function ticks(axis) {
  let last = axis.now;
  return TICKS.filter((m) => {
    const at = axis.x(m * 60);
    if (at - last < 38) return false;
    last = at;
    return true;
  });
}

export function scale(width) {
  const now = Math.round(Math.max(30, width * 0.08));
  const end = width - LATER;
  return { now, end, x: (seconds) => now + Math.sqrt(Math.min(SPAN, Math.max(0, seconds)) / SPAN) * (end - now) };
}

/** Gives each item a lane where its label is clear of the others; a ship keeps its lane while it can.
 * Items without room go unlabelled. */
export function lanes(items, count, memory) {
  const used = Array.from({ length: count }, () => []);
  const free = (lane, a, b) => used[lane].every(([c, d]) => b < c || a > d);
  return [...items].sort((p, q) => p.x - q.x).map((item) => {
    const [a, b] = [item.x - 6, item.x + item.width];
    const before = memory.get(item.key);
    let lane = before !== undefined && before < count && free(before, a, b) ? before : -1;
    for (let i = 0; lane < 0 && i < count; i += 1) if (free(i, a, b)) lane = i;
    const labelled = lane >= 0;
    if (!labelled) lane = 0; // drawn small on the axis instead
    if (labelled) {
      used[lane].push([a, b]);
      memory.set(item.key, lane);
    }
    return { ...item, lane, labelled };
  });
}
