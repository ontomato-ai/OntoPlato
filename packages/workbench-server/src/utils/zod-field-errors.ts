import { z } from "zod";
import { formFieldPointer, type FormFieldError } from "@ontomato/contracts/form-fields";
import { tForLocale } from "../i18n";

export type CustomZodIssueFormatter = (
  issue: z.ZodIssue,
  locale?: string,
) => { code?: FormFieldError["code"]; message: string } | undefined;

function branchPenalty(issues: readonly z.ZodIssue[], basePathLength: number): [number, number] {
  const discriminatorMismatch = issues.some(
    (issue) =>
      (issue.code === z.ZodIssueCode.invalid_literal
        || issue.code === z.ZodIssueCode.invalid_union_discriminator)
      && issue.path.length <= basePathLength + 1,
  );
  return [discriminatorMismatch ? 1 : 0, issues.length];
}

function mergeUnionPath(
  outerPath: readonly (string | number)[],
  innerPath: readonly (string | number)[],
): (string | number)[] {
  if (outerPath.length === 0) return [...innerPath];
  for (let prefixLen = 0; prefixLen <= outerPath.length; prefixLen++) {
    const overlapLen = outerPath.length - prefixLen;
    if (overlapLen > innerPath.length) continue;
    let matches = true;
    for (let i = 0; i < overlapLen; i++) {
      if (outerPath[prefixLen + i] !== innerPath[i]) {
        matches = false;
        break;
      }
    }
    if (matches) return [...outerPath.slice(0, prefixLen), ...innerPath];
  }
  return [...outerPath, ...innerPath];
}

/**
 * Unwraps Zod `invalid_union` issues into the closest matching branch's concrete field issues so callers can report
 * specific field constraints (required, max length, etc.) instead of a generic union mismatch.
 */
export function unwrapZodIssues(issues: readonly z.ZodIssue[]): z.ZodIssue[] {
  const unwrapped: z.ZodIssue[] = [];
  for (const issue of issues) {
    if (issue.code === z.ZodIssueCode.invalid_union && issue.unionErrors.length > 0) {
      const basePathLength = issue.path.length;
      const best = issue.unionErrors.reduce((chosen, candidate) => {
        const [chosenDisc, chosenCount] = branchPenalty(chosen.issues, basePathLength);
        const [candDisc, candCount] = branchPenalty(candidate.issues, basePathLength);
        if (candDisc !== chosenDisc) return candDisc < chosenDisc ? candidate : chosen;
        return candCount < chosenCount ? candidate : chosen;
      });
      const rebased = best.issues.map((inner) => ({
        ...inner,
        path: mergeUnionPath(issue.path, inner.path),
      }));
      unwrapped.push(...unwrapZodIssues(rebased));
      continue;
    }
    unwrapped.push(issue);
  }
  return unwrapped;
}

/** Maps a Zod issue to the canonical `FormFieldError["code"]`. */
export function zodIssueCode(issue: z.ZodIssue): FormFieldError["code"] {
  if (
    issue.code === z.ZodIssueCode.invalid_enum_value
    || issue.code === z.ZodIssueCode.invalid_literal
    || issue.code === z.ZodIssueCode.invalid_union_discriminator
    || issue.code === z.ZodIssueCode.unrecognized_keys
  ) {
    return "invalid_option";
  }
  if (issue.code === z.ZodIssueCode.invalid_type) {
    if (issue.received === "undefined" || issue.received === "null") return "required";
    if (issue.expected === "number" || issue.expected === "integer") return "invalid_number";
    if (issue.expected === "array") return "invalid_array";
    if (issue.expected === "object") return "invalid_object";
  }
  if (issue.code === z.ZodIssueCode.too_small) {
    if ((issue.type === "string" || issue.type === "array") && issue.minimum === 1 && issue.inclusive) return "required";
    if (issue.type === "number" || issue.type === "bigint") return "invalid_number";
  }
  if (issue.code === z.ZodIssueCode.too_big) {
    if (issue.type === "string") return "value_too_long";
    if (issue.type === "number" || issue.type === "bigint") return "invalid_number";
  }
  if (issue.code === z.ZodIssueCode.not_multiple_of) return "invalid_number";
  return "invalid_format";
}

function valueAtPath(root: unknown, path: readonly (string | number)[]): unknown {
  let current: unknown = root;
  for (const segment of path) {
    if (current === null || typeof current !== "object") return undefined;
    current = (current as Record<string | number, unknown>)[segment];
  }
  return current;
}

function isBlankValue(value: unknown): boolean {
  return value === undefined || value === null || (typeof value === "string" && value.trim() === "");
}

/**
 * Converts a Zod issue into a localized user-facing field error stating the violated constraint (required, max length,
 * numeric range, format, etc.) rather than exposing raw English Zod messages or generic placeholders.
 */
export function localizeZodIssue(
  issue: z.ZodIssue,
  locale?: string,
  custom?: CustomZodIssueFormatter,
  hasValue = false,
  value?: unknown,
): { code: FormFieldError["code"]; message: string } {
  const matched = custom?.(issue, locale);
  if (matched) {
    return { code: matched.code ?? zodIssueCode(issue), message: matched.message };
  }

  const code = zodIssueCode(issue);
  const t = (key: string, params?: Record<string, string | number>) =>
    tForLocale(locale, `validation.field.${key}`, params);

  if (
    hasValue
    && isBlankValue(value)
    && (issue.code === z.ZodIssueCode.invalid_string
      || issue.code === z.ZodIssueCode.invalid_enum_value
      || issue.code === z.ZodIssueCode.invalid_literal)
  ) {
    return { code: "required", message: t("required") };
  }

  switch (issue.code) {
    case z.ZodIssueCode.invalid_type: {
      if (issue.received === "undefined" || issue.received === "null") {
        return { code: "required", message: t("required") };
      }
      if (issue.expected === "integer") return { code: "invalid_number", message: t("invalidInteger") };
      if (issue.expected === "number") return { code: "invalid_number", message: t("invalidNumber") };
      if (issue.expected === "boolean") return { code: "invalid_format", message: t("invalidBoolean") };
      if (issue.expected === "array") return { code: "invalid_array", message: t("invalidArray") };
      if (issue.expected === "object") return { code: "invalid_object", message: t("invalidObject") };
      return { code, message: t("invalidFormat") };
    }
    case z.ZodIssueCode.too_small: {
      const min = Number(issue.minimum);
      if (issue.type === "string") {
        if (min <= 1 && issue.inclusive) return { code: "required", message: t("required") };
        return { code: "invalid_format", message: t("minLength", { min: issue.inclusive ? min : min + 1 }) };
      }
      if (issue.type === "array") {
        if (min <= 1 && issue.inclusive) return { code: "required", message: t("required") };
        return { code: "invalid_array", message: t("minItems", { min: issue.inclusive ? min : min + 1 }) };
      }
      if (issue.type === "number" || issue.type === "bigint") {
        return {
          code: "invalid_number",
          message: issue.inclusive ? t("minNumber", { min }) : t("gtNumber", { min }),
        };
      }
      return { code, message: t("invalidFormat") };
    }
    case z.ZodIssueCode.too_big: {
      const max = Number(issue.maximum);
      if (issue.type === "string") {
        return { code: "value_too_long", message: t("maxLength", { max: issue.inclusive ? max : max - 1 }) };
      }
      if (issue.type === "array") {
        return { code: "invalid_array", message: t("maxItems", { max: issue.inclusive ? max : max - 1 }) };
      }
      if (issue.type === "number" || issue.type === "bigint") {
        return {
          code: "invalid_number",
          message: issue.inclusive ? t("maxNumber", { max }) : t("ltNumber", { max }),
        };
      }
      return { code, message: t("invalidFormat") };
    }
    case z.ZodIssueCode.invalid_string: {
      if (issue.validation === "url") return { code: "invalid_format", message: t("invalidUrl") };
      if (issue.validation === "email") return { code: "invalid_format", message: t("invalidEmail") };
      return { code: "invalid_format", message: t("invalidFormat") };
    }
    case z.ZodIssueCode.invalid_enum_value:
    case z.ZodIssueCode.invalid_literal:
    case z.ZodIssueCode.invalid_union_discriminator:
    case z.ZodIssueCode.unrecognized_keys:
      return { code: "invalid_option", message: t("invalidOption") };
    case z.ZodIssueCode.not_multiple_of:
      return { code: "invalid_number", message: t("invalidNumber") };
    default:
      return { code, message: t("invalidFormat") };
  }
}

export function zodPathPointer(path: readonly (string | number)[]): string {
  if (path.length === 0) return "/";
  return path.map((segment) => formFieldPointer("/", String(segment))).join("");
}

/**
 * Converts a list of Zod issues into deduplicated localized `FormFieldError` entries.
 */
export function zodIssuesToFieldErrors(
  issues: readonly z.ZodIssue[],
  options: {
    locale?: string;
    fieldFor?: (path: readonly (string | number)[], issue: z.ZodIssue) => string | undefined;
    custom?: CustomZodIssueFormatter;
    input?: unknown;
  } = {},
): FormFieldError[] {
  const fieldFor = options.fieldFor ?? ((path) => zodPathPointer(path));
  const hasInput = Object.prototype.hasOwnProperty.call(options, "input");
  const seen = new Set<string>();
  const errors: FormFieldError[] = [];
  for (const issue of unwrapZodIssues(issues)) {
    if (issue.code === z.ZodIssueCode.unrecognized_keys && !options.fieldFor) {
      const base = issue.path.map((segment) => formFieldPointer("/", String(segment))).join("");
      const { code, message } = localizeZodIssue(issue, options.locale, options.custom);
      for (const key of issue.keys) {
        const field = base + formFieldPointer("/", key);
        if (seen.has(field)) continue;
        seen.add(field);
        errors.push({ field, code, message });
      }
      continue;
    }
    const field = fieldFor(issue.path, issue);
    if (!field || seen.has(field)) continue;
    seen.add(field);
    const val = hasInput ? valueAtPath(options.input, issue.path) : undefined;
    const { code, message } = localizeZodIssue(issue, options.locale, options.custom, hasInput, val);
    errors.push({ field, code, message });
  }
  return errors;
}

export { valueAtPath as zodValueAtPath };
