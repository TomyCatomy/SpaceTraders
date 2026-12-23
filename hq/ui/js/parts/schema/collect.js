// What a SchemaForm yields: only the changed values, and what is wrong.
import { initialOf, read, resolve, same } from './model.js';

/** edits: name -> raw control value (nested objects: an object of edits). */
export function collect(schema, root, values, edits, only) {
  const changed = {};
  const errors = {};
  for (const [name, sub] of Object.entries(schema.properties || {})) {
    if (only && !only.includes(name)) continue;
    const field = resolve(sub, root);
    const initial = initialOf(field, values?.[name]);
    const required = schema.required?.includes(name);
    const edited = name in edits;
    if (field.type === 'object') {
      if (!edited) {
        if (required && initial === undefined) errors[name] = 'Required';
        continue;
      }
      const inner = collect(field.node, root, initial || {}, edits[name]);
      if (Object.keys(inner.errors).length) errors[name] = inner.errors;
      if (Object.keys(inner.changed).length) changed[name] = { ...(initial || {}), ...inner.changed };
      continue;
    }
    const { value, error } = edited ? read(field, edits[name], root) : { value: initial };
    if (error) errors[name] = error;
    else if (value === undefined) {
      if (required) errors[name] = 'Required';
      else if (initial !== undefined && initial !== null && field.nullable) changed[name] = null;
    } else if (edited && !same(value, initial)) changed[name] = value;
  }
  return { changed, errors };
}
