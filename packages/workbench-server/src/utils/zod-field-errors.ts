import type { z } from "zod";
import type { FormFieldError } from "@ontomato/contracts/form-fields";
import { zodFieldIssues } from "@ontomato/contracts/zod-field-issues";
import { tForLocale } from "../i18n";

/**
 * Localizes contract validation issues as form field errors stating the violated constraint. An issue a contract
 * refinement names by key takes `issueMessages.<key>` when the owner gives that prefix, otherwise its rule's message.
 */
export function zodIssuesToFieldErrors(
  issues: readonly z.ZodIssue[],
  options: {
    locale?: string;
    fieldFor?: (path: readonly (string | number)[]) => string | undefined;
    input?: unknown;
    issueMessages?: string;
  } = {},
): FormFieldError[] {
  return zodFieldIssues(issues, options).map(({ field, code, rule, params, issueKey }) => ({
    field,
    code,
    message: issueKey && options.issueMessages
      ? tForLocale(options.locale, `${options.issueMessages}.${issueKey}`)
      : tForLocale(options.locale, `validation.field.${rule}`, params),
  }));
}
