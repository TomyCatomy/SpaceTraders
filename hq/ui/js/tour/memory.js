// What this browser remembers of the tour: whether it was seen and the step it was left on. Read afresh each time,
// as other tabs write it too.
import { STEPS } from './steps.js';

export const KEY = 'hq.tour';
const session = {}; // what storage would not take

function stored() {
  try {
    const raw = localStorage.getItem(KEY);
    return raw === null ? { seen: false } : { seen: true, step: JSON.parse(raw)?.step };
  } catch {
    return { seen: true }; // no storage, or rubbish in it: do not ask again
  }
}

export function recall() {
  const { seen, step } = { ...stored(), ...session };
  return { seen, step: Number.isInteger(step) && step >= 0 && step < STEPS.length ? step : 0 };
}

export function remember(change) {
  try {
    localStorage.setItem(KEY, JSON.stringify({ ...recall(), ...change }));
  } catch {
    Object.assign(session, change); // kept for this session only
  }
}
