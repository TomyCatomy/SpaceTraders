// Label placement: greedy by priority, each label tries the sides of its mark and is left out when none is free.
const CHAR = 6.3;
const HEIGHT = 12;

const overlaps = (a, b) => a[0] < b[2] && a[2] > b[0] && a[1] < b[3] && a[3] > b[1];

function candidates({ x, y, r, text }) {
  const w = text.length * CHAR + 2;
  const g = r + 3;
  return [
    ['start', x + g, y + 4, [x + g, y - 6, x + g + w, y + 6]],
    ['end', x - g, y + 4, [x - g - w, y - 6, x - g, y + 6]],
    ['middle', x, y - g - 1, [x - w / 2, y - g - HEIGHT, x + w / 2, y - g]],
    ['middle', x, y + g + 9, [x - w / 2, y + g, x + w / 2, y + g + HEIGHT]],
    ['start', x + g * 0.7, y - g * 0.7, [x + g * 0.7, y - g * 0.7 - 9, x + g * 0.7 + w, y - g * 0.7 + 3]],
    ['end', x - g * 0.7, y - g * 0.7, [x - g * 0.7 - w, y - g * 0.7 - 9, x - g * 0.7, y - g * 0.7 + 3]],
    ['start', x + g * 0.7, y + g * 0.7 + 8, [x + g * 0.7, y + g * 0.7 - 1, x + g * 0.7 + w, y + g * 0.7 + 11]],
  ];
}

const inside = ([x, y], [a, b, c, d]) => x > a - 3 && x < c + 3 && y > b - 2 && y < d + 2;
const crowdedness = (box, crowd) => crowd.reduce((sum, p) => sum + (inside(p, box) ? p[2] : 0), 0);

/** The side to use: the one it has while that is clear; else a free one only when clearly better. */
function side(free, previous, crowd) {
  const scored = free.map((i) => ({ i, score: crowdedness(i.box, crowd) }));
  const best = scored.reduce((a, b) => (b.score < a.score ? b : a), scored[0]);
  const held = scored.find((s) => s.i.at === previous);
  return held && held.score <= best.score + (best.score ? 2 : 0) ? held.i : best?.i;
}

/** items: {key, x, y, r, text, priority, force}; taken: boxes [x0, y0, x1, y1] no label may cover;
 * crowd: [x, y, weight] to stay off if it can; memory: key -> the side used last. */
export function placeLabels(items, taken, { width, height, crowd, memory }) {
  const boxes = [...taken];
  const out = [];
  for (const item of [...items].sort((a, b) => b.priority - a.priority)) {
    if (item.x < -20 || item.y < -20 || item.x > width + 20 || item.y > height + 20) continue;
    const all = candidates(item).map(([anchor, x, y, box], at) => ({ anchor, x, y, box, at }));
    const free = all.filter(({ box }) => box[0] >= 2 && box[2] <= width - 2 && box[1] >= 0 && box[3] <= height
      && !boxes.some((b) => overlaps(box, b)));
    const pick = side(free, memory.get(item.key), crowd) || (item.force ? all[0] : null);
    if (!pick) continue;
    memory.set(item.key, pick.at);
    boxes.push(pick.box);
    out.push({ ...item, ...pick });
  }
  return out;
}
