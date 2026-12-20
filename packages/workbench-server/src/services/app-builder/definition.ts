import type { AgentRef } from "@ontomato/contracts/agent-channel";
import { platformSkillRef, type RuntimeSkillRef } from "@ontomato/contracts/agent-runtime-skills";
import { skillRegistryManager } from "../skills/registry-manager";
import { GEWU_SKILLS } from "../gewu/agent";

export const APP_BUILDER_KIND = "app-builder";
export function isAppBuilderKind(kind: string) { return kind === APP_BUILDER_KIND; }
export const APP_BUILDER_SKILL: RuntimeSkillRef = platformSkillRef("ontoplato-app-builder");
export const APP_BUILDER = {
  kind: APP_BUILDER_KIND,
  applicationId: "app-builder",
  name: "App builder",
  description: "Build and publish hosted applications",
  delegationTargets: [] as readonly AgentRef[],
};

/**
 * The app builder carries platform skills except the private modeling tools of the Gewu system agent.
 * What each skill may do is still decided by the initiator's permissions.
 */
export async function appBuilderSkills(locale?: string): Promise<RuntimeSkillRef[]> {
  const reserved = new Set<string>(GEWU_SKILLS);
  return (await skillRegistryManager.publicSkills(locale)).filter(meta => !reserved.has(meta.id))
    .map(meta => platformSkillRef(meta.id));
}
