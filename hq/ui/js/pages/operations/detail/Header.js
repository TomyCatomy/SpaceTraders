// The title (renamable), state, why it waits, the last error, and pause, resume and stop.
import { send } from '../../../api.js';
import { ago, toMs } from '../../../format.js';
import { html, useState } from '../../../lib.js';
import { Button } from '../../../parts/Button.js';
import { ConfirmButton } from '../../../parts/ConfirmButton.js';
import { Mark, State } from '../../../parts/State.js';
import { toast } from '../../../parts/Toasts.js';
import { span } from '../data.js';
import { waitText } from '../StateCell.js';
import { isOver, plain, statusWord } from '../words.js';

function Title({ op }) {
  const [text, setText] = useState(null);
  const save = async (e) => {
    e.preventDefault();
    if (!text.trim() || text === op.title) return setText(null);
    try {
      await send('PATCH', `/operations/${op.id}`, { title: text.trim() });
      toast('Renamed');
      setText(null);
    } catch (error) {
      toast(error.message, 'alert');
    }
  };
  if (text === null) {
    return html`<div class="ops-title-row"><h1>${op.title}</h1>
      <${Button} small kind="quiet" onClick=${() => setText(op.title)}>Rename<//></div>`;
  }
  return html`<form class="ops-title-row" onSubmit=${save}>
    <input class="ops-rename" aria-label="Title" value=${text} maxlength="200" ref=${(el) => el && !el.dataset.f
      && (el.dataset.f = 1, el.focus())} onInput=${(e) => setText(e.target.value)}
      onKeyDown=${(e) => e.key === 'Escape' && setText(null)} />
    <${Button} small kind="primary" type="submit">Save title<//>
    <${Button} small onClick=${() => setText(null)}>Cancel<//>
  </form>`;
}

function Commands({ op }) {
  const [stopping, setStopping] = useState(false);
  if (isOver(op)) return null;
  const paused = op.status === 'paused';
  const toggle = async () => {
    try {
      await send('POST', `/operations/${op.id}/${paused ? 'resume' : 'pause'}`);
      toast(paused ? 'Operation resumed' : 'Operation paused', paused ? 'working' : 'held');
    } catch (error) {
      toast(error.message, 'alert');
    }
  };
  const stop = (release) => () => send('DELETE', `/operations/${op.id}${release ? '?release=true' : ''}`);
  return html`<div class="ops-commands">
    <${Button} onClick=${toggle}>${paused ? 'Resume' : 'Pause'}<//>
    <${Button} onClick=${() => setStopping(!stopping)} aria-expanded=${stopping ? 'true' : 'false'}>Stop…<//>
    ${stopping && html`<div class="ops-stop" role="group" aria-label="Stop this operation">
      <span class="muted">What happens to its ships?</span>
      <${ConfirmButton} label="Stop and hold ships" onConfirm=${stop(false)} done="Stopped, ships held" />
      <${ConfirmButton} label="Stop and release ships" onConfirm=${stop(true)} done="Stopped, ships released" />
    </div>`}
  </div>`;
}

export function Header({ op, kind, now }) {
  const reason = waitText(op);
  const parked = op.waiting_on?.parked;
  const since = op.waiting_on?.since || op.status_since;
  const when = isOver(op) && op.finished_at ? `, ended ${ago(op.finished_at, now)}`
    : since && !parked && ['paused', 'waiting'].includes(op.status) ? `, for ${span((now - toMs(since)) / 1000)}` : '';
  return html`<header class="ops-head">
    <${Title} op=${op} />
    <p class="ops-head-state">
      <${State} state=${parked ? 'idle' : op.status} label=${statusWord(op)} />
      <span class="dim">${kind?.title || ''}${when}</span>
    </p>
    ${reason && html`<p class="ops-why">${reason}</p>`}
    ${op.last_error && html`<p class="ops-error" role="alert"><${Mark} state="alert" /><span>Last error:
      ${' '}${plain(op.last_error)}</span></p>`}
    ${op.target?.message && html`<p class="ops-error"><${Mark} state="held" /><span>${plain(op.target.message)}</span></p>`}
    <${Commands} op=${op} />
  </header>`;
}
