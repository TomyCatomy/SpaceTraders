// While the tour shows: the page is inert, focus stays in the panel, and arrows and Escape drive it (up and down scroll a long text).
import { useEffect, useLayoutEffect, useRef } from '../lib.js';

const primary = (panel) => panel.querySelector('[data-primary]').focus({ preventScroll: true });

function trap(e, panel) {
  const stops = [...panel.querySelectorAll('button:not(:disabled)')];
  const at = stops.indexOf(document.activeElement);
  const next = at < 0 ? 0 : (at + (e.shiftKey ? -1 : 1) + stops.length) % stops.length;
  stops[next].focus({ preventScroll: true });
}

export function useModal(panel, index, actions) {
  const latest = useRef(actions);
  latest.current = actions;
  useLayoutEffect(() => { // at once: a key pressed as the panel appears must count
    const behind = [...document.querySelectorAll('.skip, .masthead, main')];
    behind.forEach((el) => { el.inert = true; });
    document.body.classList.add('touring');
    const key = (e) => {
      if (e.altKey || e.ctrlKey || e.metaKey) return;
      const run = { Escape: 'leave', ArrowLeft: 'back', ArrowRight: 'next' }[e.key];
      const scroll = { ArrowUp: -40, ArrowDown: 40 }[e.key];
      if (!run && !scroll && e.key !== 'Tab') return;
      e.preventDefault();
      e.stopPropagation(); // the page's own Escape and arrows stay out of it
      if (run) latest.current[run]();
      else if (scroll) panel.current.querySelector('.tour-body').scrollBy(0, scroll);
      else trap(e, panel.current);
    };
    const stray = (e) => !panel.current.contains(e.target) && primary(panel.current);
    window.addEventListener('keydown', key, true);
    document.addEventListener('focusin', stray);
    return () => {
      behind.forEach((el) => { el.inert = false; });
      document.body.classList.remove('touring');
      window.removeEventListener('keydown', key, true);
      document.removeEventListener('focusin', stray);
    };
  }, []);
  useEffect(() => { // a button that went away or went grey must not take the focus with it
    const held = document.activeElement;
    if (!panel.current.contains(held) || held === panel.current || held.disabled) primary(panel.current);
  }, [index]);
}
