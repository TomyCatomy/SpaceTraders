// Short messages about what just happened: toast(text, tone).
import { html, useEffect, useState } from '../lib.js';
import { Mark } from './State.js';

let list = [];
let next = 1;
let changed = () => {};

function drop(id) {
  list = list.filter((t) => t.id !== id);
  changed();
}

/** `tone`: a signal ('working' default, 'alert' for errors, 'held', 'idle'). */
export function toast(text, tone = 'working') {
  const id = next++;
  list = [...list, { id, text, tone }].slice(-4);
  changed();
  setTimeout(() => drop(id), tone === 'alert' ? 10000 : 5000);
}

export function Toasts() {
  const [, setTick] = useState(0);
  useEffect(() => { changed = () => setTick((n) => n + 1); }, []);
  return html`<div class="toasts" role="status" aria-live="polite">
    ${list.map((t) => html`<div class="toast" key=${t.id}>
      <${Mark} state=${t.tone} /><span>${t.text}</span>
      <button type="button" class="link" onClick=${() => drop(t.id)}>Dismiss</button>
    </div>`)}
  </div>`;
}
