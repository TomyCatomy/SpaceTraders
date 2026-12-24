// Where the target must be scrolled to, what of it is marked, and where the panel goes beside it.
const GAP = 8;
const WIDE = 380;
const NARROW = 300; // the least width a panel beside the target may take
const KEEP = 180; // the least height a mark is cut down to so the panel stays off it
const PAD = 6; // room between the target and its outline
const SLIVER = 40; // less of a target than this above a phone's panel is no mark

const phone = () => window.matchMedia('(max-width: 640px)').matches;
const masthead = () => document.querySelector('.masthead')?.getBoundingClientRect().bottom ?? 0;
// When there is no room between them, `high` wins: the panel stays in the window, over the masthead if need be.
const clamp = (value, low, high) => Math.min(high, Math.max(value, low));

export function contain(panel) {
  const box = panel.getBoundingClientRect();
  if (box.bottom > window.innerHeight) panel.style.top = `${Math.max(GAP, window.innerHeight - box.height - GAP)}px`;
}

export function align(el, panel) {
  el.scrollIntoView({ block: 'nearest', inline: 'nearest' });
  const top = masthead() + GAP + PAD;
  const bottom = (phone() && panel ? panel.getBoundingClientRect().top : window.innerHeight) - GAP - PAD;
  const box = el.getBoundingClientRect();
  if (box.top < top || box.height > bottom - top) window.scrollBy(0, box.top - top);
  else if (box.bottom > bottom) window.scrollBy(0, box.bottom - bottom);
}

export function measure(el, panel) {
  const box = el?.getBoundingClientRect();
  return {
    rect: box && [box.left, box.top, box.right, box.bottom].map(Math.round),
    view: { width: document.documentElement.clientWidth, height: window.innerHeight, top: Math.round(masthead()),
      panel: panel?.offsetHeight ?? 0, phone: phone() },
  };
}

/** Right of the target, else left, below, above; null when none of them has the room. */
function beside([left, top, right, bottom], view) {
  const y = clamp(top, view.top + GAP, view.height - view.panel - GAP);
  const room = { right: view.width - right - 2 * GAP, left: left - 2 * GAP };
  if (room.right >= NARROW) return { x: right + GAP, y, width: Math.min(WIDE, room.right) };
  if (room.left >= NARROW) return { x: left - GAP - Math.min(WIDE, room.left), y, width: Math.min(WIDE, room.left) };
  const x = clamp(right - left > WIDE ? right - WIDE : left, GAP, view.width - WIDE - GAP);
  if (view.height - bottom - 2 * GAP >= view.panel) return { x, y: bottom + GAP, width: WIDE };
  if (top - view.top - 2 * GAP >= view.panel) return { x, y: top - GAP - view.panel, width: WIDE };
  return null;
}

/** {hole: [l, t, r, b] | null, style: the panel's (none on a phone, where CSS docks it)}. */
export function layout({ rect, view }) {
  let hole = rect && [Math.max(0, rect[0] - PAD), Math.max(view.top, rect[1] - PAD),
    Math.min(view.width, rect[2] + PAD), Math.min(view.height, rect[3] + PAD)];
  if (hole && (hole[2] <= hole[0] || hole[3] <= hole[1])) hole = null;
  if (view.phone) {
    if (hole) hole[3] = Math.min(hole[3], view.height - view.panel - GAP);
    return { hole: hole && hole[3] - hole[1] >= SLIVER ? hole : null, style: '' };
  }
  const corner = { x: view.width - WIDE - GAP, y: view.height - view.panel - GAP, width: WIDE };
  let at = hole ? beside(hole, view) : corner;
  if (!at) {
    at = corner;
    if (corner.y - GAP - hole[1] >= KEEP) hole[3] = Math.min(hole[3], corner.y - GAP);
  }
  return { hole, style: `left:${at.x}px;top:${at.y}px;width:${at.width}px` };
}
