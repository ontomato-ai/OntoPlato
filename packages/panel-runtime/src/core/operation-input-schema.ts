import type { RuntimeJsonValue } from "@ontomato/contracts/agent-runtime-values";
import type { PanelOwnerOperationDescriptor } from "@ontomato/contracts/panel-operations";
import { hasPanelSecretInput, normalizePanelSecretPointer, panelInputPointer, panelSchemaSecretPaths, panelSecretPathsOverlap } from "@ontomato/contracts/panel-secrets";
import { writePanelUploadInput, type PanelUploadDeclaration } from "@ontomato/contracts/panel-upload";
import { cloneJsonValue, jsonValuesEqual } from "./form-values";
import { isBrowserFile, isPanelFileInput } from "./operation-uploads";
import { applyOperationInputInitialValues } from "./operation-prefill";

export type OperationInputFieldKind =
  | "text"
  | "password"
  | "textarea"
  | "select"
  | "number"
  | "integer"
  | "boolean"
  | "file"
  | "datetime"
  | "string-array"
  | "number-array"
  | "json-object"
  | "json-array";

export interface OperationInputOption {
  readonly value: RuntimeJsonValue;
  readonly label: string;
}

export interface OperationInputField {
  readonly name: string;
  readonly label: string;
  readonly description?: string;
  readonly placeholder?: string;
  readonly kind: OperationInputFieldKind;
  readonly required: boolean;
  readonly defaultValue: RuntimeJsonValue | undefined;
  readonly options?: readonly OperationInputOption[];
  readonly min?: number;
  readonly max?: number;
  /** Declared upload constraints when `kind === "file"`. */
  readonly upload?: PanelUploadDeclaration;
  /** JSON Pointer within the operation input where this field writes when nested (e.g. `/files/doc`, `/parameters/id`). */
  readonly inputPointer?: string;
  /** When true, the dialog places this field inside a default-collapsed disclosure section. */
  readonly collapsible?: boolean;
  /** When true on a JSON field, validates JSON object syntax while keeping the emitted value as a string. */
  readonly serializeAsString?: boolean;
}

interface RawSchema {
  type?: unknown;
  title?: unknown;
  description?: unknown;
  default?: unknown;
  enum?: unknown;
  format?: unknown;
  minimum?: unknown;
  maximum?: unknown;
  properties?: unknown;
  required?: unknown;
  items?: unknown;
  examples?: unknown;
  contentMediaType?: unknown;
  "x-collapsible"?: unknown;
  anyOf?: unknown;
  oneOf?: unknown;
}

/** Optional localized purpose description declared on the root `inputSchema` of an operation. */
export function operationInputDescription(
  inputSchema: Record<string, RuntimeJsonValue> | undefined,
): string | undefined {
  if (!inputSchema) return undefined;
  const description = (inputSchema as RawSchema).description;
  return typeof description === "string" && description.trim() ? description.trim() : undefined;
}

function isObjectRecord(value: unknown): value is Record<string, unknown> {
  return value !== null && typeof value === "object" && !Array.isArray(value);
}

function isNullBranch(branch: unknown): boolean {
  return isObjectRecord(branch)
    && (branch.type === "null" || (Object.hasOwn(branch, "const") && branch.const === null));
}

function unwrapNullableSchema(schema: RawSchema): RawSchema {
  for (const keyword of ["anyOf", "oneOf"] as const) {
    const { [keyword]: branches, ...outer } = schema;
    if (!Array.isArray(branches)) continue;
    const nonNull = branches.filter(branch => !isNullBranch(branch));
    const [inner] = nonNull;
    if (nonNull.length === 1 && isObjectRecord(inner) && !Object.hasOwn(inner, "const")) {
      return unwrapNullableSchema({ ...inner, ...outer, type: inner.type ?? outer.type });
    }
  }
  return schema;
}

function primaryType(type: unknown): string | undefined {
  if (typeof type === "string") return type;
  if (Array.isArray(type)) return type.find((item): item is string => typeof item === "string" && item !== "null");
  return undefined;
}

function enumOptions(schema: RawSchema): readonly OperationInputOption[] {
  const enumValues = Array.isArray(schema.enum) ? schema.enum as RuntimeJsonValue[] : [];
  const titledOptions: OperationInputOption[] = [];
  for (const branches of [schema.oneOf, schema.anyOf]) {
    if (!Array.isArray(branches)) continue;
    const candidates = enumValues.length ? branches : branches.filter(branch => !isNullBranch(branch));
    const choices = candidates.filter(
      (branch): branch is { const: RuntimeJsonValue; title?: unknown } =>
        isObjectRecord(branch) && Object.hasOwn(branch, "const"),
    );
    if (enumValues.length === 0 && choices.length > 0 && choices.length === candidates.length) {
      return choices.map(({ const: value, title }) => ({ value, label: typeof title === "string" ? title : String(value) }));
    }
    for (const { const: value, title } of choices) {
      if (typeof title === "string") titledOptions.push({ value, label: title });
    }
  }
  return enumValues.map(value => ({
    value,
    label: titledOptions.find(option => jsonValuesEqual(option.value, value))?.label ?? String(value),
  }));
}

function resolveKind(schema: RawSchema): {
  kind: OperationInputFieldKind;
  options?: readonly OperationInputOption[];
  serializeAsString?: boolean;
} {
  const options = enumOptions(schema);
  if (options.length > 0) return { kind: "select", options };
  const type = primaryType(schema.type);
  if (type === "boolean") return { kind: "boolean" };
  if (type === "integer") return { kind: "integer" };
  if (type === "number") return { kind: "number" };
  if (type === "array") {
    const itemType = isObjectRecord(schema.items) ? primaryType((schema.items as RawSchema).type) : undefined;
    if (itemType === "number" || itemType === "integer") return { kind: "number-array" };
    if (itemType === "object") return { kind: "json-array" };
    return { kind: "string-array" };
  }
  if (type === "object" && !isObjectRecord(schema.properties)) return { kind: "json-object" };
  if (schema.format === "date-time") return { kind: "datetime" };
  if (schema.contentMediaType === "application/json" && schema.format === "textarea") {
    return { kind: "json-object", serializeAsString: true };
  }
  if (schema.format === "textarea") return { kind: "textarea" };
  return { kind: "text" };
}

function schemaPlaceholder(schema: RawSchema): string | undefined {
  if (!Array.isArray(schema.examples) || schema.examples.length === 0) return undefined;
  const first = schema.examples[0];
  return typeof first === "string" && first.trim() ? first : undefined;
}

/**
 * Customer Actions (`actions.execute`) wrap all parameter inputs inside a single top-level `values` object schema
 * (`{ type: "object", properties: { values: { type: "object", properties: { ... } } }, required: ["values"] }`).
 */
export function isActionValuesEnvelope(inputSchema: Record<string, RuntimeJsonValue>): boolean {
  const root = inputSchema as RawSchema;
  if (!isObjectRecord(root.properties)) return false;
  const keys = Object.keys(root.properties);
  if (keys.length !== 1 || keys[0] !== "values") return false;
  const valuesSchema = root.properties.values;
  return isObjectRecord(valuesSchema)
    && primaryType((valuesSchema as RawSchema).type) === "object"
    && isObjectRecord((valuesSchema as RawSchema).properties);
}

/**
 * Serializes a single customer Action parameter value into the string format expected by `/action/form`:
 * - JSON-typed parameters (`contentMediaType: "application/json"`, e.g. numbers, arrays, objects) encode `null` as
 *   `"null"` so `ParameterForms.interactive` parses an explicit null without rejecting empty text.
 * - Text parameters (`TYPE_STRING`, `TYPE_TIME`) encode `null`/`undefined` as `""`.
 */
export function serializeActionParamValue(raw: unknown, isJson: boolean): string {
  if (raw === null || raw === undefined) return isJson ? "null" : "";
  if (isJson || typeof raw === "object") return JSON.stringify(raw);
  return String(raw);
}

/** Returns the declared `values.properties` schema map of a customer Action envelope, or `null` otherwise. */
export function actionValuesParamSchemas(
  inputSchema: Record<string, RuntimeJsonValue>,
): Readonly<Record<string, { contentMediaType?: string }>> | null {
  if (!isActionValuesEnvelope(inputSchema)) return null;
  const valuesSchema = (inputSchema.properties as Record<string, unknown>).values as {
    properties?: Record<string, { contentMediaType?: string }>;
  };
  return valuesSchema.properties ?? null;
}

/**
 * Wraps projection-bound (typed JSON) and caller/dialog-provided inputs into the `{ values: Record<string, unknown> }`
 * envelope required by customer Actions (`actions.execute`), serializing bound values according to each declared
 * parameter's text vs JSON schema while preserving browser `File` objects and `{ kind: "upload", uploadId }` references
 * for `TYPE_FILE` parameters.
 */
export function wrapActionOperationInput(
  inputSchema: Record<string, RuntimeJsonValue>,
  boundParams: Readonly<Record<string, unknown>>,
  providedParams: Readonly<Record<string, unknown>> = {},
): { values: Record<string, unknown> } {
  const declared = actionValuesParamSchemas(inputSchema);
  const isJsonParam = (key: string): boolean => declared?.[key]?.contentMediaType === "application/json";
  const values: Record<string, unknown> = {};

  const providedKeys = Object.keys(providedParams);
  const providedEntries =
    providedKeys.length === 1
    && providedKeys[0] === "values"
    && isObjectRecord(providedParams.values)
    && !(declared && Object.hasOwn(declared, "values"))
      ? (providedParams.values as Record<string, unknown>)
      : providedParams;

  for (const [key, raw] of Object.entries(providedEntries)) {
    if (raw === undefined || raw === null) continue;
    if (isBrowserFile(raw) || isPanelFileInput(raw)) {
      values[key] = raw;
      continue;
    }
    // Dialog inputs for `actions.execute` are already formatted strings (`type: "string"` in the envelope schema);
    // programmatic non-string extras are serialized according to the parameter schema.
    values[key] = typeof raw === "string"
      ? raw
      : serializeActionParamValue(raw, isJsonParam(key));
  }

  const boundEntries = boundParams.values
    && typeof boundParams.values === "object"
    && !Array.isArray(boundParams.values)
    ? (boundParams.values as Record<string, unknown>)
    : boundParams;
  for (const [key, raw] of Object.entries(boundEntries)) {
    if (key === "values" && boundEntries === boundParams) continue;
    if (raw === undefined) continue;
    values[key] = isBrowserFile(raw) || isPanelFileInput(raw)
      ? raw
      : serializeActionParamValue(raw, isJsonParam(key));
  }

  return { values };
}

/** Agent action parameters are flat even when the owner takes an Action values envelope. */
export function hasAgentOperationSecretInput(
  descriptor: PanelOwnerOperationDescriptor,
  input: Readonly<Record<string, RuntimeJsonValue>> | undefined,
): boolean {
  if (!input) return false;
  return hasPanelSecretInput(input, descriptor)
    || (isActionValuesEnvelope(descriptor.inputSchema) && hasPanelSecretInput({ values: input }, descriptor));
}

/**
 * Extracts editable parameter fields from an owner operation's JSON Schema `inputSchema`.
 * Excludes any keys already bound by the projection (`operation.params`) so the dialog never prompts for them.
 */
export function operationInputFields(
  inputSchema: Record<string, RuntimeJsonValue>,
  excludeKeys: ReadonlySet<string> = new Set(),
  secretFields: readonly string[] = [],
  uploads: readonly PanelUploadDeclaration[] = [],
): readonly OperationInputField[] {
  const enveloped = isActionValuesEnvelope(inputSchema);
  const declared = [...secretFields.map(normalizePanelSecretPointer), ...panelSchemaSecretPaths(inputSchema)];
  const uploadsByPointer = new Map<string, PanelUploadDeclaration>(uploads.map(upload => [upload.input, upload]));
  const root = (enveloped
    ? ((inputSchema as RawSchema).properties as Record<string, unknown>).values
    : inputSchema) as RawSchema;
  if (!isObjectRecord(root.properties)) return [];
  const required = new Set(
    Array.isArray(root.required) ? root.required.filter((item): item is string => typeof item === "string") : [],
  );
  const fields: OperationInputField[] = [];
  function buildField(
    fieldName: string,
    fallbackLabel: string,
    schema: RawSchema,
    path: string,
    isRequired: boolean,
    inputPointer?: string,
  ): OperationInputField {
    const directUpload = uploadsByPointer.get(path);
    const placeholder = schemaPlaceholder(schema);
    const collapsible = schema["x-collapsible"] === true;
    if (directUpload) {
      return {
        name: fieldName,
        label: (typeof schema.title === "string" && schema.title.trim()) || fallbackLabel,
        ...(typeof schema.description === "string" && schema.description.trim() ? { description: schema.description } : {}),
        kind: "file",
        required: isRequired,
        defaultValue: undefined,
        upload: directUpload,
        ...(inputPointer ? { inputPointer } : {}),
        ...(collapsible ? { collapsible: true } : {}),
      };
    }
    const secret = declared.some(pointer => panelSecretPathsOverlap(path, pointer));
    const { kind, options, serializeAsString } = secret
      ? { kind: "password" as const, options: undefined, serializeAsString: undefined }
      : resolveKind(schema);
    return {
      name: fieldName,
      label: (typeof schema.title === "string" && schema.title.trim()) || fallbackLabel,
      ...(typeof schema.description === "string" && schema.description.trim() ? { description: schema.description } : {}),
      ...(placeholder ? { placeholder } : {}),
      kind,
      required: isRequired,
      defaultValue: secret || schema.default === undefined ? undefined : cloneJsonValue(schema.default as RuntimeJsonValue),
      ...(options ? { options } : {}),
      ...(typeof schema.minimum === "number" ? { min: schema.minimum } : {}),
      ...(typeof schema.maximum === "number" ? { max: schema.maximum } : {}),
      ...(inputPointer ? { inputPointer } : {}),
      ...(collapsible ? { collapsible: true } : {}),
      ...(serializeAsString ? { serializeAsString: true } : {}),
    };
  }

  for (const [name, rawProperty] of Object.entries(root.properties)) {
    if (excludeKeys.has(name) || !isObjectRecord(rawProperty)) continue;
    const schema = unwrapNullableSchema(rawProperty as RawSchema);
    const path = (enveloped ? "/values" : "") + panelInputPointer(name);
    if (uploadsByPointer.has(path)) {
      fields.push(buildField(name, name, schema, path, required.has(name)));
      continue;
    }
    if (!enveloped && primaryType(schema.type) === "object" && isObjectRecord(schema.properties)) {
      const nestedRequired = new Set(
        Array.isArray(schema.required) ? schema.required.filter((item): item is string => typeof item === "string") : [],
      );
      for (const [childName, childRaw] of Object.entries(schema.properties)) {
        if (!isObjectRecord(childRaw)) continue;
        const childPath = path + panelInputPointer(childName);
        if (excludeKeys.has(childName) || excludeKeys.has(childPath)) continue;
        const childSchema = unwrapNullableSchema(childRaw as RawSchema);
        const isChildRequired = required.has(name) && nestedRequired.has(childName);
        fields.push(buildField(childPath, childName, childSchema, childPath, isChildRequired, childPath));
      }
      continue;
    }
    fields.push(buildField(name, name, schema, path, required.has(name)));
  }
  return fields;
}

export type OperationInputDraft = Record<string, unknown>;

/** Builds initial dialog form values from the schema's defaults, field kinds, and optional prefill values. */
export function initialOperationInputDraft(
  fields: readonly OperationInputField[],
  initialValues?: Readonly<Record<string, unknown>>,
): OperationInputDraft {
  const draft: OperationInputDraft = {};
  for (const field of fields) {
    if (field.kind === "file") {
      draft[field.name] = null;
    } else if (field.kind === "boolean") {
      draft[field.name] = typeof field.defaultValue === "boolean" ? field.defaultValue : false;
    } else if (field.kind === "number" || field.kind === "integer") {
      draft[field.name] = typeof field.defaultValue === "number" ? String(field.defaultValue) : "";
    } else if (field.kind === "select") {
      draft[field.name] = field.defaultValue !== undefined ? cloneJsonValue(field.defaultValue) : undefined;
    } else if (field.kind === "string-array" || field.kind === "number-array") {
      draft[field.name] = Array.isArray(field.defaultValue)
        ? field.defaultValue.map(item => String(item)).join("\n")
        : typeof field.defaultValue === "string" ? field.defaultValue : "";
    } else if (field.kind === "json-object" || field.kind === "json-array") {
      draft[field.name] = typeof field.defaultValue === "string"
        ? field.defaultValue
        : field.defaultValue !== undefined ? JSON.stringify(field.defaultValue, null, 2) : "";
    } else {
      draft[field.name] = typeof field.defaultValue === "string" ? field.defaultValue : "";
    }
  }
  return applyOperationInputInitialValues(fields, draft, initialValues);
}

export type OperationInputValidationIssue =
  | { readonly kind: "required"; readonly field: OperationInputField }
  | { readonly kind: "number"; readonly field: OperationInputField }
  | { readonly kind: "integer"; readonly field: OperationInputField }
  | { readonly kind: "number-array"; readonly field: OperationInputField }
  | { readonly kind: "json-object"; readonly field: OperationInputField }
  | { readonly kind: "json-array"; readonly field: OperationInputField };

function parseStringArrayInput(text: string): string[] {
  const trimmed = text.trim();
  if (trimmed.startsWith("[")) {
    try {
      const parsed: unknown = JSON.parse(trimmed);
      if (Array.isArray(parsed) && parsed.every(item => typeof item === "string")) {
        return parsed;
      }
    } catch {
      // Fall back to line-delimited items.
    }
  }
  return trimmed.split(/\r?\n/u).map(line => line.trim()).filter(line => line.length > 0);
}

function parseNumberArrayInput(text: string): number[] | null {
  const trimmed = text.trim();
  if (trimmed.startsWith("[")) {
    try {
      const parsed: unknown = JSON.parse(trimmed);
      if (Array.isArray(parsed) && parsed.every(item => typeof item === "number" && Number.isFinite(item))) {
        return parsed;
      }
      return null;
    } catch {
      return null;
    }
  }
  const tokens = trimmed.split(/[\r\n,]+/u).map(token => token.trim()).filter(token => token.length > 0);
  const numbers: number[] = [];
  for (const token of tokens) {
    const parsed = Number(token);
    if (!Number.isFinite(parsed)) return null;
    numbers.push(parsed);
  }
  return numbers;
}

/**
 * Validates the dialog draft against required, numeric/integer, and structured JSON/array constraints and builds the
 * input object passed to operation execution (which may contain browser `File` objects prior to shared upload staging).
 */
export function buildOperationInput(
  fields: readonly OperationInputField[],
  draft: Readonly<OperationInputDraft>,
): { ok: true; value: Record<string, unknown> } | { ok: false; issues: readonly OperationInputValidationIssue[] } {
  const issues: OperationInputValidationIssue[] = [];
  let value: Record<string, unknown> = {};

  const assign = (field: OperationInputField, fieldValue: unknown) => {
    if (field.inputPointer) {
      value = writePanelUploadInput(value, field.inputPointer, fieldValue);
    } else {
      value[field.name] = fieldValue;
    }
  };

  for (const field of fields) {
    const raw = draft[field.name];
    if (field.kind === "file") {
      if (isBrowserFile(raw) || isPanelFileInput(raw)) {
        assign(field, raw);
      } else if (field.required) {
        issues.push({ kind: "required", field });
      }
      continue;
    }
    if (field.kind === "boolean") {
      assign(field, Boolean(raw));
      continue;
    }
    if (field.kind === "number" || field.kind === "integer") {
      const text = typeof raw === "number" ? String(raw) : typeof raw === "string" ? raw.trim() : "";
      if (!text) {
        if (field.required) issues.push({ kind: "required", field });
        continue;
      }
      const parsed = Number(text);
      if (!Number.isFinite(parsed)) {
        issues.push({ kind: "number", field });
        continue;
      }
      if (field.kind === "integer" && !Number.isInteger(parsed)) {
        issues.push({ kind: "integer", field });
        continue;
      }
      assign(field, parsed);
      continue;
    }
    if (field.kind === "select") {
      if (raw === undefined || raw === null || raw === "") {
        if (field.required) issues.push({ kind: "required", field });
        continue;
      }
      assign(field, raw as RuntimeJsonValue);
      continue;
    }
    if (field.kind === "string-array") {
      const text = typeof raw === "string" ? raw : "";
      if (!text.trim()) {
        if (field.required) issues.push({ kind: "required", field });
        continue;
      }
      assign(field, parseStringArrayInput(text));
      continue;
    }
    if (field.kind === "number-array") {
      const text = typeof raw === "string" ? raw : "";
      if (!text.trim()) {
        if (field.required) issues.push({ kind: "required", field });
        continue;
      }
      const parsed = parseNumberArrayInput(text);
      if (parsed === null) {
        issues.push({ kind: "number-array", field });
        continue;
      }
      assign(field, parsed);
      continue;
    }
    if (field.kind === "json-object") {
      const text = typeof raw === "string" ? raw.trim() : "";
      if (!text) {
        if (field.required) issues.push({ kind: "required", field });
        continue;
      }
      let parsed: unknown;
      try {
        parsed = JSON.parse(text);
      } catch {
        issues.push({ kind: "json-object", field });
        continue;
      }
      if (!isObjectRecord(parsed)) {
        issues.push({ kind: "json-object", field });
        continue;
      }
      assign(field, field.serializeAsString ? text : parsed);
      continue;
    }
    if (field.kind === "json-array") {
      const text = typeof raw === "string" ? raw.trim() : "";
      if (!text) {
        if (field.required) issues.push({ kind: "required", field });
        continue;
      }
      let parsed: unknown;
      try {
        parsed = JSON.parse(text);
      } catch {
        issues.push({ kind: "json-array", field });
        continue;
      }
      if (!Array.isArray(parsed) || !parsed.every(isObjectRecord)) {
        issues.push({ kind: "json-array", field });
        continue;
      }
      assign(field, parsed);
      continue;
    }
    const text = typeof raw === "string" ? raw : "";
    if (!text.trim()) {
      if (field.required) issues.push({ kind: "required", field });
      else if (field.defaultValue === "" || text !== "") assign(field, text);
      continue;
    }
    assign(field, text);
  }

  return issues.length > 0 ? { ok: false, issues } : { ok: true, value };
}
