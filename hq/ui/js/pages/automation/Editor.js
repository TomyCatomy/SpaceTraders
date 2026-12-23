// Adding or editing a rule in the pane: the form or the whole rule as JSON, tried out before it is saved.
import { send } from '../../api.js';
import { html, useState } from '../../lib.js';
import { Button } from '../../parts/Button.js';
import { ErrorNote } from '../../parts/ErrorNote.js';
import { toast } from '../../parts/Toasts.js';
import { TextAreaField } from '../../parts/Fields.js';
import { go } from '../../router.js';
import { ask } from './api.js';
import { BLANK, fromForm, toForm } from './draft.js';
import { Form } from './Form.js';
import { Preview } from './Preview.js';
import { action, guards, subject } from './sentence.js';

export function Editor({ rule, index, titles, operationsById, kinds, operations, ships }) {
  const [form, setForm] = useState(() => toForm(rule || BLANK));
  const [json, setJson] = useState(null); // text while editing as JSON
  const [error, setError] = useState(null);
  const [tried, setTried] = useState(null);
  const set = (part) => { setForm((f) => ({ ...f, ...part })); setTried(null); };
  const body = () => (json == null ? fromForm(form) : JSON.parse(json));
  const guard = async (work) => {
    setError(null);
    try { await work(); } catch (e) { setError(e); }
  };
  const switchView = () => guard(async () => {
    if (json == null) setJson(JSON.stringify(fromForm(form), null, 2));
    else {
      setForm(toForm({ ...BLANK, ...JSON.parse(json) }));
      setJson(null);
    }
  });
  const tryOut = () => guard(async () => {
    const draft = { ...body(), id: 'draft', enabled: true };
    setTried(await ask('/automation/rules/preview', { rule: draft, ...(rule ? { position: index } : {}) }));
  });
  const save = (e) => {
    e.preventDefault();
    guard(async () => {
      if (rule) await send('PATCH', `/automation/rules/${rule.id}`, body());
      else await send('POST', '/automation/rules', body());
      toast(rule ? 'Rule saved' : 'Rule added');
      go('/automation');
    });
  };
  let reading = null;
  try {
    const b = { match: {}, limits: {}, ...body() };
    reading = `${subject(b.match)} → ${action(b.do, titles, operationsById)}${guards(b.limits) ? `, ${guards(b.limits)}` : ''}.`;
  } catch { /* shown when tried or saved */ }
  return html`<form class="automation-editor" onSubmit=${save}>
    <p class="automation-reading" aria-live="polite">${reading || 'This rule cannot be read yet.'}</p>
    ${json == null ? html`<${Form} form=${form} set=${set} kinds=${kinds} operations=${operations} ships=${ships} />`
      : html`<${TextAreaField} label="The whole rule (JSON)" rows="22" spellcheck="false" value=${json}
          onInput=${(v) => { setJson(v); setTried(null); }} />`}
    <button type="button" class="link" onClick=${switchView}>${json == null ? 'Edit as JSON' : 'Back to the form'}</button>
    <${ErrorNote} error=${error} />
    ${tried && html`<${Preview} result=${tried} ruleId="draft" titles=${titles} operations=${operationsById} />`}
    <div class="automation-save">
      <${Button} kind="primary" type="submit">${rule ? 'Save rule' : 'Add rule'}<//>
      <${Button} onClick=${tryOut}>Which ships now?<//>
    </div>
  </form>`;
}
