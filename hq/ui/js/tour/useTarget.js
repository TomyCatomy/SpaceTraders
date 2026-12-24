// Waits for a step's target, scrolls it into view and follows it through layout changes, scrolling and resizing.
import { useEffect, useState } from '../lib.js';
import { align, measure } from './place.js';

const WAIT = 2500; // ms for the target before the fallback, or no mark
const SETTLE = 1500; // ms in which a layout that is still moving is scrolled after

const visible = (name) => name && [...document.querySelectorAll(`[data-tour="${name}"]`)]
  .find((el) => el.getBoundingClientRect().width > 0 && el.getBoundingClientRect().height > 0);

export function useTarget(step, panel) {
  const [found, setFound] = useState({ step: null, seeking: true });
  useEffect(() => {
    const since = performance.now();
    let [frame, el, until, size, last] = [0, null, 0, '', ''];
    const theirs = () => { until = 0; }; // the user scrolls: leave the page where they put it
    const tick = (now) => {
      const late = now - since > WAIT;
      const next = visible(step.target) || (late ? visible(step.fallback) : null) || null;
      const view = `${window.innerWidth}x${window.innerHeight} ${panel.current?.offsetHeight}`;
      if (next !== el) window.scrollTo(0, 0);
      if (next !== el || view !== size) until = now + SETTLE;
      [el, size] = [next, view];
      if (el && now < until) align(el, panel.current);
      const lacking = !visible(step.needs || step.target); // then the step's fallbackText says it
      const state = { step, seeking: !el && !late, lacking, ...measure(el, panel.current) };
      const key = JSON.stringify([state.seeking, lacking, state.rect, state.view]);
      if (key !== last) setFound(state);
      last = key;
      frame = requestAnimationFrame(tick);
    };
    frame = requestAnimationFrame(tick);
    window.addEventListener('wheel', theirs, { passive: true });
    window.addEventListener('touchmove', theirs, { passive: true });
    return () => {
      cancelAnimationFrame(frame);
      window.removeEventListener('wheel', theirs);
      window.removeEventListener('touchmove', theirs);
    };
  }, [step]);
  return found;
}
