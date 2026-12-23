// Where a chart coordinate lands on screen: polar around the star, radially compressed or true to scale.
export const EXPONENT = 0.55;

export function projection({ width, height }, view, rmax, mode) {
  const base = Math.max(60, Math.min(width, height) / 2 - 24);
  const R = base * view.k;
  const cx = width / 2 + view.tx;
  const cy = height / 2 + view.ty;
  const scale = (r) => (mode === 'true' ? r / rmax : (r / rmax) ** EXPONENT);
  const at = (x, y) => {
    const r = Math.hypot(x, y);
    const f = r ? (scale(r) * R) / r : 0;
    return [cx + x * f, cy + y * f];
  };
  return { cx, cy, R, rmax, mode, width, height, k: view.k, at, radius: (r) => scale(r) * R };
}

/** A straight flight in space is a curve on the compressed chart: its points from share `a` to share `b`. */
export function flight(proj, from, to, a = 0, b = 1, parts = 64) {
  const n = Math.max(1, Math.ceil(parts * (b - a)));
  const points = [];
  for (let i = 0; i <= n; i += 1) {
    const t = a + ((b - a) * i) / n;
    points.push(proj.at(from.x + (to.x - from.x) * t, from.y + (to.y - from.y) * t));
  }
  return points;
}

export const path = (points) => points.map(([x, y], i) => `${i ? 'L' : 'M'}${x.toFixed(1)} ${y.toFixed(1)}`).join('');

/** The distances that get a ring; fewer on a small chart. */
export function ringsFor({ rmax, mode, R, k }) {
  const small = R / k < 220;
  const all = mode === 'true' ? (small ? [200, 400, 600, 800] : [100, 200, 300, 400, 500, 600, 800])
    : (small ? [50, 200, 400, 800] : [25, 50, 100, 200, 400, 800]);
  return all.filter((r) => r < rmax * 0.96);
}
