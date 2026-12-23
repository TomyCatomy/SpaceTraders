// The live settings and the target ship count.
import { send } from '../../../api.js';
import { html, useState } from '../../../lib.js';
import { Button } from '../../../parts/Button.js';
import { ErrorNote } from '../../../parts/ErrorNote.js';
import { NumberField } from '../../../parts/Fields.js';
import { SchemaForm } from '../../../parts/SchemaForm.js';
import { toast } from '../../../parts/Toasts.js';
import { labelled } from '../labels.js';
import { friendly, plain } from '../words.js';

function Target({ op, patch }) {
  const [ships, setShips] = useState(op.target?.ships ?? null);
  const [error, setError] = useState(null);
  const set = (target, said) => () => patch({ target }, said).then(() => setError(null), setError);
  return html`<section class="section"><h2>Target size</h2>
    <p class="muted">${op.target ? `Automation keeps it at ${op.target.ships ?? 'its'} ships, ${op.target.members ?? op.ships
      .length} now.` : 'No target: ships join and leave only when you say.'}</p>
    ${op.target?.message && html`<p class="dim">${plain(op.target.message)}</p>`}
    <div class="ops-target">
      <${NumberField} label="Ships to keep" value=${ships} onInput=${setShips} min="1" step="1" />
      <${Button} disabled=${!ships} onClick=${set({ ships }, 'Target set')}>Set target<//>
      ${op.target && html`<${Button} kind="quiet" onClick=${set({}, 'Target removed')}>Remove target<//>`}
    </div>
    <${ErrorNote} error=${friendly(error)} onDone=${() => setError(null)} />
  </section>`;
}

export function Settings({ op, kind, over }) {
  const [error, setError] = useState(null);
  if (over || !kind) return null;
  const patch = async (body, said) => {
    await send('PATCH', `/operations/${op.id}`, body);
    toast(said);
  };
  const save = async (params) => {
    setError(null);
    if (!Object.keys(params).length) return toast('Nothing changed', 'idle');
    try {
      await patch({ params }, 'Settings saved');
    } catch (e) {
      setError(e);
      throw e;
    }
  };
  const live = kind.live_params || [];
  const resizable = Object.values(kind.roles).some((r) => r.live);
  return html`
    ${live.length > 0 && html`<section class="section"><h2>Settings</h2>
      <p class="dim ops-applied">Applied from the next round.</p>
      <${SchemaForm} key=${op.id} schema=${labelled(kind.params_schema)} values=${op.params} only=${live}
        onSubmit=${(changed) => save(changed).catch(() => {})} submitLabel="Save settings" />
      <${ErrorNote} error=${friendly(error)} onDone=${() => setError(null)} />
    </section>`}
    ${resizable && html`<${Target} op=${op} patch=${patch} />`}`;
}
