// The rule form: its name, which ships it matches, what it does and its limits.
import { html } from '../../lib.js';
import { NumberField, TextField } from '../../parts/Fields.js';
import { Checks } from './Checks.js';
import { DoFields } from './DoFields.js';
import { frameName, roleName } from './sentence.js';
import { sentence } from '../money/text.js';

const LIMITS = [['max_members', 'Ships per operation, at most'], ['max_operations', 'Operations it started, at once'],
  ['max_per_hour', 'Starts per hour']];

export function Form({ form, set, kinds, operations, ships }) {
  const match = (key) => (v) => set({ match: { ...form.match, [key]: v } });
  return html`
    <${TextField} label="Name" value=${form.name} onInput=${(name) => set({ name })} />
    <h3>Which idle ships</h3>
    <p class="hint">Every filled filter must hold. With none, the rule takes any ship.</p>
    <${Checks} legend="Registered as" value=${form.match.roles} onChange=${match('roles')}
      options=${ships.map((s) => s.registration_role).filter(Boolean)} label=${(r) => sentence(roleName(r))} />
    <${Checks} legend="Frame" value=${form.match.frames} onChange=${match('frames')}
      options=${ships.map((s) => s.frame).filter(Boolean)} label=${(f) => sentence(frameName(f))} />
    <${TextField} label="Only these ships" value=${form.shipsText} onInput=${(shipsText) => set({ shipsText })}
      hint="Symbols, separated by commas." />
    <${TextField} label="In system" value=${form.match.system ?? ''} onInput=${match('system')} />
    <${NumberField} label="Cargo capacity, at least" min="0" value=${form.match.min_cargo_capacity}
      onInput=${match('min_cargo_capacity')} />
    <${DoFields} form=${form} set=${set} kinds=${kinds} operations=${operations} />
    <h3>Limits</h3>
    ${LIMITS.map(([key, label]) => html`<${NumberField} key=${key} label=${label} min="1" value=${form.limits[key]}
      onInput=${(v) => set({ limits: { ...form.limits, [key]: v } })} hint="Empty: no limit." />`)}`;
}
