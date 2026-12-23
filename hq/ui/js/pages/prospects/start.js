// The rate and the primary action at the head of a prospect's pane.
import { html } from '../../lib.js';
import { compact } from '../../format.js';
import { href } from '../../router.js';
import { Button } from '../../parts/Button.js';

export function Start({ item, kind, params, note }) {
  return html`<div class="prospects-start">
    <p class="prospects-rate"><b>${item.rate < 0 ? '−' : ''}${compact(Math.abs(item.rate))}</b>
      <small>credits ${item.unit}</small></p>
    <${Button} kind="primary" href=${href('operations', null, { start: 1, kind, params: JSON.stringify(params) })}>
      Start this<//>
    <p class="hint">${note}</p>
  </div>`;
}
