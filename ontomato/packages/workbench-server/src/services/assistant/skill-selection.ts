import { runtimeSkillKey, type RuntimeSkillRef } from "@ontomato/contracts/agent-runtime-skills";

/** Configured skills deduplicated by runtime identity. */
export function configuredAssistantSkills(
  agent: { kind?: string; skills: readonly RuntimeSkillRef[] },
): RuntimeSkillRef[] {
  return [...new Map(agent.skills.map(ref => [runtimeSkillKey(ref), ref])).values()];
}
