// The tour's panel: the step's words, how far along it is, and the buttons.
import { html } from '../lib.js';
import { Button } from '../parts/Button.js';
import { State } from '../parts/State.js';
import { MARKS, STEPS } from './steps.js';

const Marks = () => html`<ul class="tour-marks">${MARKS.map(([state, label, text]) => html`<li key=${state}>
  <${State} state=${state} label=${label} /><span>${text}</span></li>`)}</ul>`;

export function Panel({ panel, index, lacking, style, resumed, onBack, onNext, onLeave, onRestart }) {
  const step = STEPS[index];
  const last = index === STEPS.length - 1;
  const text = (lacking && step.fallbackText) || step.text;
  const where = `${index + 1} of ${STEPS.length}`;
  return html`<div class="tour-panel" role="dialog" aria-modal="true" aria-labelledby="tour-title"
    aria-describedby="tour-text" ref=${panel} style=${style || ''} data-step=${index} tabindex="-1">
    <div class="tour-body">
      <h2 id="tour-title">${step.title}</h2>
      ${step.marks && html`<${Marks} />`}
      <p id="tour-text">${text}</p>
    </div>
    <div class="tour-progress">
      <span>${where}</span>
      ${resumed && index > 0 && html`<button type="button" class="link" onClick=${onRestart}>Start over</button>`}
      <i aria-hidden="true"><b style=${`width:${(100 * (index + 1)) / STEPS.length}%`}></b></i>
    </div>
    <div class="tour-buttons">
      <${Button} kind="quiet" onClick=${onLeave}>Leave the tour<//>
      <${Button} onClick=${onBack} disabled=${index === 0}>Back<//>
      <${Button} kind="primary" onClick=${onNext} data-primary>${last ? 'Finish' : 'Next'}<//>
    </div>
    <p class="tour-sr" aria-live="polite">Step ${where}: ${step.title}. ${text}</p>
  </div>`;
}
