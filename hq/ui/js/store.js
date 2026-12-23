// Resources read from the API: shared per URL, polled while used and visible, reloaded on live events.
import { get, url } from './api.js';
import { useEffect, useRef, useState } from './lib.js';
import { onEvent } from './live.js';
import { Resource } from './resource.js';

const resources = new Map();

function resource(key) {
  if (!resources.has(key)) resources.set(key, new Resource(() => get(key)));
  return resources.get(key);
}

const used = () => [...resources.values()].filter((r) => r.users.size);

/** Reload every resource in use whose URL starts with `prefix`. */
export function invalidate(prefix = '') {
  for (const [key, r] of resources) if (key.startsWith(prefix) && r.users.size) r.soon();
}

window.addEventListener('hq:changed', () => invalidate());
document.addEventListener('visibilitychange', () => used().forEach((r) => r.visibility()));
let connected = false;
onEvent((event) => {
  if (event.type === 'snapshot' || event.type === 'lagged') {
    if (connected) invalidate(); // events were missed: read again
    connected = true;
  } else used().forEach((r) => r.event(event));
});

const IDLE = { data: null, error: null, unread: false, loading: false, reload: () => {} };

/**
 * `path` null: nothing. `every`: poll interval in ms. `on`: event types (a trailing * matches a prefix) or a
 * function (event) => boolean that reload it.
 */
export function useResource(path, params, { every, on } = {}) {
  const key = path ? url(path, params) : null;
  const [, setTick] = useState(0);
  const latest = useRef(on);
  latest.current = on; // a function may close over values of this render
  useEffect(() => {
    if (!key) return undefined;
    const user = { every, get on() { return latest.current; }, changed: () => setTick((n) => n + 1) };
    return resource(key).use(user);
  }, [key, every]);
  return key ? resource(key).view() : IDLE;
}
