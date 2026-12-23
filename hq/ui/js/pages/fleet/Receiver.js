// Where a bought ship goes: held, or into a running operation's live role (and its site).
import { waypoint, words } from '../../format.js';
import { html } from '../../lib.js';
import { SelectField } from '../../parts/Fields.js';
import { useResource } from '../../store.js';

export function useReceivers({ ops, kinds }) {
  return (ops || []).flatMap((op) => {
    const roles = kinds?.find((k) => k.kind === op.kind)?.roles || {};
    return Object.entries(roles).filter(([, r]) => r.live && !op.internal)
      .map(([role]) => ({ value: `${op.id}:${role}`, id: op.id, role, kind: op.kind,
        label: role === 'ship' ? op.title : `${op.title}, as ${words(role).toLowerCase()}` }));
  });
}

const needsSite = (r) => r?.kind === 'extraction' && r.role !== 'transport';

/** The order's `then`; undefined while a choice is missing. */
export function thenOf(form, receivers) {
  if (form.to === 'hold') return { hold: true };
  const found = receivers.find((r) => r.value === form.to);
  if (!found) return undefined;
  if (needsSite(found)) return form.site ? { actor: found.id, role: found.role, site: form.site } : undefined;
  return { actor: found.id, role: found.role };
}

function Site({ operation, value, onInput }) {
  const sites = useResource(`/operations/${operation}/sites`);
  return html`<${SelectField} label="Site" value=${value} onInput=${onInput} empty="Choose a site"
    options=${(sites.data || []).map((s) => ({ value: s.waypoint, label: waypoint(s.waypoint) }))} />`;
}

export function ReceiverFields({ form, set, receivers }) {
  const found = receivers.find((r) => r.value === form.to);
  return html`
    <${SelectField} label="Then" value=${form.to} onInput=${set('to')}
      options=${[{ value: 'hold', label: 'Hold it for me' }, ...receivers]} />
    ${needsSite(found) && html`<${Site} operation=${found.id} value=${form.site} onInput=${set('site')} />`}`;
}
