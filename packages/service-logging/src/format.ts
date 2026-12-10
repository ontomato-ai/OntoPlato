import { serviceLogFormat as format, type ServiceLogEvent } from "@ontomato/contracts/service-logging";

const wellFormed = (value: string) => value.replace(/[\uD800-\uDFFF]/gu, "\uFFFD");
const SAFE_UNQUOTED_DETAIL = /^[^\s"'=\\]+$/u;

const REDACTION_REPLACEMENT = format.redaction.replacement;
const REDACTED_FIELDS = new Set<string>(format.redaction.fields);
const CREDENTIAL_EXACT_KEYS = new Set<string>([
  ...format.redaction.credentialHeaders.map((item) => item.toLowerCase()),
  ...format.redaction.credentialKeys.map((item) => item.toLowerCase()),
]);
const CREDENTIAL_KEY_SUFFIXES = format.redaction.credentialKeySuffixes.map((item) => item.toLowerCase());
const CREDENTIAL_QUERY_PARAMS = new Set<string>(format.redaction.credentialQueryParams.map((item) => item.toLowerCase()));

function normalizeKey(name: string): string {
  return name
    .replace(/([a-z0-9])([A-Z])/g, "$1-$2")
    .replace(/([A-Z]+)([A-Z][a-z])/g, "$1-$2")
    .replace(/[_.]/g, "-")
    .toLowerCase();
}

export function isSensitiveLogKey(name: string): boolean {
  if (!name) return false;
  const normalized = normalizeKey(name);
  if (CREDENTIAL_EXACT_KEYS.has(normalized)) return true;
  return CREDENTIAL_KEY_SUFFIXES.some((suffix) => normalized.endsWith(suffix));
}

function isSensitiveQueryParam(name: string): boolean {
  return Boolean(name) && (CREDENTIAL_QUERY_PARAMS.has(name.toLowerCase()) || isSensitiveLogKey(name));
}

/** Redact credential headers, credential config keys, URL passwords, query tokens and standalone bearer tokens. */
export function redactSensitiveText(value: string): string {
  if (!value) return value;
  let text = value;
  text = text.replace(/(\(\s*b?')([A-Za-z0-9_.-]+)('\s*,\s*b?')(?:\\.|[^'\\\r\n])*('\s*\))/g,
    (match, g1, g2, g3, g4) => (isSensitiveLogKey(g2) ? `${g1}${g2}${g3}${REDACTION_REPLACEMENT}${g4}` : match));
  text = text.replace(/(\(\s*b?")([A-Za-z0-9_.-]+)("\s*,\s*b?")(?:\\.|[^"\\\r\n])*("\s*\))/g,
    (match, g1, g2, g3, g4) => (isSensitiveLogKey(g2) ? `${g1}${g2}${g3}${REDACTION_REPLACEMENT}${g4}` : match));
  text = text.replace(/(["'])([A-Za-z0-9_.-]+)\1([ \t]*:[ \t]*)"(?:\\.|[^"\\\r\n])*"/g,
    (match, g1, g2, g3) => (isSensitiveLogKey(g2) ? `${g1}${g2}${g1}${g3}"${REDACTION_REPLACEMENT}"` : match));
  text = text.replace(/(["'])([A-Za-z0-9_.-]+)\1([ \t]*:[ \t]*)'(?:\\.|[^'\\\r\n])*'/g,
    (match, g1, g2, g3) => (isSensitiveLogKey(g2) ? `${g1}${g2}${g1}${g3}'${REDACTION_REPLACEMENT}'` : match));
  text = text.replace(/(^|[\s,{[(\r\n])([A-Za-z0-9_.-]+)([ \t]*[:=][ \t]*)"(?:\\.|[^"\\\r\n])*"(?:[ \t]*,[ \t]*"(?:\\.|[^"\\\r\n])*")*/g,
    (match, g1, g2, g3) => (isSensitiveLogKey(g2) ? `${g1}${g2}${g3}"${REDACTION_REPLACEMENT}"` : match));
  text = text.replace(/(^|[\s,{[(\r\n])([A-Za-z0-9_.-]+)([ \t]*[:=][ \t]*)'(?:\\.|[^'\\\r\n])*'(?:[ \t]*,[ \t]*'(?:\\.|[^'\\\r\n])*')*/g,
    (match, g1, g2, g3) => (isSensitiveLogKey(g2) ? `${g1}${g2}${g3}'${REDACTION_REPLACEMENT}'` : match));
  text = text.replace(/(^|[\s,{[(\r\n])(["']?)([A-Za-z0-9_.-]+)\2([ \t]*[:=][ \t]*)\[([^\]\r\n]*)\]/g,
    (match, g1, g2, g3, g4, g5) => {
      if (!isSensitiveLogKey(g3) || `[${g5}]` === REDACTION_REPLACEMENT) return match;
      const inner = String(g5).trim();
      const wrapped = inner.startsWith('"') ? `"${REDACTION_REPLACEMENT}"`
        : inner.startsWith("'") ? `'${REDACTION_REPLACEMENT}'` : REDACTION_REPLACEMENT;
      return `${g1}${g2}${g3}${g2}${g4}[${wrapped}]`;
    });
  text = text.replace(/((?:https?|wss?|postgres(?:ql)?|jdbc:[a-z0-9]+|mysql|mariadb|mongodb(?:\+srv)?|redis|amqp|bolt|clickhouse):\/\/[^/\s:@]+:)([^/\s@]+)(@)/gi,
    `$1${REDACTION_REPLACEMENT}$3`);
  text = text.replace(/([?&])([A-Za-z0-9_.-]+)=([^&\s"'\]})#]+)/g,
    (match, g1, g2) => (isSensitiveQueryParam(g2) ? `${g1}${g2}=${REDACTION_REPLACEMENT}` : match));
  text = text.replace(/(^[ \t]*|(?:>>|<<)[ \t]*"?)([A-Za-z0-9_.-]+)(:[ \t]*)([^\r\n]+)/gm,
    (match, g1: string, g2: string, g3: string, g4: string) => {
      if (!isSensitiveLogKey(g2)) return match;
      const trimmed = g4.trim();
      if (!trimmed || trimmed.startsWith('"') || trimmed.startsWith("'") || trimmed.startsWith("[")) return match;
      let suffix = "";
      if (g1.endsWith('"')) {
        if (g4.endsWith('[\\r][\\n]"')) suffix = '[\\r][\\n]"';
        else if (g4.endsWith('"')) suffix = '"';
      } else {
        const next = /,[ \t]*[A-Za-z0-9_.-]+[ \t]*[:=]/.exec(g4);
        if (next) suffix = g4.slice(next.index);
      }
      return `${g1}${g2}${g3}${REDACTION_REPLACEMENT}${suffix}`;
    });
  text = text.replace(/([\s,{([;])([A-Za-z0-9_.-]+)(:[ \t]+)((?:(?:Bearer|Basic|Digest|Token)[ \t]+)?[^\s,;\r\n"'[\])}]+(?:;[ \t]*[A-Za-z0-9_.-]+=[^\s,;\r\n"'[\])}]+)*)/g,
    (match, g1, g2, g3) => (isSensitiveLogKey(g2) ? `${g1}${g2}${g3}${REDACTION_REPLACEMENT}` : match));
  text = text.replace(/(^|[\s,{([;&])([A-Za-z0-9_.-]+)(=)((?:(?:Bearer|Basic|Digest|Token)[ \t]+)?[^\s,;\r\n"'[\])}]+)/g,
    (match, g1, g2, g3) => (isSensitiveLogKey(g2) ? `${g1}${g2}${g3}${REDACTION_REPLACEMENT}` : match));
  text = text.replace(/\b(Bearer)([ \t]+)([A-Za-z0-9._~+/=-]{8,})/g, `$1$2${REDACTION_REPLACEMENT}`);
  text = text.replace(/(?<![A-Za-z0-9_-])eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}(?![A-Za-z0-9_-])/g, REDACTION_REPLACEMENT);
  return text;
}

export function exceptionStack(error: Error): string {
  const pending: Array<{ error: Error; label: string }> = [{ error, label: "" }];
  const seen = new Set<Error>(), parts: string[] = [];
  while (pending.length) {
    const item = pending.pop()!;
    if (seen.has(item.error)) continue;
    seen.add(item.error);
    parts.push(item.label + (item.error.stack || `${item.error.name}: ${item.error.message}`));
    if (item.error.cause instanceof Error) pending.push({ error: item.error.cause, label: "Caused by: " });
    if (item.error instanceof AggregateError) for (const child of [...item.error.errors].reverse()) {
      if (child instanceof Error) pending.push({ error: child, label: "Contained error: " });
    }
  }
  return parts.join("\n");
}

/** JSON escaping is the shared text protocol, not an arbitrary metadata serialization path. */
export function quote(value: string): string {
  return JSON.stringify(wellFormed(value)).replaceAll("\u2028", "\\u2028").replaceAll("\u2029", "\\u2029");
}

function sanitizeDetailValue(value: unknown, seen: WeakSet<object>): unknown {
  if (value === null || typeof value === "string" || typeof value === "number" || typeof value === "boolean") {
    return value;
  }
  if (typeof value === "bigint") return value.toString();
  if (typeof value === "symbol" || typeof value === "function") return String(value);
  if (value instanceof Date) return Number.isNaN(value.getTime()) ? "Invalid Date" : value.toISOString();
  if (value instanceof Error) return { name: value.name, message: value.message };
  if (typeof value !== "object") return String(value);
  if (seen.has(value)) return "[Circular]";
  seen.add(value);
  try {
    if (Array.isArray(value)) {
      return value.map((item) => (item === undefined ? null : sanitizeDetailValue(item, seen)));
    }
    const result: Record<string, unknown> = {};
    for (const [key, entry] of Object.entries(value)) {
      if (entry === undefined) continue;
      result[key] = isSensitiveLogKey(key) ? REDACTION_REPLACEMENT : sanitizeDetailValue(entry, seen);
    }
    return result;
  } finally {
    seen.delete(value);
  }
}

function needsDetailQuoting(value: string): boolean {
  if (!SAFE_UNQUOTED_DETAIL.test(value)) return true;
  for (let i = 0; i < value.length; i += 1) {
    const code = value.charCodeAt(i);
    if (code <= 0x1f || code === 0x7f || code === 0x2028 || code === 0x2029) return true;
  }
  return false;
}

function formatDetailValue(key: string, value: unknown): string {
  if (isSensitiveLogKey(key)) return REDACTION_REPLACEMENT;
  if (value === null) return "null";
  if (typeof value === "number" || typeof value === "boolean" || typeof value === "bigint") return String(value);
  if (typeof value === "string") {
    return needsDetailQuoting(value) ? quote(value) : wellFormed(value);
  }
  const sanitized = sanitizeDetailValue(value, new WeakSet<object>());
  const encoded = JSON.stringify(sanitized) ?? String(sanitized);
  return wellFormed(encoded).replaceAll("\u2028", "\\u2028").replaceAll("\u2029", "\\u2029");
}

/** Format extra caller payload fields as stable key=value pairs appended to message. */
export function formatExtraDetails(entries: ReadonlyArray<[string, unknown]>): string {
  const parts: string[] = [];
  for (const [key, value] of entries) {
    if (value === undefined) continue;
    parts.push(`${wellFormed(key)}=${formatDetailValue(key, value)}`);
  }
  return parts.join(format.separator);
}

export function boundText(value: string, limit: number): string {
  const text = wellFormed(value);
  if (Buffer.byteLength(quote(text)) <= limit) return text;
  const available = limit - 2 - format.limits.truncationMarkerReserveBytes;
  const headBudget = Math.floor(available / 2), tailBudget = available - headBudget;
  let head = "", tail = "", bytes = 0, headEnd = 0, tailStart = text.length;
  for (const scalar of text) {
    const size = Buffer.byteLength(quote(scalar)) - 2;
    if (bytes + size > headBudget) break;
    bytes += size; head += scalar; headEnd += scalar.length;
  }
  bytes = 0;
  while (tailStart > headEnd) {
    const end = text.charCodeAt(tailStart - 1);
    const width = end >= 0xdc00 && end <= 0xdfff ? 2 : 1;
    const scalar = text.slice(tailStart - width, tailStart);
    const size = Buffer.byteLength(quote(scalar)) - 2;
    if (bytes + size > tailBudget) break;
    bytes += size; tail = scalar + tail; tailStart -= width;
  }
  const omitted = Buffer.byteLength(text.slice(headEnd, tailStart));
  return head + format.limits.truncationMarker.replace("{bytes}", String(omitted)) + tail;
}

export function normalizeEvent(input: ServiceLogEvent): ServiceLogEvent {
  const fields = [...format.prefixFields, ...format.baseFields, ...format.httpFields, ...format.downstreamFields, ...format.errorFields];
  const source = input as unknown as Record<string, unknown>;
  const values: Record<string, unknown> = {};
  for (const key of new Set(fields)) {
    const value = source[key];
    values[key] = typeof value === "string" || typeof value === "number" ? value : null;
    const choices = ({ service: format.services, kind: format.kinds, outcome: format.outcomes } as Record<string, string[]>)[key];
    if (choices && !choices.includes(String(value))) values[key] = null;
    if (format.integerFields.includes(key) && !(typeof value === "number" && Number.isSafeInteger(value) && value >= 0)) values[key] = null;
  }
  const event = values as unknown as ServiceLogEvent;
  const invalid: string[] = [];
  for (const key of new Set(fields)) {
    const value = values[key];
    if (typeof value !== "string" || format.tokenFields.includes(key) || format.prefixFields.includes(key)) continue;
    if (format.identityFields.includes(key)) {
      if (Buffer.byteLength(quote(value)) > format.limits.encodedIdentityBytes) {
        values[key] = null; invalid.push(key);
      } else values[key] = wellFormed(value);
    } else {
      const redacted = REDACTED_FIELDS.has(key) ? redactSensitiveText(value) : value;
      const limits: Record<string, number> = format.limits.encodedFieldBytes;
      values[key] = boundText(redacted, limits[key] ?? format.limits.encodedTextBytes);
    }
  }
  if (invalid.length) event.message = boundText(`${event.message}; invalid log context: ${invalid.join(",")}`, format.limits.encodedFieldBytes.message);
  return event;
}

export function formatLine(event: ServiceLogEvent): string {
  const values = event as unknown as Record<string, unknown>;
  const fields = [...format.baseFields,
    ...(event.kind === "http" ? format.httpFields : event.kind === "downstream" ? format.downstreamFields : []),
    ...(event.errorName || event.errorCode || event.stack ? format.errorFields : [])];
  return format.prefixFields.map((key) => values[key]).join(format.separator) + format.separator
    + fields.map((key) => {
      const value = values[key];
      return `${key}=${value == null ? format.missingValue
        : format.tokenFields.includes(key) || format.integerFields.includes(key) ? value : quote(String(value))}`;
    }).join(format.separator);
}

/** Only the current common format is accepted; historical JSONL has no runtime fallback. */
export function parseLine(line: string): ServiceLogEvent | null {
  const prefix = /^(\S+) (\S+) /u.exec(line);
  if (!prefix || !format.levels.includes(prefix[2])) return null;
  const values: Record<string, unknown> = { time: prefix[1], level: prefix[2] };
  const tokens = /([A-Za-z]+)=("(?:\\.|[^"\\])*"|[^ ]+)(?: |$)/gy;
  tokens.lastIndex = prefix[0].length;
  let end = tokens.lastIndex;
  try {
    let match: RegExpExecArray | null;
    while ((match = tokens.exec(line))) {
      const [, key, value] = match;
      values[key] = value === format.missingValue ? null : value.startsWith('"') ? JSON.parse(value)
        : format.integerFields.includes(key) ? Number(value) : value;
      end = tokens.lastIndex;
    }
    if (end !== line.length || !format.services.includes(String(values.service))
      || !format.kinds.includes(String(values.kind)) || typeof values.message !== "string") return null;
    return values as unknown as ServiceLogEvent;
  } catch { return null; }
}
