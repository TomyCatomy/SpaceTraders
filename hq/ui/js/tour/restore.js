// Puts the page back where it was scrolled, once it is tall enough again, unless the user takes over.
const HELD = 20; // frames the position must hold, past any late scroll
const LIMIT = 3000; // ms to wait for the page to draw
const TAKEOVER = ['wheel', 'touchstart', 'pointerdown', 'keydown'];

export function restoreScroll([x, y]) {
  const since = performance.now();
  let held = 0;
  let over = false;
  const stop = () => {
    over = true;
    TAKEOVER.forEach((type) => window.removeEventListener(type, stop, true));
  };
  const tick = (now) => {
    if (over) return;
    window.scrollTo(x, y);
    held = Math.abs(window.scrollY - y) < 2 ? held + 1 : 0;
    if (held < HELD && now - since < LIMIT) requestAnimationFrame(tick);
    else stop();
  };
  TAKEOVER.forEach((type) => window.addEventListener(type, stop, { capture: true, passive: true }));
  requestAnimationFrame(tick);
}
