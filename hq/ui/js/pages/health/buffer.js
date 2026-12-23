// The log's own memory: routine steps must not push the rarer events out.
import { useEffect, useRef, useState } from '../../lib.js';
import { onEvent } from '../../live.js';

const KEEP = { notable: 300, steps: 300 };
const routine = (e) => e.type === 'actor.step' && !(e.failures > 0);

/** {notable, steps}: newest first. Re-renders at most twice a second. */
export function useLog() {
  const store = useRef({ notable: [], steps: [] });
  const [, setTick] = useState(0);
  useEffect(() => {
    let timer = null;
    const off = onEvent((e) => {
      if (e.type === 'snapshot') return;
      const key = routine(e) ? 'steps' : 'notable';
      store.current[key] = [e, ...store.current[key]].slice(0, KEEP[key]);
      timer ||= setTimeout(() => { timer = null; setTick((n) => n + 1); }, 500);
    });
    return () => { off(); clearTimeout(timer); };
  }, []);
  return store.current;
}
