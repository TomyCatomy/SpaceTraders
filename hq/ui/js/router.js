// Hash routes: #/<page>/<id>?query.
import { useEffect, useState } from './lib.js';

export const PAGES = ['bridge', 'fleet', 'operations', 'markets', 'prospects', 'money', 'automation', 'health'];

export function parse(hash) {
  const [path, search] = hash.replace(/^#\/?/, '').split('?');
  const [first, ...rest] = path.split('/').filter(Boolean);
  const page = PAGES.includes(first) ? first : 'bridge';
  const id = rest.length ? rest.map(decodeURIComponent).join('/') : null;
  return { page, id, query: Object.fromEntries(new URLSearchParams(search || '')) };
}

export function href(page = 'bridge', id = null, query = null) {
  const path = page === 'bridge' && !id ? '' : page;
  const tail = id ? `/${encodeURIComponent(id)}` : '';
  const pairs = Object.entries(query || {}).filter(([, v]) => v !== null && v !== undefined && v !== '');
  const search = pairs.length ? `?${new URLSearchParams(pairs)}` : '';
  return `#/${path}${tail}${search}`;
}

/** `path`: '/fleet/X' or '#/fleet/X' (an href() result). */
export function go(path, { replace = false } = {}) {
  const hash = path.startsWith('#') ? path : `#${path}`;
  if (replace) location.replace(hash);
  else location.hash = hash;
}

export function useRoute() {
  const [route, setRoute] = useState(() => parse(location.hash));
  useEffect(() => {
    const changed = () => setRoute(parse(location.hash));
    window.addEventListener('hashchange', changed);
    changed();
    return () => window.removeEventListener('hashchange', changed);
  }, []);
  return route;
}
