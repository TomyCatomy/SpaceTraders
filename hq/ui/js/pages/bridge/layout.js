// Screen places of the waypoints: bodies sharing coordinates (moons, stations) fan out around their parent.
const PARENTS = ['GAS_GIANT', 'PLANET'];

export const glyphScale = (k) => Math.min(1.5, Math.max(1, k ** 0.25));

export function layout(waypoints, proj) {
  const groups = new Map();
  for (const wp of waypoints) {
    const key = `${wp.x},${wp.y}`;
    groups.set(key, [...(groups.get(key) || []), wp]);
  }
  const s = glyphScale(proj.k);
  const places = new Map();
  for (const members of groups.values()) {
    const parent = members.find((w) => PARENTS.includes(w.type)) || members[0];
    const [x, y] = proj.at(parent.x, parent.y);
    const kids = members.filter((w) => w !== parent);
    const orbit = (parent.type === 'GAS_GIANT' ? 19 : 15) * s;
    places.set(parent.symbol, { wp: parent, x, y, orbit: kids.length ? orbit : 0, out: null });
    kids.forEach((wp, i) => {
      const angle = -Math.PI / 5 + (i * 2 * Math.PI) / Math.max(3, kids.length);
      const [dx, dy] = [Math.cos(angle), Math.sin(angle)];
      places.set(wp.symbol, { wp, x: x + dx * orbit, y: y + dy * orbit, orbit: 0, out: [dx, dy] });
    });
  }
  return places;
}

/** Where the ships parked at a place are drawn: beside it, outward from the parent. */
export function berth(place, r) {
  const [dx, dy] = place.out || [-0.72, 0.69];
  const d = r + 7;
  const to = (n) => `${(dx * (n - d)).toFixed(1)} ${(dy * (n - d)).toFixed(1)}`; // from the berth's own origin
  return { x: place.x + dx * d, y: place.y + dy * d, lead: `M${to(r + 1)}L${to(d - 3)}` };
}
