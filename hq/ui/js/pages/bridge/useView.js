// Zoom and pan of the chart: wheel and pinch at the pointer, drag, buttons and keys.
import { useCallback, useEffect, useRef, useState } from '../../lib.js';

const HOME = { k: 1, tx: 0, ty: 0 };
const clamp = (k) => Math.min(16, Math.max(0.8, k));

/** Zoom by `factor` keeping the point (px, py), measured from the box's centre, where it is. */
function zoomed(v, factor, px = 0, py = 0) {
  const k = clamp(v.k * factor);
  const f = k / v.k;
  return { k, tx: px - (px - v.tx) * f, ty: py - (py - v.ty) * f };
}

export function useView(ref, onClick, key) {
  const [view, setView] = useState(HOME);
  const pointers = useRef(new Map());
  const travel = useRef(0);
  useEffect(() => setView(HOME), [key]);
  const zoom = useCallback((factor) => setView((v) => zoomed(v, factor)), []);
  const fit = useCallback(() => setView(HOME), []);
  const local = (e) => {
    const box = ref.current.getBoundingClientRect();
    return [e.clientX - box.left - box.width / 2, e.clientY - box.top - box.height / 2];
  };
  useEffect(() => {
    const el = ref.current;
    const wheel = (e) => {
      e.preventDefault();
      const [x, y] = local(e);
      setView((v) => zoomed(v, Math.exp(-e.deltaY * (e.ctrlKey ? 0.01 : 0.0016)), x, y));
    };
    el.addEventListener('wheel', wheel, { passive: false });
    return () => el.removeEventListener('wheel', wheel);
  }, []);

  function move(e) {
    const last = pointers.current.get(e.pointerId);
    if (!last) return;
    const now = local(e);
    const others = [...pointers.current].filter(([id]) => id !== e.pointerId).map(([, p]) => p);
    pointers.current.set(e.pointerId, now);
    travel.current += Math.hypot(now[0] - last[0], now[1] - last[1]);
    if (travel.current < 4) return;
    if (!ref.current.hasPointerCapture(e.pointerId)) ref.current.setPointerCapture(e.pointerId);
    if (others.length) {
      const [ox, oy] = others[0];
      const factor = Math.hypot(now[0] - ox, now[1] - oy) / (Math.hypot(last[0] - ox, last[1] - oy) || 1);
      setView((v) => zoomed(v, factor, (now[0] + ox) / 2, (now[1] + oy) / 2));
    } else setView((v) => ({ ...v, tx: v.tx + now[0] - last[0], ty: v.ty + now[1] - last[1] }));
  }
  const end = (e) => pointers.current.delete(e.pointerId);
  const handlers = {
    onPointerDown: (e) => {
      if (!pointers.current.size) travel.current = 0;
      pointers.current.set(e.pointerId, local(e));
    },
    onPointerMove: move, onPointerUp: end, onPointerCancel: end,
    onClick: (e) => travel.current < 4 && onClick(e),
    onKeyDown: (e) => {
      const pan = { ArrowLeft: [40, 0], ArrowRight: [-40, 0], ArrowUp: [0, 40], ArrowDown: [0, -40] }[e.key];
      if (pan) setView((v) => ({ ...v, tx: v.tx + pan[0], ty: v.ty + pan[1] }));
      else if (e.key === '+' || e.key === '=') zoom(1.4);
      else if (e.key === '-') zoom(1 / 1.4);
      else if (e.key === '0') fit();
      else return;
      e.preventDefault();
    },
  };
  return { view, zoom, fit, handlers };
}
