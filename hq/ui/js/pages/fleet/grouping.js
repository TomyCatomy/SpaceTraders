// How the table groups and searches the ships.
import { html } from '../../lib.js';
import { words } from '../../format.js';
import { State } from '../../parts/State.js';
import { href } from '../../router.js';
import { kindTitle, shipWords } from '../operations/words.js';
import { STATES } from './Bar.js';

const count = (n) => `${n} ship${n === 1 ? '' : 's'}`;

export function matches(ship, search, { byId, kinds }) {
  const text = search.trim().toLowerCase();
  if (!text) return true;
  const op = byId.get(ship.operation_id);
  const { frame, role } = shipWords(ship);
  return [ship.symbol, ship.location.waypoint, frame, role, ship.role, ship.state, op?.title,
    ship.operation_kind && kindTitle(kinds, ship.operation_kind)].some((v) => v?.toLowerCase().includes(text));
}

export function grouping(group, { byId, kinds }) {
  if (group === 'none') return { order: (rows) => rows };
  const byState = group === 'state';
  const key = byState ? (s) => s.state : (s) => s.operation_id || '';
  const rank = byState ? (s) => STATES.indexOf(s.state)
    : (s) => (s.operation_id ? byId.get(s.operation_id)?.title || s.operation_id : '\uffff');
  const order = (rows) => [...rows].sort((a, b) => (byState ? rank(a) - rank(b)
    : rank(a).localeCompare(rank(b))));
  const groupLabel = (id, members) => {
    if (byState) return html`<${State} state=${id} label=${`${words(id)}, ${count(members.length)}`} />`;
    if (!id) return html`Not in an operation <span class="dim">${count(members.length)}</span>`;
    const title = byId.get(id)?.title || kindTitle(kinds, members[0].operation_kind);
    return html`<a href=${href('operations', id)}>${title}</a>
      <span class="dim"> ${kindTitle(kinds, members[0].operation_kind)}, ${count(members.length)}</span>`;
  };
  return { groupBy: key, groupLabel, order };
}
