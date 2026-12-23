// What a ready-made request (RequestView) means: the page a GET opens, and whether it must be confirmed.
import { href } from '../router.js';

const PAGES = [
  [/^\/(?:fleet\/)?ships\/([^/?]+)/, 'fleet'], [/^\/fleet/, 'fleet'],
  [/^\/operations\/([^/?]+)/, 'operations'], [/^\/markets\/([^/?]+)/, 'markets'], [/^\/shipyards/, 'markets'],
  [/^\/(?:budget|ledger)/, 'money'], [/^\/automation/, 'automation'], [/^\/(?:prospects|opportunities)/, 'prospects'],
  [/^\/(?:health|stalled|actors|outcomes)/, 'health'],
];

export function pageFor(path) {
  for (const [pattern, page] of PAGES) {
    const match = path.match(pattern);
    if (match) return href(page, match[1] && match[1] !== 'kinds' ? decodeURIComponent(match[1]) : null);
  }
  return href('operations');
}

/** Whether running it stops, sells, buys or takes ships away. */
export function destructive({ method, path, body }) {
  if (method === 'DELETE') return true;
  return /\/(remove|move|stop|cancel|sell|buy|purchase|jettison)\b/.test(path)
    || /"(buy|take|release)":/.test(JSON.stringify(body || {}));
}

export const capital = (text) => text.charAt(0).toUpperCase() + text.slice(1);
