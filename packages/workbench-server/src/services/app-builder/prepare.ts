import type { RuntimeStartRunRequest } from "@ontomato/contracts/agent-runtime";
import { runDefinition } from "../../platform/agent-runtime/runtime";
import { effectiveSystemPrompt } from "../assistant/prompts";
import { prepareSkillCallbacks, type AssistantPreparation } from "../assistant/prepare";
import { publishPlatformSkillsForLocale, validateCurrentPageContext } from "../assistant/skills";
import { APP_BUILDER, appBuilderSkills } from "./definition";
import { currentAppSdk } from "./sdk";
import { agentVisibilityPrompt } from "../agent-host/visibility";

export async function prepareAppBuilderRun(preparation: AssistantPreparation, appId?: string): Promise<RuntimeStartRunRequest> {
  const { a, input, owner, credentials, reader, pageSkillContext } = preparation;
  const sdk = await currentAppSdk();
  const [currentPage, published] = await Promise.all([
    pageSkillContext
      ? validateCurrentPageContext(owner.domainId, credentials, pageSkillContext, owner.userId)
      : Promise.resolve(null),
    appBuilderSkills(credentials.locale).then(skills => publishPlatformSkillsForLocale(skills, credentials.locale)),
  ]);
  const { skills, callbacks } = published;
  const { businessCallbacks } = await prepareSkillCallbacks(callbacks, preparation);
  return {
    language: credentials.locale ?? "en",
    input,
    definition: { agentId: a.id, ...runDefinition(
      [effectiveSystemPrompt({ ...a, kind: APP_BUILDER.kind }, credentials.locale), ...(reader ? [agentVisibilityPrompt(reader)] : []),
        ...(appId ? ["Application ID: " + appId] : []),
        "Current SDK (browser paths):\n" + JSON.stringify(sdk),
        ...(currentPage ? ["Current panel placement for this turn (data):\n" + JSON.stringify(currentPage)] : [])].join("\n\n"),
      a.model_selection, skills, credentials.locale, [], callbacks.has("page-control"),
    ), delegationTargets: a.delegation_targets ?? [...APP_BUILDER.delegationTargets] },
    businessCallbacks,
  };
}
