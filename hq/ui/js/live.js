// The one EventSource('/events'): the last events, the connection state and listeners.
import { useEffect, useState } from './lib.js';

const TYPES = ['snapshot', 'lagged', 'actor.started', 'actor.step', 'actor.paused', 'actor.resumed', 'actor.cancelled',
  'actor.updated', 'actor.finished', 'dispatcher.job_started', 'dispatcher.ship_backoff', 'dispatcher.ship_held',
  'dispatcher.ships_moved', 'dispatcher.allocation_failed', 'dispatcher.ship_handed'];
const KEEP = 300;
const listeners = new Set();
const watchers = new Set();
let source = null;
let events = []; // newest first, without snapshots
let connection = 'reconnecting';
let failures = 0;

function setConnection(next) {
  if (next === connection) return;
  connection = next;
  watchers.forEach((fn) => fn());
}

function receive(type, message) {
  let event;
  try {
    event = { ...JSON.parse(message.data), type, id: message.lastEventId };
  } catch {
    return;
  }
  if (type !== 'snapshot') {
    events = [event, ...events].slice(0, KEEP);
    watchers.forEach((fn) => fn());
  }
  listeners.forEach((fn) => fn(event));
}

function connect() {
  source = new EventSource('/events');
  source.onopen = () => { failures = 0; setConnection('live'); };
  source.onerror = () => {
    failures += 1;
    setConnection(failures >= 3 || !navigator.onLine ? 'offline' : 'reconnecting');
    if (source.readyState === EventSource.CLOSED) setTimeout(connect, Math.min(30000, 2000 * failures));
  };
  for (const type of TYPES) source.addEventListener(type, (message) => receive(type, message));
}

const start = () => source || connect();

/** Calls fn(event) for every message, snapshots included; returns the unsubscribe. */
export function onEvent(fn) {
  start();
  listeners.add(fn);
  return () => listeners.delete(fn);
}

function useWatched(read) {
  const [, setTick] = useState(0);
  useEffect(() => {
    start();
    const fn = () => setTick((n) => n + 1);
    watchers.add(fn);
    fn();
    return () => watchers.delete(fn);
  }, []);
  return read();
}

/** The last 300 events, newest first. */
export const useEvents = () => useWatched(() => events);
/** 'live' | 'reconnecting' | 'offline' */
export const useConnection = () => useWatched(() => connection);
