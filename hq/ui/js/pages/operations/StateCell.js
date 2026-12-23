// An operation's state in words, what it waits for and since when.
import { toMs } from '../../format.js';
import { html } from '../../lib.js';
import { State } from '../../parts/State.js';
import { span } from './data.js';
import { plain, statusWord } from './words.js';

export function waitText(op) {
  const reason = op.waiting_on?.reason || (op.status === 'failed' && op.outcome?.reason);
  return reason ? plain(reason) : '';
}

export function StateCell({ op, now }) {
  const reason = waitText(op);
  const since = op.waiting_on?.since && !op.waiting_on.parked ? span((now - toMs(op.waiting_on.since)) / 1000) : null;
  const state = op.waiting_on?.parked ? 'idle' : op.status;
  return html`<span class="ops-state" title=${reason || null}>
    <${State} state=${state} label=${statusWord(op)} />
    ${reason && !op.waiting_on?.parked && html`<span class="ops-reason">${reason}${since ? ` for ${since}` : ''}</span>`}
  </span>`;
}
