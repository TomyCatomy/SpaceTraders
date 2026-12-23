// A state as shape + word, in its signal colour.
import { html } from '../lib.js';
import { words } from '../format.js';

const ALIASES = {
  running: 'working', starting: 'incoming', in_transit: 'incoming', waiting: 'held', paused: 'held',
  failed: 'alert', stalled: 'alert', done: 'idle', stopped: 'idle', cancelled: 'idle',
};
const SHAPES = {
  working: html`<circle cx="5" cy="5" r="4.5" />`,
  incoming: html`<path d="M1 0.5 10 5 1 9.5Z" />`,
  held: html`<path d="M1.5 1h2.5v8H1.5zM6 1h2.5v8H6z" />`,
  alert: html`<path d="M5 0 10 5 5 10 0 5Z" />`,
  idle: html`<circle class="hollow" cx="5" cy="5" r="3.75" />`,
};

/** The signal ('working' | 'incoming' | 'held' | 'alert' | 'idle') of a state or operation status. */
export const signalOf = (state) => (SHAPES[state] ? state : ALIASES[state] || 'idle');

export function Mark({ state }) {
  const signal = signalOf(state);
  return html`<svg class="mark tone-${signal}" viewBox="0 0 10 10" width="10" height="10" aria-hidden="true">
    ${SHAPES[signal]}</svg>`;
}

export function State({ state, label }) {
  return html`<span class="state"><${Mark} state=${state} /><span>${label ?? words(state)}</span></span>`;
}
