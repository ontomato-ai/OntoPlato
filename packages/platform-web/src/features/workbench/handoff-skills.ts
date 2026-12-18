import { runtimeSkillRefSchema, type RuntimeSkillRef } from "@ontomato/contracts/agent-runtime-skills";

/**
 * The skill references a page-foot question hands to the workbench beside its text (`&skills=` next to `&prompt=`).
 * Only runtime identities cross the address; the workbench sends them with the page's context in the conversation it
 * continues, as it does the text.
 */
export function encodeHandoffSkills(skills: readonly RuntimeSkillRef[]): string | undefined {
  return skills.length ? JSON.stringify(skills) : undefined;
}

/**
 * Reads the handed-over references. An address that does not carry a contract-shaped list carries none: the question
 * goes as plain text rather than with references guessed from a malformed value.
 */
export function decodeHandoffSkills(value: string | null): RuntimeSkillRef[] | undefined {
  if (!value) return undefined;
  try {
    const parsed = runtimeSkillRefSchema.array().safeParse(JSON.parse(value));
    return parsed.success && parsed.data.length ? parsed.data : undefined;
  } catch {
    return undefined;
  }
}
