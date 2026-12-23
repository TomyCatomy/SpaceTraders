// The server's time (offset taken from the Date header) and one shared ticker per interval.
import { useEffect, useState } from './lib.js';

let offset = 0;
const tickers = new Map(); // interval -> { timer, listeners }

export function noteServerDate(header) {
  const at = header && Date.parse(header);
  if (!at) return;
  const next = at + 500 - Date.now(); // the header has whole seconds
  if (Math.abs(next - offset) > 1000) offset = next;
}

export const serverNow = () => Date.now() + offset;

function subscribe(ms, fn) {
  let ticker = tickers.get(ms);
  if (!ticker) {
    ticker = { listeners: new Set() };
    ticker.timer = setInterval(() => !document.hidden && ticker.listeners.forEach((f) => f()), ms);
    tickers.set(ms, ticker);
  }
  ticker.listeners.add(fn);
  return () => {
    ticker.listeners.delete(fn);
    if (!ticker.listeners.size) {
      clearInterval(ticker.timer);
      tickers.delete(ms);
    }
  };
}

/** The server's time in ms, re-rendering the caller every `ms`. */
export function useNow(ms = 1000) {
  const [, setTick] = useState(0);
  useEffect(() => subscribe(ms, () => setTick((n) => n + 1)), [ms]);
  return serverNow();
}
