// What the form holds, what is still missing, and the request it becomes.
import { words } from '../../../format.js';

export const SITED = ['extractor', 'store', 'surveyor'];

function parse(text) {
  try {
    const value = JSON.parse(text);
    return value && typeof value === 'object' && !Array.isArray(value) ? value : null;
  } catch {
    return null;
  }
}

/** The form's start: ships from `?ships=A,B` go to the first role, params from `?params=`. */
export function initial(kind, query) {
  const roles = Object.keys(kind.roles);
  const given = (query.ships || '').split(',').filter(Boolean);
  const first = roles[0];
  const max = kind.roles[first]?.max;
  const prefill = parse(query.params || '') || {};
  return { ships: first ? { [first]: max ? given.slice(0, max) : given } : {}, prefill, changed: {}, errors: {},
    raw: null, site: prefill.sites?.[0]?.waypoint || null, mode: prefill.sites?.[0]?.mode || 'MINE',
    sale: prefill.sites?.[0]?.sale || 'transport', title: '' };
}

export const paramsOf = (form) => (form.raw !== null ? parse(form.raw) : { ...form.prefill, ...form.changed });

export function missing(kind, form) {
  for (const [role, spec] of Object.entries(kind.roles)) {
    const n = form.ships[role]?.length || 0;
    if (n >= spec.min) continue;
    const many = spec.min > 1 ? `${spec.min} ships` : spec.max === 1 ? 'a ship' : 'at least one ship';
    return `Choose ${many}${role === 'ship' ? '' : ` for the ${role} role`}.`;
  }
  const params = paramsOf(form);
  if (!params) return 'The settings are not valid JSON.';
  if (form.raw === null && Object.keys(form.errors).length) return 'Correct the settings marked above.';
  const need = (kind.params_schema?.required || []).filter((n) => params[n] === undefined || params[n] === null
    || params[n] === '');
  if (need.length) return `Fill in ${need.map((n) => words(n).toLowerCase()).join(', ')}.`;
  if (kind.kind === 'extraction' && !form.site && !params.sites?.length) return 'Choose a site.';
  return '';
}

export function body(kind, form) {
  const params = { ...paramsOf(form) };
  const sited = kind.kind === 'extraction' && form.site && form.raw === null;
  if (sited) params.sites = [{ waypoint: form.site, mode: form.mode, sale: form.sale }];
  const ships = {};
  for (const [role, chosen] of Object.entries(form.ships)) {
    if (!chosen.length) continue;
    ships[role] = sited && SITED.includes(role)
      ? chosen.map((ship) => ({ ship, site: form.site, mode: form.mode })) : chosen;
  }
  return { kind: kind.kind, ships, params, ...(form.title.trim() ? { title: form.title.trim() } : {}) };
}
