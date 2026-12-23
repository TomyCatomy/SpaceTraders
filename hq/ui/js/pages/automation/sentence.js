// A rule read out: which ships (match), what happens to them (do) and the guards (limits).
import { lower } from '../money/text.js';

const ROLES = { SATELLITE: 'probes', HAULER: 'haulers', EXCAVATOR: 'mining drones', COMMAND: 'command ships',
  TRANSPORT: 'shuttles', SURVEYOR: 'surveyors', REFINERY: 'refinery ships', EXPLORER: 'explorers' };
const FRAMES = { FRAME_PROBE: 'probes', FRAME_DRONE: 'drones', FRAME_LIGHT_FREIGHTER: 'light freighters',
  FRAME_HEAVY_FREIGHTER: 'heavy freighters', FRAME_FRIGATE: 'frigates', FRAME_SHUTTLE: 'shuttles',
  FRAME_MINER: 'mining ships' };

export const roleName = (r) => ROLES[r] || `${lower(r)} ships`;
export const frameName = (f) => FRAMES[f] || `${lower(f.replace(/^FRAME_/, ''))} ships`;
export const either = (list) => (list.length > 1 ? `${list.slice(0, -1).join(', ')} or ${list.at(-1)}` : list[0]);

export function subject(match = {}) {
  const { roles = [], frames = [], ships = [], system, min_cargo_capacity: cargo } = match;
  const kinds = [...roles.map(roleName), ...(roles.length ? [] : frames.map(frameName))];
  let text = ships.length ? either(ships) : `Idle ${either(kinds) || 'ships'}`;
  if (ships.length && (roles.length || frames.length)) text += ` (if among ${either([...kinds])})`;
  if (roles.length && frames.length) text += ` on ${either(frames.map(frameName))} frames`;
  if (system) text += ` in ${system.replace(/^X\d+-/, '')}`;
  if (cargo != null) text += ` with at least ${cargo} cargo`;
  return ships.length ? `${text}, when idle` : text;
}

/** `titles`: kind -> title; `operations`: id -> operation. */
export function action({ join, start, hold, else_start: other }, titles, operations) {
  const name = (kind) => (titles.get(kind) || lower(kind)).toLowerCase();
  if (hold) return 'hold: no later rule gives work';
  const some = (kind) => `${/^[aeiou]/.test(name(kind)) ? 'an' : 'a'} ${name(kind)} operation`;
  if (start) return `start ${some(start.kind)}${start.pool ? ' others can join' : ''}`;
  if (!join) return 'nothing';
  let text = join.operation ? `join ${operations.get(join.operation)?.title || 'an operation that has ended'}`
    : `join a running ${name(join.kind)} operation`;
  if (join.role) text += ` as ${lower(join.role)}`;
  if (join.same_system) text += ' in the same system';
  if (other) text += `, or start one if none can take them`;
  return text;
}

export function guards(limits = {}) {
  const plural = (n, word) => `${n} ${word}${n === 1 ? '' : 's'}`;
  return [limits.max_members && `at most ${plural(limits.max_members, 'ship')} per operation`,
    limits.max_operations && `at most ${plural(limits.max_operations, 'operation')} at once`,
    limits.max_per_hour && `at most ${plural(limits.max_per_hour, 'start')} an hour`].filter(Boolean).join(', ');
}

export const nameOf = (rule) => rule.name || `Unnamed rule ${rule.id}`;
