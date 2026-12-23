// One prospect as the list shows it: the rate, the sentence, and the figures of the three columns.
import { credits, duration, good } from '../../format.js';

const age = (s) => (s == null ? '—' : s < 60 ? 'under 1 min' : duration(s - (s % 60)).replace(/ 0 (s|min|h)$/, ''));

export function tradeItem(r, ship) {
  const p = r.plan;
  const first = ship && r.first_cycle_per_hour != null;
  return {
    key: `trade:${p.good}:${p.buy_market}:${p.sell_market}`, kind: 'trade', raw: r,
    rate: ship ? r.first_cycle_per_hour : r.credits_per_hour,
    unit: first ? 'an hour, first round' : 'an hour',
    markets: [p.buy_market, p.sell_market],
    title: (name) => `${good(p.good)}: buy at ${name(p.buy_market)}, sell at ${name(p.sell_market)}`,
    notes: [
      first && (r.reach_seconds ? `${duration(r.reach_seconds)} to get there` : `${ship} is already there`),
      r.jumps > 0 && `${r.jumps} ${r.jumps > 1 ? 'jumps' : 'jump'}`,
    ].filter(Boolean),
    cells: [duration(r.cycle_seconds), credits(r.credits_per_trip), age(r.data_age_seconds)],
  };
}

export const saleMode = (s) => (s.here_credits_per_hour != null
  && s.here_credits_per_hour >= (s.credits_per_hour ?? -Infinity) ? 'here' : 'transport');

export function extractionItem(s) {
  const here = saleMode(s) === 'here';
  const verb = s.mode === 'SIPHON' ? 'Siphon' : 'Mine';
  return {
    key: `extraction:${s.waypoint}`, kind: 'extraction', raw: s, rate: s.best_credits_per_hour,
    unit: 'an hour per drone', markets: [s.waypoint],
    title: (name) => `${verb} at ${name(s.waypoint)}, ${here ? 'sell on the spot' : 'haul to market'}`,
    notes: [`per drone, ${s.source === 'measured' ? 'measured' : 'estimated'}`],
    cells: [`${credits(s.units_per_hour)} units/h`,
      s.payback_hours > 0 ? `pays back in ${duration(s.payback_hours * 3600).replace(/ \d+ (s|min)$/, '')}` : '—',
      age(s.data_age_seconds)],
  };
}
