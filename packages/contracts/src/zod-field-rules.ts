/** The constraint a validation issue states. Every owner keeps one localized message per rule. */
export type ZodFieldRule =
  | "required" | "minLength" | "maxLength" | "minItems" | "maxItems"
  | "minNumber" | "gtNumber" | "maxNumber" | "ltNumber" | "invalidInteger" | "invalidNumber"
  | "invalidBoolean" | "invalidArray" | "invalidObject" | "invalidUrl" | "invalidEmail" | "invalidOption" | "invalidFormat";

/**
 * Names a contract refinement's message by key and rule, so owners localize it by key (or by rule when they have no
 * message for the key) instead of matching the refinement's English text.
 */
export function fieldIssue(issueKey: string, rule: ZodFieldRule) {
  return { params: { issueKey, rule } };
}
