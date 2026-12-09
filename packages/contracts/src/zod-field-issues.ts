import { z } from "zod";
import { formFieldPointer, type FormFieldError } from "./form-fields";
import type { ZodFieldRule } from "./zod-field-rules";

export type { ZodFieldRule } from "./zod-field-rules";

const ruleCodes: Readonly<Record<ZodFieldRule, FormFieldError["code"]>> = {
  required: "required",
  minLength: "invalid_format", maxLength: "value_too_long",
  minItems: "invalid_array", maxItems: "invalid_array", invalidArray: "invalid_array",
  minNumber: "invalid_number", gtNumber: "invalid_number", maxNumber: "invalid_number", ltNumber: "invalid_number",
  invalidInteger: "invalid_number", invalidNumber: "invalid_number",
  invalidObject: "invalid_object", invalidOption: "invalid_option",
  invalidBoolean: "invalid_format", invalidUrl: "invalid_format", invalidEmail: "invalid_format", invalidFormat: "invalid_format",
};

/** A validation issue as a form field error before localization: the field, its code, the rule and the rule's limits. */
export interface ZodFieldIssue {
  field: string;
  code: FormFieldError["code"];
  rule: ZodFieldRule;
  params: Record<string, number>;
  /** The owner message a contract refinement names when its generic rule cannot say what is wrong. */
  issueKey?: string;
}

function isBlank(value: unknown): boolean {
  return value === undefined || value === null || (typeof value === "string" && value.trim() === "");
}

function valueAt(root: unknown, path: readonly (string | number)[]): unknown {
  let current = root;
  for (const segment of path) {
    if (current === null || typeof current !== "object") return undefined;
    current = (current as Record<string | number, unknown>)[segment];
  }
  return current;
}

function pointer(path: readonly (string | number)[]): string {
  return path.map((segment) => formFieldPointer("/", String(segment))).join("");
}

function branchPenalty(issues: readonly z.ZodIssue[], basePathLength: number): [number, number] {
  const discriminatorMismatch = issues.some((issue) =>
    (issue.code === z.ZodIssueCode.invalid_literal || issue.code === z.ZodIssueCode.invalid_union_discriminator)
    && issue.path.length <= basePathLength + 1);
  return [discriminatorMismatch ? 1 : 0, issues.length];
}

/** Replaces each invalid_union issue with the concrete issues of the branch closest to the submitted value. */
function unwrapZodIssues(issues: readonly z.ZodIssue[]): z.ZodIssue[] {
  return issues.flatMap((issue) => {
    if (issue.code !== z.ZodIssueCode.invalid_union || issue.unionErrors.length === 0) return [issue];
    const best = issue.unionErrors.reduce((chosen, candidate) => {
      const [chosenMismatch, chosenCount] = branchPenalty(chosen.issues, issue.path.length);
      const [candidateMismatch, candidateCount] = branchPenalty(candidate.issues, issue.path.length);
      if (candidateMismatch !== chosenMismatch) return candidateMismatch < chosenMismatch ? candidate : chosen;
      return candidateCount < chosenCount ? candidate : chosen;
    });
    return unwrapZodIssues(best.issues);
  });
}

/**
 * Zod reports a union's branch issues at absolute paths. A transform that parses a child schema itself and forwards
 * the issues gets them relative to the child; ctx.addIssue rebases the issue's own path but not its union branches,
 * so the forwarder rebases those.
 */
export function rebaseForwardedUnionIssue(issue: z.ZodIssue, basePath: readonly (string | number)[]): z.ZodIssue {
  if (issue.code !== z.ZodIssueCode.invalid_union) return issue;
  const rebase = (inner: z.ZodIssue): z.ZodIssue => {
    const rebased = { ...inner, path: [...basePath, ...inner.path] };
    return rebased.code === z.ZodIssueCode.invalid_union ? rebaseForwardedUnionIssue(rebased, basePath) : rebased;
  };
  return { ...issue, unionErrors: issue.unionErrors.map((error) => new z.ZodError(error.issues.map(rebase))) };
}

function rule(issue: z.ZodIssue, blank: boolean): { rule: ZodFieldRule; params?: Record<string, number>; issueKey?: string } {
  switch (issue.code) {
    case z.ZodIssueCode.custom:
      return typeof issue.params?.issueKey === "string"
        ? { rule: issue.params.rule as ZodFieldRule, issueKey: issue.params.issueKey }
        : { rule: "invalidFormat" };
    case z.ZodIssueCode.invalid_type:
      if (issue.received === "undefined" || issue.received === "null") return { rule: "required" };
      if (issue.expected === "integer") return { rule: "invalidInteger" };
      if (issue.expected === "number") return { rule: "invalidNumber" };
      if (issue.expected === "boolean") return { rule: "invalidBoolean" };
      if (issue.expected === "array") return { rule: "invalidArray" };
      if (issue.expected === "object") return { rule: "invalidObject" };
      return { rule: "invalidFormat" };
    case z.ZodIssueCode.too_small: {
      const min = Number(issue.minimum);
      const least = issue.inclusive ? min : min + 1;
      if ((issue.type === "string" || issue.type === "array") && least <= 1) return { rule: "required" };
      if (issue.type === "string") return { rule: "minLength", params: { min: least } };
      if (issue.type === "array") return { rule: "minItems", params: { min: least } };
      if (issue.type === "number" || issue.type === "bigint") return { rule: issue.inclusive ? "minNumber" : "gtNumber", params: { min } };
      return { rule: "invalidFormat" };
    }
    case z.ZodIssueCode.too_big: {
      const max = Number(issue.maximum);
      const most = issue.inclusive ? max : max - 1;
      if (issue.type === "string") return { rule: "maxLength", params: { max: most } };
      if (issue.type === "array") return { rule: "maxItems", params: { max: most } };
      if (issue.type === "number" || issue.type === "bigint") return { rule: issue.inclusive ? "maxNumber" : "ltNumber", params: { max } };
      return { rule: "invalidFormat" };
    }
    case z.ZodIssueCode.invalid_string:
      if (blank) return { rule: "required" };
      if (issue.validation === "url") return { rule: "invalidUrl" };
      if (issue.validation === "email") return { rule: "invalidEmail" };
      return { rule: "invalidFormat" };
    case z.ZodIssueCode.invalid_enum_value:
    case z.ZodIssueCode.invalid_literal:
      return { rule: blank ? "required" : "invalidOption" };
    case z.ZodIssueCode.invalid_union_discriminator:
    case z.ZodIssueCode.unrecognized_keys:
      return { rule: "invalidOption" };
    case z.ZodIssueCode.not_multiple_of:
      return { rule: "invalidNumber" };
    default:
      return { rule: "invalidFormat" };
  }
}

/**
 * The single conversion from contract validation issues to form fields: the field each issue belongs to (one issue
 * per field), its form error code, and the rule with its limits for the owner to localize. With `input`, a blank value
 * that fails a pattern or an option list is reported as required. Without `fieldFor`, issues go to their own path and
 * unrecognized keys each to their own field.
 */
export function zodFieldIssues(
  issues: readonly z.ZodIssue[],
  options: { fieldFor?: (path: readonly (string | number)[]) => string | undefined; input?: unknown } = {},
): ZodFieldIssue[] {
  const seen = new Set<string>();
  const result: ZodFieldIssue[] = [];
  const add = (field: string | undefined, issue: z.ZodIssue) => {
    if (!field || seen.has(field)) return;
    seen.add(field);
    const blank = options.input !== undefined && isBlank(valueAt(options.input, issue.path));
    const { rule: name, params = {}, issueKey } = rule(issue, blank);
    result.push({ field, code: ruleCodes[name], rule: name, params, ...(issueKey && { issueKey }) });
  };
  for (const issue of unwrapZodIssues(issues)) {
    if (options.fieldFor) add(options.fieldFor(issue.path), issue);
    else if (issue.code === z.ZodIssueCode.unrecognized_keys)
      for (const key of issue.keys) add(pointer(issue.path) + formFieldPointer("/", key), issue);
    else add(pointer(issue.path) || "/", issue);
  }
  return result;
}
