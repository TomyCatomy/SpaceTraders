// A rule being edited: the form's flat values to and from the API's shape.
export const BLANK = { name: '', enabled: true, match: {}, do: { hold: true }, limits: {} };

const clean = (object) => Object.fromEntries(Object.entries(object || {})
  .filter(([, v]) => v !== null && v !== undefined && v !== '' && !(Array.isArray(v) && !v.length)));

export function toForm(rule) {
  const { join, start, hold, else_start: other } = rule.do;
  const begin = start || other;
  return { name: rule.name, enabled: rule.enabled, match: { ...rule.match }, limits: { ...rule.limits },
    shipsText: (rule.match.ships || []).join(', '), mode: hold ? 'hold' : join ? 'join' : 'start',
    join: { ...(join || { kind: 'trade' }) }, other: !!other, start: { ...(begin || { kind: 'trade' }) },
    params: JSON.stringify(begin?.params || {}, null, 2) };
}

function startOf(form) {
  let params;
  try {
    params = JSON.parse(form.params.trim() || '{}');
  } catch {
    throw new Error('The settings are not valid JSON.');
  }
  return { ...clean(form.start), params };
}

/** Throws an Error with a sentence when the settings do not parse. */
export function fromForm(form) {
  const join = { ...clean(form.join) };
  if (join.operation) delete join.kind;
  const does = form.mode === 'hold' ? { hold: true } : form.mode === 'start' ? { start: startOf(form) }
    : { join, ...(form.other ? { else_start: startOf(form) } : {}) };
  const ships = form.shipsText.split(/[\s,]+/).filter(Boolean).map((s) => s.toUpperCase());
  return { name: form.name.trim(), enabled: form.enabled, match: clean({ ...form.match, ships }), do: does,
    limits: clean(form.limits) };
}
