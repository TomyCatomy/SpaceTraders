// HQ's messages and symbols as plain words (shared by the Money, Automation and Health pages).
import { credits } from '../../format.js';
import { useResource } from '../../store.js';

const KINDS = { PURCHASE: 'Goods bought', SELL: 'Goods sold', SHIP_PURCHASE: 'Ships bought',
  CONTRACT: 'Contract payments', JUMP: 'Jump antimatter', REFUEL: 'Fuel', REPAIR: 'Repairs', SCRAP: 'Ships scrapped' };

export const lower = (s) => String(s).replace(/_/g, ' ').toLowerCase();
export const sentence = (s) => (s ? s.charAt(0).toUpperCase() + s.slice(1) : s);
/** The ledger's `good` of a contract payment is the contract's id, not a good. */
export const isGood = (symbol) => /^[A-Z]+(_[A-Z]+)*$/.test(symbol || '');
export const ledgerKind = (k) => KINDS[k] || sentence(lower(k || 'other'));

/** A message of HQ's without ids, links, exception names, ENUM_NAMES or full waypoint symbols. */
export function plain(text) {
  if (!text) return '';
  return sentence(String(text)
    .split('\n')[0]
    .replace(/ for url '[^']*'/g, '')
    .replace(/\b\w*(Error|Failed|Exception):\s*/g, '')
    .replace(/\s*\(error code (\d+)\)/g, ' (code $1)')
    .replace(/Client error '(\d+) ([^']*)'/g, 'the server refused it ($1 $2)')
    .replace(/\b[0-9a-f]{32}\b/g, 'another operation')
    .replace(/\b\d{4}-\d\d-\d\dT(\d\d:\d\d)[\d:.+Z-]*/g, '$1 UTC')
    .replace(/\bX\d+-[A-Z0-9]+-([A-Z0-9]+)\b/g, '$1')
    .replace(/(?<![-\w])[A-Z]{3,}(?:_[A-Z0-9]+)+(?![-\w])|(?<![-\w/])(?!COSMIC)[A-Z]{4,}(?![-\w])/g, lower)
    .replace(/(?<![-\w])\d{5,}(?![-\w])/g, (n) => credits(Number(n)))
    .replace(/->/g, '→'));
}

/** Operation id -> operation, finished ones included. */
export function useOperations() {
  const { data } = useResource('/operations', { finished: true },
    { every: 30000, on: ['actor.started', 'actor.finished', 'actor.updated', 'dispatcher.*'] });
  return { list: data || [], byId: new Map((data || []).map((o) => [o.id, o])) };
}
