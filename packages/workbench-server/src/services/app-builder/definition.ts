import type { AgentRef } from "@ontomato/contracts/agent-channel";
import { platformSkillRef, type RuntimeSkillRef } from "@ontomato/contracts/agent-runtime-skills";
import { skillRegistryManager } from "../../core/skills/registry/manager";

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
 * The app builder carries every platform skill in the catalogue for the caller's language, so a platform skill added
 * later comes with it. What each skill may do is still decided by the initiator's permissions.
 */
export async function appBuilderSkills(locale?: string): Promise<RuntimeSkillRef[]> {
  return (await skillRegistryManager.publicSkills(locale)).map(meta => platformSkillRef(meta.id));
}
