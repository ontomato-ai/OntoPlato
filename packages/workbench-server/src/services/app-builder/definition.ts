import type { AgentRef } from "@ontomato/contracts/agent-channel";
import { platformSkillRef, type RuntimeSkillRef } from "@ontomato/contracts/agent-runtime-skills";

export const APP_BUILDER_KIND = "app-builder";
export function isAppBuilderKind(kind: string) { return kind === APP_BUILDER_KIND; }
export const APP_BUILDER_SKILL: RuntimeSkillRef = platformSkillRef("ontoplato-app-builder");
export const APP_BUILDER = {
  kind: APP_BUILDER_KIND,
  applicationId: "app-builder",
  name: "App builder",
  description: "Build and publish hosted applications",
  skills: [
    APP_BUILDER_SKILL,
    platformSkillRef("ontoplato-capability-builder"),
    platformSkillRef("ontoplato-query"),
    platformSkillRef("ontoplato-page-operator"),
  ],
  delegationTargets: [] as readonly AgentRef[],
};
