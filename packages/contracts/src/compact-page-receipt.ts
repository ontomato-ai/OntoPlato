import { z } from "zod";
import {
  runtimeJsonObjectSchema,
  runtimeKeySchema,
  type RuntimeJsonObject,
  type RuntimeJsonValue,
} from "./agent-runtime-values";
import { pageFormSnapshotSchema, type PageFormSnapshot } from "./page-context";

/**
 * Single source of truth for compact page-operation receipt limits, schemas, and in-place form diffing.
 * Browser display controllers, workbench-server, tests, and skill documentation all follow these constants and types.
 */

/** Maximum serialized JSON length for one field value included verbatim in `changedFields`. */
export const COMPACT_FORM_FIELD_MAX_CHARS = 512;

/** Maximum serialized JSON length for all entries combined in one form's `changedFields`. */
export const COMPACT_FORM_TOTAL_MAX_CHARS = 2048;

/** Maximum preview character length for an entry placed in `truncatedFields`. */
export const COMPACT_FORM_PREVIEW_MAX_CHARS = 120;

export const compactFormTruncatedFieldSchema = z.object({
  path: runtimeKeySchema,
  type: z.enum(["string", "array", "object", "number", "boolean", "null"]),
  size: z.number().int().nonnegative(),
  preview: z.string().max(COMPACT_FORM_PREVIEW_MAX_CHARS),
}).strict();
export type CompactFormTruncatedField = z.infer<typeof compactFormTruncatedFieldSchema>;

/**
 * Compact form projection carried in `present`, `fill_form`, and `page_action` receipts.
 * Full `values` and prepared `save` payloads are intentionally omitted; use `observe_display` for full form reads.
 */
export const compactFormSnapshotSchema = pageFormSnapshotSchema.omit({ values: true, save: true }).extend({
  /** Fields whose effective values changed in this step (excluding verbatim `fill_form` echoes and large/secret values). */
  changedFields: runtimeJsonObjectSchema.optional(),
  /** Secret field pointers whose presence or value changed in this step (never carries secret values). */
  changedSecretFields: z.array(runtimeKeySchema).min(1).optional(),
  /** Field pointers removed from the form values in this step (distinct from fields cleared to `null` or `""`). */
  removedFields: z.array(runtimeKeySchema).min(1).optional(),
  /** Changed fields that exceeded the single-field or per-form size limit, summarized without full values. */
  truncatedFields: z.array(compactFormTruncatedFieldSchema).min(1).optional(),
  /** Present when this form had no matching pre-step instance to diff against (e.g. newly opened or target-switched form). */
  valuesOmitted: z.literal(true).optional(),
}).strict();
export type CompactFormSnapshot = z.infer<typeof compactFormSnapshotSchema>;

export const pageDriftReasonSchema = z.enum([
  "page_changed",
  "target_changed",
  "form_replaced",
  "form_modified_externally",
]);
export type PageDriftReason = z.infer<typeof pageDriftReasonSchema>;

/** Explicit signal that the live page or form drifted from the agent's last observation and must be re-observed. */
export const pageDriftSchema = z.object({
  reason: pageDriftReasonSchema,
  forms: z.array(runtimeKeySchema).min(1).optional(),
  message: runtimeKeySchema,
}).strict();
export type PageDrift = z.infer<typeof pageDriftSchema>;

export interface CompactFormDiffOptions {
  /** Requested `fill_form` values for this exact form; fields that landed verbatim are omitted from `changedFields`. */
  readonly requestedValues?: Readonly<Record<string, RuntimeJsonValue>>;
  /** Accepted `filledFields` pointers for this exact form. */
  readonly filledFields?: readonly string[];
}

/** Canonical locator key for a mounted form on a page (e.g. `"form"` or `"detail.form"`). */
export function formLocatorKey(
  member: string,
  memberPath?: readonly ({ readonly member: string } | string)[],
): string {
  if (!memberPath?.length) return member;
  const prefix = memberPath.map((segment) => (typeof segment === "string" ? segment : segment.member));
  return [...prefix, member].join(".");
}

function escapePointerToken(token: string): string {
  return token.replaceAll("~", "~0").replaceAll("/", "~1");
}

function unescapePointerToken(token: string): string {
  return token.replaceAll("~1", "/").replaceAll("~0", "~");
}

function pointerTokens(pointer: string): string[] {
  if (!pointer || pointer === "/") return [];
  const normalized = pointer.startsWith("/") ? pointer.slice(1) : pointer;
  return normalized.split("/").map(unescapePointerToken);
}

function joinPointer(base: string, key: string): string {
  return `${base}/${escapePointerToken(key)}`;
}

function normalizePointerKey(rawKey: string): string {
  return rawKey.startsWith("/") ? rawKey : `/${rawKey}`;
}

function isPlainObject(value: RuntimeJsonValue | undefined): value is RuntimeJsonObject {
  return value !== null && typeof value === "object" && !Array.isArray(value);
}

/** Deep equality for runtime JSON values, independent of object property order. */
export function compactJsonValuesEqual(
  left: RuntimeJsonValue | undefined,
  right: RuntimeJsonValue | undefined,
): boolean {
  if (left === right) return true;
  if (left === undefined || right === undefined || left === null || right === null) return false;
  if (typeof left !== "object" || typeof right !== "object") return false;
  if (Array.isArray(left) || Array.isArray(right)) {
    return Array.isArray(left)
      && Array.isArray(right)
      && left.length === right.length
      && left.every((item, index) => compactJsonValuesEqual(item, right[index]));
  }
  const keys = Object.keys(left);
  return keys.length === Object.keys(right).length
    && keys.every((key) => Object.hasOwn(right, key) && compactJsonValuesEqual(left[key], right[key]));
}

function valueAtPointer(values: RuntimeJsonValue | undefined, pointer: string): RuntimeJsonValue | undefined {
  let current: RuntimeJsonValue | undefined = values;
  for (const token of pointerTokens(pointer)) {
    if (current === null || current === undefined || typeof current !== "object") return undefined;
    if (Array.isArray(current)) {
      if (!/^(0|[1-9][0-9]*)$/.test(token)) return undefined;
      current = current[Number(token)];
    } else {
      current = Object.hasOwn(current, token) ? current[token] : undefined;
    }
  }
  return current;
}

function withoutSecretAt(node: RuntimeJsonValue, tokens: readonly string[]): RuntimeJsonValue | undefined {
  if (tokens.length === 0) return undefined;
  const [head, ...rest] = tokens;
  if (Array.isArray(node)) {
    if (!/^(0|[1-9][0-9]*)$/.test(head!)) return node;
    const index = Number(head);
    if (index >= node.length) return node;
    const nextItem = rest.length === 0 ? null : withoutSecretAt(node[index]!, rest);
    return node.map((item, i) => (i === index ? (nextItem ?? null) : item));
  }
  if (isPlainObject(node)) {
    if (!Object.hasOwn(node, head!)) return node;
    if (rest.length === 0) {
      return Object.fromEntries(Object.entries(node).filter(([key]) => key !== head));
    }
    const nextChild = withoutSecretAt(node[head!]!, rest);
    if (nextChild === undefined) {
      return Object.fromEntries(Object.entries(node).filter(([key]) => key !== head));
    }
    return { ...node, [head!]: nextChild };
  }
  return node;
}

function stripSecretPaths(values: RuntimeJsonObject, secretPaths: readonly string[]): RuntimeJsonObject {
  let scrubbed: RuntimeJsonValue = values;
  for (const secretPath of secretPaths) {
    const tokens = pointerTokens(secretPath);
    if (tokens.length === 0) continue;
    const next = withoutSecretAt(scrubbed, tokens);
    if (isPlainObject(next)) scrubbed = next;
  }
  return isPlainObject(scrubbed) ? scrubbed : {};
}

function collectValueDiff(
  before: RuntimeJsonValue | undefined,
  after: RuntimeJsonValue | undefined,
  pointer: string,
  changed: Map<string, RuntimeJsonValue>,
  removed: Set<string>,
): void {
  if (compactJsonValuesEqual(before, after)) return;
  if (after === undefined) {
    if (pointer) removed.add(pointer);
    return;
  }
  if (isPlainObject(before) && isPlainObject(after)) {
    const keys = [...new Set([...Object.keys(before), ...Object.keys(after)])].sort();
    for (const key of keys) {
      collectValueDiff(
        Object.hasOwn(before, key) ? before[key] : undefined,
        Object.hasOwn(after, key) ? after[key] : undefined,
        joinPointer(pointer, key),
        changed,
        removed,
      );
    }
    return;
  }
  if (before === undefined && isPlainObject(after) && Object.keys(after).length > 0) {
    const keys = Object.keys(after).sort();
    for (const key of keys) {
      collectValueDiff(undefined, after[key], joinPointer(pointer, key), changed, removed);
    }
    return;
  }
  if (pointer) changed.set(pointer, after);
}

function requestedValueForPointer(
  requested: ReadonlyMap<string, RuntimeJsonValue>,
  pointer: string,
): { readonly found: true; readonly value: RuntimeJsonValue } | { readonly found: false } {
  if (requested.has(pointer)) {
    return { found: true, value: requested.get(pointer)! };
  }
  for (const [reqPointer, reqValue] of requested.entries()) {
    if (!pointer.startsWith(`${reqPointer}/`)) continue;
    if (!isPlainObject(reqValue) && !Array.isArray(reqValue)) continue;
    const nested = valueAtPointer(reqValue, pointer.slice(reqPointer.length));
    if (nested !== undefined) return { found: true, value: nested };
  }
  return { found: false };
}

function jsonValueType(value: RuntimeJsonValue): CompactFormTruncatedField["type"] {
  if (value === null) return "null";
  if (Array.isArray(value)) return "array";
  if (typeof value === "string") return "string";
  if (typeof value === "number") return "number";
  if (typeof value === "boolean") return "boolean";
  return "object";
}

function makeTruncatedEntry(path: string, value: RuntimeJsonValue, serialized: string): CompactFormTruncatedField {
  return {
    path,
    type: jsonValueType(value),
    size: typeof value === "string" ? value.length : serialized.length,
    preview: typeof value === "string"
      ? value.slice(0, COMPACT_FORM_PREVIEW_MAX_CHARS)
      : serialized.slice(0, COMPACT_FORM_PREVIEW_MAX_CHARS),
  };
}

/**
 * Computes a compact form snapshot by comparing `before` and `after` in place.
 * Secret paths declared in `before.secretFields` or `after.secretFields` are scrubbed before diffing or previewing,
 * so secret values can never appear in `changedFields` or `truncatedFields`.
 */
export function compactFormSnapshot(
  before: PageFormSnapshot | null,
  after: PageFormSnapshot,
  options?: CompactFormDiffOptions,
): CompactFormSnapshot {
  const base: CompactFormSnapshot = {
    member: after.member,
    ...(after.memberPath?.length ? { memberPath: after.memberPath } : {}),
    ...(after.formInstanceId ? { formInstanceId: after.formInstanceId } : {}),
    ...(after.target ? { target: after.target } : {}),
    dirty: after.dirty,
    ...(after.dirtyFields?.length ? { dirtyFields: after.dirtyFields } : {}),
    ...(after.secretFields && Object.keys(after.secretFields).length ? { secretFields: after.secretFields } : {}),
  };

  if (!before) {
    return { ...base, valuesOmitted: true };
  }

  const beforeSecretMap = new Map<string, boolean>();
  for (const [key, present] of Object.entries(before.secretFields ?? {})) {
    beforeSecretMap.set(normalizePointerKey(key), present);
  }
  const afterSecretMap = new Map<string, boolean>();
  for (const [key, present] of Object.entries(after.secretFields ?? {})) {
    afterSecretMap.set(normalizePointerKey(key), present);
  }
  const secretPaths = [...new Set([...beforeSecretMap.keys(), ...afterSecretMap.keys()])].sort();

  const changedSecretFields: string[] = [];
  for (const secretPath of secretPaths) {
    const beforePresent = beforeSecretMap.get(secretPath);
    const afterPresent = afterSecretMap.get(secretPath);
    const beforeRaw = valueAtPointer(before.values, secretPath);
    const afterRaw = valueAtPointer(after.values, secretPath);
    if (beforePresent !== afterPresent || !compactJsonValuesEqual(beforeRaw, afterRaw)) {
      changedSecretFields.push(secretPath);
    }
  }

  const cleanBefore = secretPaths.length ? stripSecretPaths(before.values, secretPaths) : before.values;
  const cleanAfter = secretPaths.length ? stripSecretPaths(after.values, secretPaths) : after.values;

  const changedMap = new Map<string, RuntimeJsonValue>();
  const removedSet = new Set<string>();
  collectValueDiff(cleanBefore, cleanAfter, "", changedMap, removedSet);

  // Elide fields explicitly requested by `fill_form` when they landed verbatim (already listed in `filledFields`).
  if (options?.requestedValues) {
    const acceptedSet = options.filledFields
      ? new Set(options.filledFields.map(normalizePointerKey))
      : null;
    const requestedMap = new Map<string, RuntimeJsonValue>();
    for (const [rawKey, val] of Object.entries(options.requestedValues)) {
      const pointer = normalizePointerKey(rawKey);
      if (acceptedSet && !acceptedSet.has(pointer)) continue;
      requestedMap.set(pointer, val);
    }
    if (requestedMap.size > 0) {
      for (const [pointer, landedValue] of [...changedMap.entries()]) {
        const requested = requestedValueForPointer(requestedMap, pointer);
        if (requested.found && compactJsonValuesEqual(requested.value, landedValue)) {
          changedMap.delete(pointer);
        }
      }
    }
  }

  const withinFieldLimit: { path: string; value: RuntimeJsonValue; serialized: string; entryChars: number }[] = [];
  const truncated: CompactFormTruncatedField[] = [];

  for (const [path, value] of changedMap.entries()) {
    const serialized = JSON.stringify(value);
    if (serialized.length > COMPACT_FORM_FIELD_MAX_CHARS) {
      truncated.push(makeTruncatedEntry(path, value, serialized));
    } else {
      const entryChars = JSON.stringify(path).length + 1 + serialized.length;
      withinFieldLimit.push({ path, value, serialized, entryChars });
    }
  }

  // Keep smaller exact values first so compact scalar changes are never displaced by large fields when total > limit.
  withinFieldLimit.sort((a, b) => (a.entryChars - b.entryChars) || (a.path < b.path ? -1 : a.path > b.path ? 1 : 0));

  const kept: { path: string; value: RuntimeJsonValue }[] = [];
  let totalChars = 2; // "{}"
  for (const entry of withinFieldLimit) {
    const additional = entry.entryChars + (kept.length > 0 ? 1 : 0);
    if (totalChars + additional <= COMPACT_FORM_TOTAL_MAX_CHARS) {
      kept.push({ path: entry.path, value: entry.value });
      totalChars += additional;
    } else {
      truncated.push(makeTruncatedEntry(entry.path, entry.value, entry.serialized));
    }
  }

  kept.sort((a, b) => (a.path < b.path ? -1 : a.path > b.path ? 1 : 0));
  truncated.sort((a, b) => (a.path < b.path ? -1 : a.path > b.path ? 1 : 0));
  const removedFields = [...removedSet].sort();

  const changedFields: RuntimeJsonObject | undefined = kept.length
    ? Object.fromEntries(kept.map(({ path, value }) => [path, value]))
    : undefined;

  return {
    ...base,
    ...(changedFields ? { changedFields } : {}),
    ...(changedSecretFields.length ? { changedSecretFields } : {}),
    ...(removedFields.length ? { removedFields } : {}),
    ...(truncated.length ? { truncatedFields: truncated } : {}),
  };
}

function parseFormRevisionToken(token: string): { readonly instanceId: string; readonly revision: string } {
  const separator = token.lastIndexOf(":");
  if (separator < 0) return { instanceId: "", revision: token };
  return { instanceId: token.slice(0, separator), revision: token.slice(separator + 1) };
}

/**
 * Compares previously observed `formRevisions` tokens (`"<formInstanceId>:<editGeneration>"`) against live ones
 * to detect external edits, resets, reloads, or replaced/closed forms before executing a step.
 */
export function detectFormRevisionDrift(
  expectedFormRevisions: Readonly<Record<string, string>> | undefined,
  currentFormRevisions: Readonly<Record<string, string>> | undefined,
): PageDrift | null {
  if (!expectedFormRevisions) return null;
  const expectedEntries = Object.entries(expectedFormRevisions);
  if (expectedEntries.length === 0) return null;

  const replacedForms: string[] = [];
  const modifiedForms: string[] = [];

  for (const [formKey, expectedToken] of expectedEntries) {
    const currentToken = currentFormRevisions?.[formKey];
    if (currentToken === expectedToken) continue;
    if (currentToken === undefined) {
      replacedForms.push(formKey);
      continue;
    }
    const expectedParsed = parseFormRevisionToken(expectedToken);
    const currentParsed = parseFormRevisionToken(currentToken);
    if (expectedParsed.instanceId && currentParsed.instanceId && expectedParsed.instanceId !== currentParsed.instanceId) {
      replacedForms.push(formKey);
    } else {
      modifiedForms.push(formKey);
    }
  }

  const allDrifted = [...new Set([...replacedForms, ...modifiedForms])].sort();
  if (allDrifted.length === 0) return null;

  if (replacedForms.length > 0) {
    return {
      reason: "form_replaced",
      forms: allDrifted,
      message: `Form(s) ${allDrifted.join(", ")} changed target, remounted, or closed since your last observation. Call observe_display to inspect the full current page before continuing.`,
    };
  }
  return {
    reason: "form_modified_externally",
    forms: allDrifted,
    message: `Form(s) ${allDrifted.join(", ")} were modified, reset, or reloaded externally since your last observation. Call observe_display to inspect the full current form before continuing.`,
  };
}
