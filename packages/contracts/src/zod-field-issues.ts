import { z } from "zod";
import { formFieldPointer, type FormFieldError } from "./form-fields";

function branchPenalty(issues: readonly z.ZodIssue[], basePathLength: number): [number, number] {
  const discriminatorMismatch = issues.some((issue) =>
    (issue.code === z.ZodIssueCode.invalid_literal || issue.code === z.ZodIssueCode.invalid_union_discriminator)
    && issue.path.length <= basePathLength + 1);
  return [discriminatorMismatch ? 1 : 0, issues.length];
}

/** Unwraps invalid_union issues into the closest matching branch's concrete field issues. */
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
      unwrapped.push(...unwrapZodIssues(best.issues.map((inner) => ({ ...inner, path: inner.path }))));
    } else unwrapped.push(issue);
  }
  return unwrapped;
}

/** Rebases branch issues of a union parsed in a child schema before forwarding it through transform ctx.addIssue. */
export function rebaseForwardedUnionIssue(issue: z.ZodIssue, basePath: readonly (string | number)[]): z.ZodIssue {
  if (issue.code !== z.ZodIssueCode.invalid_union) return issue;
  const rebase = (inner: z.ZodIssue): z.ZodIssue => {
    const rebased = { ...inner, path: [...basePath, ...inner.path] };
    return rebased.code === z.ZodIssueCode.invalid_union
      ? rebaseForwardedUnionIssue(rebased, basePath)
      : rebased;
  };
  return { ...issue, unionErrors: issue.unionErrors.map((error) => new z.ZodError(error.issues.map(rebase))) };
}

/** Maps a Zod issue to the canonical form field error code. */
export function zodIssueCode(issue: z.ZodIssue): FormFieldError["code"] {
  if (issue.code === z.ZodIssueCode.invalid_enum_value || issue.code === z.ZodIssueCode.invalid_literal || issue.code === z.ZodIssueCode.invalid_union_discriminator || issue.code === z.ZodIssueCode.unrecognized_keys) return "invalid_option";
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

/** Numeric or text constraint carried by a Zod issue, for the owner to localize. */
export function zodIssueParams(issue: z.ZodIssue): Record<string, string | number> {
  if (issue.code === z.ZodIssueCode.too_small) return { min: Number(issue.minimum) };
  if (issue.code === z.ZodIssueCode.too_big) return { max: Number(issue.maximum) };
  return {};
}

export function zodPathPointer(path: readonly (string | number)[]): string {
  if (path.length === 0) return "/";
  return path.map((segment) => formFieldPointer("/", String(segment))).join("");
}

export function zodValueAtPath(root: unknown, path: readonly (string | number)[]): unknown {
  let current: unknown = root;
  for (const segment of path) {
    if (current === null || typeof current !== "object") return undefined;
    current = (current as Record<string | number, unknown>)[segment];
  }
  return current;
}

/** The contract-level conversion: validation issue to form field, canonical code, and localization parameters. */
export function zodIssueToFieldError(
  issue: z.ZodIssue,
  fieldFor: (path: readonly (string | number)[], issue: z.ZodIssue) => string | undefined = (path) => zodPathPointer(path),
): { field: string; code: FormFieldError["code"]; params: Record<string, string | number> } | undefined {
  const field = fieldFor(issue.path, issue);
  return field ? { field, code: zodIssueCode(issue), params: zodIssueParams(issue) } : undefined;
}
