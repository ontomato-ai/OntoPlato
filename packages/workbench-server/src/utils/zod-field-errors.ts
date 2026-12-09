import { z } from "zod";
import { formFieldPointer, type FormFieldError } from "@ontomato/contracts/form-fields";
import { unwrapZodIssues, zodIssueCode, zodPathPointer, zodValueAtPath } from "@ontomato/contracts/zod-field-issues";
export { unwrapZodIssues, zodPathPointer } from "@ontomato/contracts/zod-field-issues";
import { tForLocale } from "../i18n";

export type CustomZodIssueFormatter = (
  issue: z.ZodIssue,
  locale?: string,
) => { code?: FormFieldError["code"]; message: string } | undefined;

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
    const val = hasInput ? zodValueAtPath(options.input, issue.path) : undefined;
    const { code, message } = localizeZodIssue(issue, options.locale, options.custom, hasInput, val);
    errors.push({ field, code, message });
  }
  return errors;
}

export { zodValueAtPath };
