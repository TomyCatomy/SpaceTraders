// Whether a ship meets a role's prerequisites, and why not, in words.
import { words } from '../../format.js';
import { byShip } from './words.js';

export function needsText(req = {}) {
  return [
    req.roles?.length && `${req.roles.map((r) => words(r).toLowerCase()).join(' or ')} ships`,
    req.frames?.length && req.frames.map((f) => words(f.replace('FRAME_', '')).toLowerCase()).join(' or '),
    ...(req.mounts || []).map((m) => `a ${words(m.replace('MOUNT_', '')).toLowerCase()}`),
    req.system && `in ${req.system}`,
    req.min_cargo_capacity && `a hold of ${req.min_cargo_capacity} or more`,
    req.min_fuel_capacity && `a tank of ${req.min_fuel_capacity} or more`,
    req.can_survey === true && 'a surveyor mount',
    req.can_survey === false && 'no surveyor mount',
  ].filter(Boolean).join(', ');
}

/** '' if the ship fits, else the reason. */
export function problem(ship, req = {}) {
  const has = (mount) => ship.mounts.some((m) => m.startsWith(mount));
  if (req.roles?.length && !req.roles.includes(ship.registration_role)) return `not a ${req.roles.map((r) =>
    words(r).toLowerCase()).join(' or ')}`;
  if (req.frames?.length && !req.frames.includes(ship.frame)) return 'wrong kind of ship';
  if ((req.mounts || []).some((m) => !has(m))) return 'missing a mount';
  if (req.system && ship.location.system !== req.system) return `not in ${req.system}`;
  if (ship.cargo.capacity < (req.min_cargo_capacity || 0)) return ship.cargo.capacity ? 'hold too small' : 'no hold';
  if (ship.fuel.capacity < (req.min_fuel_capacity || 0)) return 'tank too small';
  if (req.can_survey === true && !has('MOUNT_SURVEYOR')) return 'no surveyor mount';
  if (req.can_survey === false && has('MOUNT_SURVEYOR')) return 'has a surveyor mount';
  return '';
}

const ORDER = { idle: 0, held: 1, incoming: 3, working: 2 };
export const freeFirst = (ships) => [...ships].sort((a, b) => ORDER[a.state] - ORDER[b.state]
  || byShip(a.symbol, b.symbol));
