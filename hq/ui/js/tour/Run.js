// One run of the tour: the step shown, its route, its mark and panel, and the way out.
import { html, useEffect, useLayoutEffect, useRef, useState } from '../lib.js';
import { go, parse } from '../router.js';
import { useModal } from './modal.js';
import { focusOpener } from './opener.js';
import { Panel } from './Panel.js';
import { contain, layout } from './place.js';
import { remember } from './memory.js';
import { restoreScroll } from './restore.js';
import { STEPS } from './steps.js';
import { useTarget } from './useTarget.js';
import { Veil } from './Veil.js';

const same = (a, b) => JSON.stringify(parse(a)) === JSON.stringify(parse(b));

export function Run({ first, origin, scroll, onEnd }) {
  const [index, setIndex] = useState(first);
  const panel = useRef(null);
  const expected = useRef(STEPS[first].route);
  const kept = useRef(null); // the panel stays where it is while the next target is looked for
  const step = STEPS[index];
  const found = useTarget(step, panel);

  const end = (step, restore = true) => {
    remember({ step });
    onEnd();
    if (restore) {
      go(origin, { replace: true });
      restoreScroll(scroll);
    }
    requestAnimationFrame(focusOpener);
  };
  const show = (next) => next >= 0 && next < STEPS.length && setIndex(next);

  useEffect(() => {
    expected.current = step.route;
    remember({ step: index });
    go(step.route, { replace: true });
  }, [index]);
  useEffect(() => {
    const moved = () => !same(location.hash, expected.current) && end(panel.current.dataset.step | 0, false);
    window.addEventListener('hashchange', moved);
    return () => window.removeEventListener('hashchange', moved);
  }, []);
  useModal(panel, index, { leave: () => end(index), back: () => show(index - 1), next: () => show(index + 1) });
  useLayoutEffect(() => contain(panel.current)); // whatever it now says, all of it is in the window

  const now = found.step === step && !found.seeking;
  const at = now ? layout(found) : null;
  if (at) kept.current = at.style;
  return html`
    <${Veil} hole=${at?.hole} seeking=${!at} />
    <${Panel} panel=${panel} index=${index} lacking=${now && found.lacking} style=${at ? at.style : kept.current} resumed=${first > 0}
      onBack=${() => show(index - 1)} onNext=${() => (index === STEPS.length - 1 ? end(0) : show(index + 1))}
      onLeave=${() => end(index)} onRestart=${() => show(0)} />`;
}
