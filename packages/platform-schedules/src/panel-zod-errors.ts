import type { z } from "zod";
import { zodFieldIssues } from "@ontomato/contracts/zod-field-issues";
import { formFieldPointer, type FormFieldError } from "@ontomato/contracts/form-fields";

type Translate = (key: string, params?: Record<string, string | number>) => string;

/** Maps a panel draft issue path to the field path shown by this owner. */
export function scheduledDraftField(path: readonly (string | number)[]): string {
  return path.slice(path[0] === "parameters" ? 1 : 0)
    .reduce<string>((prefix, key) => formFieldPointer(`${prefix}/`, String(key)), "");
}

/** Localizes contract validation issues with this owner's message for each rule. */
export function scheduleZodFieldErrors(
  issues: readonly z.ZodIssue[], translate: Translate,
  fieldFor: (path: readonly (string | number)[]) => string | undefined,
): FormFieldError[] {
  return zodFieldIssues(issues, { fieldFor }).map(({ field, code, rule, params }) => ({
    field, code, message: translate(`platformSchedules.validation.${rule}`, params),
  }));
}
