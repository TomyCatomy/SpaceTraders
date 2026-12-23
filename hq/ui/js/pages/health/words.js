// API endpoints, priorities and events in words.
import { lower, plain, sentence } from '../money/text.js';

const SENDERS = { cyclical: 'Supply cycles', direct_trade_supply: 'Supply runs', scout_probe: 'Market scouting',
  dispatcher: 'Automation', build_gate: 'Jump gate', contract_plan: 'Contracts', multi_ship: 'Ship pools',
  buy_ships: 'Ship purchases', supply_plan: 'Supply plans', stay: 'Waiting ships', travel: 'Trips' };
export const kindName = (kind) => SENDERS[kind] || sentence(lower(kind));

const READS = { '/systems/{system}/waypoints/{waypoint}/market': 'Read a market',
  '/systems/{system}/waypoints/{waypoint}/shipyard': 'Read a shipyard', '/my/agent': 'Read the agent', '/my/ships': 'List ships', '/my/ships/{ship}': 'Read a ship',
  '/my/contracts': 'List contracts' };
const ACTS = { purchase: 'Buy goods', sell: 'Sell goods', nav: 'Set flight mode', 'my ships': 'Buy a ship' };

export function endpoint({ method, endpoint: path }) {
  if (method === 'GET' && READS[path]) return READS[path];
  const last = path.split('/').filter((p) => p && !p.startsWith('{')).at(-1) || path;
  if (method === 'GET') return `Read ${lower(last).replace(/-/g, ' ')}`;
  if (path === '/my/ships') return 'Buy a ship';
  return ACTS[last] || sentence(lower(last).replace(/-/g, ' '));
}

export const source = (kind) => (kind ? kindName(kind) : 'Outside any operation');

export const BANDS = [{ key: 'critical', label: 'Urgent', below: 10 }, { key: 'income', label: 'Earning', below: 20 },
  { key: 'movement', label: 'Moving', below: 30 }, { key: 'background', label: 'Background', below: Infinity }];

/** {priority: count} -> counts per band, in BANDS order. */
export function banded(byPriority) {
  return BANDS.map((band, i) => Object.entries(byPriority || {}).reduce((sum, [p, n]) => (
    Number(p) < band.below && (i === 0 || Number(p) >= BANDS[i - 1].below) ? sum + n : sum), 0));
}

const path = (summary) => (summary || '').split(' > ')
  .map((part) => lower(part.split(':')[1] || part)).join(' › ');

const ship = (e) => e.claims?.filter((c) => c.startsWith('ship:')).map((c) => c.slice(5)) || [];

export function who(e, byId) {
  if (e.type?.startsWith('dispatcher.') || e.kind === 'dispatcher') return { name: 'Automation', ships: [] };
  const op = byId.get(e.actor_id) || byId.get(e.parent_id);
  return { name: op?.title || (e.kind ? kindName(e.kind) : 'HQ'), op, ships: ship(e).slice(0, 2) };
}

function failure(e) {
  return e.last_error ? `: ${plain(e.last_error)}` : '';
}

/** What happened, and a signal tone if it needs one. */
export function what(e, byId) {
  const d = e.detail || {};
  const title = (id) => byId.get(id)?.title || 'an operation';
  const list = (v) => [v].flat().filter(Boolean).join(', ');
  switch (e.type) {
    case 'actor.started': return [e.resumed ? 'Picked up again after a restart' : 'Started'];
    case 'actor.paused': return ['Paused', 'held'];
    case 'actor.resumed': return ['Resumed'];
    case 'actor.cancelled': return ['Told to stop'];
    case 'actor.updated': return ['Settings changed'];
    case 'actor.finished':
      if (e.status === 'FAILED') return [`Failed${failure(e)}`, 'alert'];
      return [e.status === 'CANCELLED' ? 'Stopped' : 'Finished'];
    case 'actor.step':
      if (e.failures > 0) return [`Step failed (${e.failures} in a row)${failure(e)}`, 'alert'];
      return [sentence(path(e.summary)) || 'Step'];
    case 'dispatcher.job_started': return [`Gave ${d.ship} a ${lower(d.job_kind || d.job || 'new')} job`];
    case 'dispatcher.ship_backoff': return [`${d.ship}'s job failed; trying again later`, 'held'];
    case 'dispatcher.ship_held': return [`Holding ${d.ship} until its job is changed`, 'held'];
    case 'dispatcher.ships_moved': return [`Moved ${list(d.ships)} to ${title(d.to)}`];
    case 'dispatcher.allocation_failed': return [`Could not move ${list(d.ships)}: ${plain(d.error)}`, 'alert'];
    case 'dispatcher.ship_handed': return [`Handed ${d.ship} over to ${title(d.actor_id)}`];
    case 'lagged': return [`${d.dropped ?? 'Some'} events were missed`, 'held'];
    default: return [sentence(lower(e.type))];
  }
}
