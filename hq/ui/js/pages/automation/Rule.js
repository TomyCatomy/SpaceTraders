// One rule as a sentence, with its order, switch, preview, edit and delete.
import { send } from '../../api.js';
import { html, useState } from '../../lib.js';
import { Button } from '../../parts/Button.js';
import { ConfirmButton } from '../../parts/ConfirmButton.js';
import { toast } from '../../parts/Toasts.js';
import { href } from '../../router.js';
import { ask } from './api.js';
import { Preview } from './Preview.js';
import { action, guards, nameOf, subject } from './sentence.js';

const plural = (n, w) => `${n} ${w}${n === 1 ? '' : 's'}`;

async function preview(rule, index) {
  if (rule.enabled) return { ...(await ask(`/automation/rules/${rule.id}/preview`)), id: rule.id };
  const { started, running, id, ...body } = rule; // a rule that is off: try it as if on, where it stands
  return { ...(await ask('/automation/rules/preview', { rule: { ...body, id: 'draft', enabled: true }, position: index })),
    id: 'draft' };
}

export function Rule({ rule, index, last, selected, onMove, titles, operations }) {
  const [shown, setShown] = useState(null);
  const run = async (work) => {
    try { await work(); } catch (e) { toast(e.message, 'alert'); }
  };
  const toggle = () => run(async () => {
    await send('PATCH', `/automation/rules/${rule.id}`, { enabled: !rule.enabled });
    setShown(null);
    toast(rule.enabled ? 'Rule turned off' : 'Rule turned on');
  });
  const look = () => run(async () => setShown(shown ? null : await preview(rule, index)));
  const limit = guards(rule.limits);
  return html`<li class="automation-rule ${rule.enabled ? '' : 'off'} ${selected ? 'selected' : ''}">
    <div class="automation-order">
      <b>${index + 1}</b>
      <button type="button" aria-label=${`Move ${nameOf(rule)} up`} disabled=${index === 0}
        onClick=${() => onMove(index, -1)}>▲</button>
      <button type="button" aria-label=${`Move ${nameOf(rule)} down`} disabled=${last}
        onClick=${() => onMove(index, 1)}>▼</button>
    </div>
    <div class="automation-text">
      <p class="automation-sentence">${subject(rule.match)} <span aria-label="then">→</span>${' '}
        ${action(rule.do, titles, operations)}${limit ? `, ${limit}` : ''}.</p>
      <p class="dim">${nameOf(rule)}${rule.enabled ? '' : ' · turned off'}
        ${rule.started > 0 ? ` · started ${plural(rule.started, 'operation')}, ${rule.running} running` : ''}</p>
      ${shown && html`<${Preview} result=${shown} ruleId=${shown.id} titles=${titles} operations=${operations} />`}
    </div>
    <div class="automation-actions">
      <${Button} small onClick=${toggle} aria-pressed=${rule.enabled ? 'true' : 'false'}>
        ${rule.enabled ? 'Turn off' : 'Turn on'}<//>
      <${Button} small kind="quiet" onClick=${look} aria-expanded=${shown ? 'true' : 'false'}>
        ${shown ? 'Hide ships' : 'Which ships now?'}<//>
      <${Button} small kind="quiet" href=${href('automation', rule.id)}>Edit<//>
      <${ConfirmButton} small kind="quiet" label="Delete" confirm="Delete this rule" done="Rule deleted"
        onConfirm=${() => send('DELETE', `/automation/rules/${rule.id}`)} />
    </div>
  </li>`;
}
