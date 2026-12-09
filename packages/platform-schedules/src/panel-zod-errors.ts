import { z } from "zod";
import { unwrapZodIssues, zodIssueToFieldError } from "@ontomato/contracts/zod-field-issues";
import { formFieldPointer, type FormFieldError } from "@ontomato/contracts/form-fields";

type Translate = (key: string, params?: Record<string, string | number>) => string;
type Converted = NonNullable<ReturnType<typeof zodIssueToFieldError>>;

/** Maps a panel draft issue path to the field path shown by this owner. */
export function scheduledDraftField(path: readonly (string | number)[]): string {
  return path.slice(path[0] === "parameters" ? 1 : 0)
    .reduce<string>((prefix, key) => formFieldPointer(`${prefix}/`, String(key)), "");
}

function messageKey(issue: z.ZodIssue, code: Converted["code"]): string {
  if (issue.code === z.ZodIssueCode.invalid_string && issue.validation === "email") return "platformSchedules.form.emailInvalid";
  if (issue.code === z.ZodIssueCode.too_small && (issue.type === "number" || issue.type === "bigint"))
    return issue.inclusive ? "platformSchedules.form.minNumber" : "platformSchedules.form.gtNumber";
  if (issue.code === z.ZodIssueCode.too_big && (issue.type === "number" || issue.type === "bigint"))
    return issue.inclusive ? "platformSchedules.form.maxNumber" : "platformSchedules.form.ltNumber";
  if (code === "required") return "platformSchedules.form.required";
  if (code === "value_too_long") return "platformSchedules.form.tooLong";
  if (code === "invalid_number") return "platformSchedules.form.invalidNumber";
  if (code === "invalid_option") return "platformSchedules.form.invalidOption";
  return "platformSchedules.form.invalidFormat";
}

function params(issue: z.ZodIssue, converted: Converted): Record<string, string | number> {
  if (issue.code === z.ZodIssueCode.too_small) return { min: Number(issue.minimum) };
  if (issue.code === z.ZodIssueCode.too_big) return { max: Number(issue.maximum) };
  return converted.params;
}

/** Converts contract validation issues to panel field errors and localizes them with this owner's text. */
export function scheduleZodFieldErrors(
  issues: readonly z.ZodIssue[], translate: Translate,
  fieldFor: (path: readonly (string | number)[], issue: z.ZodIssue) => string | undefined,
  custom?: (issue: z.ZodIssue, converted: Converted) => string | undefined,
): FormFieldError[] {
  const seen = new Set<string>();
  const out: FormFieldError[] = [];
  for (const issue of unwrapZodIssues(issues)) {
    const converted = zodIssueToFieldError(issue, fieldFor);
    if (!converted || seen.has(converted.field)) continue;
    seen.add(converted.field);
    out.push({ field: converted.field, code: converted.code,
      message: custom?.(issue, converted) ?? translate(messageKey(issue, converted.code), params(issue, converted)) });
  }
  return out;
}
