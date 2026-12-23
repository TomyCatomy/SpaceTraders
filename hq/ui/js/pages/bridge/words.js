// Plain words for API messages, waypoint types and what a ship is doing.
import { credits, time, waypoint, words } from '../../format.js';

/** An attention message without timestamps, exception names, URLs and full symbols. */
export function plain(message) {
  let text = String(message).split('\n')[0]
    .replace(/\d{4}-\d\d-\d\dT[\d:.]+(Z|[+-]\d\d:\d\d)?/g, (at) => time(at))
    .replace(/\b\d{5,}\b/g, (n) => credits(Number(n)))
    .replace(/\b(ChildFailed|HTTPStatusError|\w+Error|\w+Exception):\s*/g, '')
    .replace(/\s*\b\w+Error\b/g, '')
    .replace(/\s*(Client|Server) error .*$/g, '')
    .replace(/:?\s*\(error code (\d+)\):?/g, ' (game error $1)')
    .replace(/:\s*$/, '')
    .replace(/\bX\d+-[A-Z0-9]+-([A-Z0-9]+)\b/g, '$1')
    .replace(': below target:', ' is below target:')
    .trim();
  text = text.replace(/^([a-z_]+) \(/, (_, k) => `${words(k)} (`);
  return text.charAt(0).toUpperCase() + text.slice(1);
}

export const TYPES = {
  PLANET: 'Planet', GAS_GIANT: 'Gas giant', MOON: 'Moon', ORBITAL_STATION: 'Orbital station', ASTEROID: 'Asteroid',
  ENGINEERED_ASTEROID: 'Engineered asteroid', ASTEROID_BASE: 'Asteroid base', FUEL_STATION: 'Fuel station',
  JUMP_GATE: 'Jump gate',
};
export const typeName = (type) => TYPES[type] || words(type);

export function doing(ship, moving) {
  const place = waypoint(ship.waypoint);
  const where = moving ? `flying to ${place}` : `${ship.nav.status === 'DOCKED' ? 'docked' : 'waiting'} at ${place}`;
  if (ship.state === 'held') return `Held by you, ${where}. ${ship.held_reason ? words(ship.held_reason) : ''}`.trim();
  if (ship.state === 'incoming') return `Being handed over, ${where}.`;
  if (ship.state === 'idle') return `Idle, ${where}. No operation has it.`;
  const part = ship.role && !['ship', 'member', 'borrowed'].includes(ship.role) ? `, as ${words(ship.role).toLowerCase()}` : '';
  return `${ship.title || 'Working'}${part}: ${where}.`;
}
