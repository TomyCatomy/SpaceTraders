// Words both the Fleet and the Operations page use: symbols, errors and reasons as a person says them.
import { words } from '../../format.js';

/** "HALCYON-1A" -> "1A"; the callsign is in the masthead. */
export const shortShip = (symbol) => String(symbol).slice(String(symbol).lastIndexOf('-') + 1);

/** Ship numbers are hexadecimal: …9, A, …, F, 10, 11. */
export const shipNumber = (symbol) => parseInt(shortShip(symbol), 16);
export const byShip = (a, b) => shipNumber(a) - shipNumber(b) || String(a).localeCompare(String(b));

export const shipWords = (ship) => ({
  frame: words(String(ship.frame || '').replace(/^FRAME_/, '')),
  role: words(ship.registration_role),
});

/** A reason or error from HQ without URLs, class names and long waypoint symbols. */
export function plain(text) {
  if (!text) return '';
  let out = String(text).split('\n')[0]
    .replace(/\b[A-Z][a-z]+[A-Z][A-Za-z]*: |\b(Error|Exception): /g, '')
    .replace(/HTTPStatusError /g, '')
    .replace(/: Client error '.*$/g, '')
    .replace(/:? *\(error code (\d+)\)/g, ' (API error $1)')
    .replace(/\bX\d-[A-Z0-9]+-([A-Z0-9]+)\b/g, '$1')
    .replace(/\b(FAILED|DONE|CANCELLED)\b/g, (m) => m.toLowerCase())
    .replace(/\b[A-Z]+(_[A-Z0-9]+)+\b/g, (m) => words(m).toLowerCase())
    .replace(/\b[0-9a-f]{32}\b/g, 'another operation');
  out = out.replace(/^([a-z_]+) (failed|done|cancelled)/, (_, kind, how) => `${words(kind)} ${how}`);
  return out.charAt(0).toUpperCase() + out.slice(1);
}

/** Kind name -> its title, from /operations/kinds. */
export const kindTitle = (kinds, kind) => kinds?.find((k) => k.kind === kind)?.title || (kind ? words(kind) : '—');

export const STATUS_WORDS = {
  starting: 'Starting', running: 'Running', waiting: 'Waiting', paused: 'Paused', done: 'Done', failed: 'Failed',
  stopped: 'Stopped',
};
export const statusWord = (op) => (op.waiting_on?.parked ? 'Standing by' : STATUS_WORDS[op.status] || words(op.status));
export const isOver = (op) => ['done', 'failed', 'stopped'].includes(op.status);

/** An ApiError as a person reads it: no class names or actor ids, in the text and on the fix buttons. */
export function friendly(error) {
  if (!error) return null;
  const busy = /^.*?([A-Z0-9_]+)-([A-Z0-9]+) is (run|held) by .*$/s.exec(String(error.message).replace(/^\w+: /, ''));
  const ship = busy && `${busy[1]}-${busy[2]}`;
  const message = busy ? `${ship} is working in another operation. Take it out first.` : plain(error.message);
  const fix = (error.fix || []).map((f) => ({ ...f,
    label: f.label.replace(/\b[0-9a-f]{32}\b/g, 'its operation') }));
  return { status: error.status, code: error.code, message, fix };
}
