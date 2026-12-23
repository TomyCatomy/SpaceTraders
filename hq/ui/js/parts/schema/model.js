// JSON Schema (as pydantic writes it) resolved into what SchemaForm can render.
export function resolve(schema, root) {
  let node = schema || {};
  let nullable = false;
  for (let depth = 0; depth < 10; depth += 1) {
    if (node.$ref) {
      const target = root.$defs?.[node.$ref.split('/').pop()];
      const { $ref, ...own } = node;
      node = { ...target, ...own };
    } else if (node.anyOf || node.oneOf || node.allOf) {
      const { anyOf, oneOf, allOf, ...own } = node;
      const all = anyOf || oneOf || allOf;
      const options = all.filter((o) => o.type !== 'null');
      nullable ||= options.length < all.length;
      if (options.length !== 1) return { type: 'json', nullable, node: own };
      node = { ...options[0], ...own };
    } else break;
  }
  return { type: typeOf(node, root), nullable, node };
}

function typeOf(node, root) {
  if (node.enum || node.const !== undefined) return 'enum';
  if (['integer', 'number', 'boolean', 'string'].includes(node.type)) return node.type;
  if (node.type === 'object' && node.properties) return 'object';
  if (node.type === 'array') {
    const item = resolve(node.items, root);
    if (item.type === 'enum') return 'choices';
    if (['integer', 'number', 'string'].includes(item.type)) return 'list';
  }
  return 'json';
}

export const same = (a, b) => JSON.stringify(a ?? null) === JSON.stringify(b ?? null);

/** The value a field starts with: the given one, else the schema's default. */
export const initialOf = (field, value) => (value !== undefined ? value : field.node.default);

/** {error} or {value} of what the control holds ('json' and 'list' hold text). undefined: leave out. */
export function read(field, raw, root) {
  const { type, node } = field;
  if (type === 'json') {
    if (typeof raw !== 'string') return { value: raw };
    if (!raw.trim()) return { value: undefined };
    try {
      return { value: JSON.parse(raw) };
    } catch {
      return { error: 'Not valid JSON' };
    }
  }
  if (type === 'list' && typeof raw === 'string') {
    const items = raw.split(/[,\n]/).map((s) => s.trim()).filter(Boolean);
    if (resolve(node.items, root).type === 'string') return { value: items };
    const numbers = items.map(Number);
    return numbers.some(Number.isNaN) ? { error: 'Numbers only' } : { value: numbers };
  }
  return { value: raw === null || raw === '' ? undefined : raw, error: bounds(type, node, raw) };
}

function bounds(type, node, value) {
  if ((type !== 'integer' && type !== 'number') || value === null || value === undefined) return undefined;
  if (type === 'integer' && !Number.isInteger(value)) return 'A whole number';
  if (node.minimum !== undefined && value < node.minimum) return `At least ${node.minimum}`;
  if (node.maximum !== undefined && value > node.maximum) return `At most ${node.maximum}`;
  if (node.exclusiveMinimum !== undefined && value <= node.exclusiveMinimum) return `More than ${node.exclusiveMinimum}`;
  if (node.exclusiveMaximum !== undefined && value >= node.exclusiveMaximum) return `Less than ${node.exclusiveMaximum}`;
  return undefined;
}
