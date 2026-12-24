/**
 * PostgreSQL jsonb accepts Unicode text but rejects the actual NUL code point and unpaired UTF-16
 * surrogates ("unsupported Unicode escape sequence"). Tool output is untrusted text, so the
 * persistence boundary needs a lossless-in-shape representation of those code units. Only the
 * database copy is transformed; execution inputs and confirmations keep their original objects.
 *
 * Valid text (including Chinese, non-BMP characters, paths and the literal six characters
 * "\\u0000") is returned unchanged. A real NUL or lone surrogate becomes its literal escape form.
 */
const unsafeSurrogate = /[\uD800-\uDBFF](?![\uDC00-\uDFFF])|(?:^|[^\uD800-\uDBFF])[\uDC00-\uDFFF]/;

function escapeSurrogates(value: string): string {
  return value.replace(/[\uD800-\uDBFF][\uDC00-\uDFFF]|[\uD800-\uDFFF]/g, (part) =>
    part.length === 2 ? part : `\\u${part.charCodeAt(0).toString(16).padStart(4, "0")}`);
}

export function jsonbText(value: string): string {
  // Most tool output is ordinary text. Avoid allocating a character-by-character copy for it.
  const hasNul = value.includes("\u0000");
  if (!hasNul && !unsafeSurrogate.test(value)) return value;
  if (!hasNul) return escapeSurrogates(value);
  return value.split("\u0000").map(escapeSurrogates).join("\\u0000");
}

type OwnEntry = { index: number; name: string; base: string; value: unknown };

/**
 * Choose a unique JSONB-safe key for every own enumerable string key. A safe original key always
 * keeps its own name; escaped unsafe keys use the first free suffix that does not claim another
 * key's base name or an already assigned name. The result is independent of property order.
 */
function keyTargets(entries: OwnEntry[]): Map<number, string> {
  const safeNames = new Set<string>();
  const baseNames = new Set<string>();
  for (const entry of entries) {
    baseNames.add(entry.base);
    if (entry.base === entry.name) safeNames.add(entry.name);
  }
  const assigned = new Map<number, string>();
  const used = new Set<string>(safeNames);
  for (const entry of entries)
    if (entry.base === entry.name) assigned.set(entry.index, entry.name);

  const unsafe = entries.filter(entry => entry.base !== entry.name)
    .sort((left, right) => left.name < right.name ? -1 : left.name > right.name ? 1 : 0);
  for (const entry of unsafe) {
    let target = entry.base;
    if (used.has(target) || safeNames.has(target)) {
      let suffix = 2;
      do {
        target = `${entry.base}#${suffix}`;
        suffix += 1;
      } while (used.has(target) || safeNames.has(target) || baseNames.has(target));
    }
    used.add(target);
    assigned.set(entry.index, target);
  }
  return assigned;
}

function defineOwn(target: Record<string, unknown>, name: string, value: unknown) {
  // defineProperty keeps "__proto__" as an ordinary own JSON key instead of changing the prototype.
  Object.defineProperty(target, name, { value, enumerable: true, writable: true, configurable: true });
}

function sanitize(value: unknown, seen: WeakMap<object, unknown>): unknown {
  if (typeof value === "string") return jsonbText(value);
  if (value === null || typeof value !== "object") return value;
  if (value instanceof Date || Buffer.isBuffer(value)) return value;
  const known = seen.get(value);
  if (known !== undefined) return known;
  if (Array.isArray(value)) {
    const copy: unknown[] = [];
    seen.set(value, copy);
    for (const item of value) copy.push(sanitize(item, seen));
    return copy;
  }
  const prototype = Object.getPrototypeOf(value);
  if (prototype !== Object.prototype && prototype !== null) return value;
  const copy: Record<string, unknown> = Object.create(prototype);
  seen.set(value, copy);
  const entries: OwnEntry[] = Object.entries(value).map(([name, item], index) => ({
    index, name, base: jsonbText(name), value: item,
  }));
  const targets = keyTargets(entries);
  for (const entry of entries)
    defineOwn(copy, targets.get(entry.index)!, sanitize(entry.value, seen));
  return copy;
}

/** Return a JSONB-safe deep copy without mutating the original value. */
export function sanitizeJsonb<T>(value: T): T {
  return sanitize(value, new WeakMap()) as T;
}
