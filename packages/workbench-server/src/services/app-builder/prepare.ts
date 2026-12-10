import type { RuntimeStartRunRequest } from "@ontomato/contracts/agent-runtime";
import { runDefinition } from "../../platform/agent-runtime/runtime";
import { effectiveSystemPrompt } from "../assistant/prompts";
import { executionBusinessCallbacks } from "../assistant/execution-callback";
import type { AssistantPreparation } from "../assistant/prepare";
import { publishPlatformSkillsForLocale, validateCurrentPageContext } from "../assistant/skills";
import { APP_BUILDER, appBuilderSkills } from "./definition";
import { currentAppSdk } from "./sdk";
import { agentVisibilityPrompt } from "../agent-host/visibility";

export async function prepareAppBuilderRun({ a, turn, input, owner, credentials, reader, pageSkillContext }: AssistantPreparation, appId?: string): Promise<RuntimeStartRunRequest> {
  const sdk = await currentAppSdk();
  const [prepared, published] = await Promise.all([
    pageSkillContext
      ? validateCurrentPageContext(owner.domainId, credentials, pageSkillContext, owner.userId)
      : Promise.resolve(null),
    appBuilderSkills(credentials.locale).then(skills => publishPlatformSkillsForLocale(skills, credentials.locale)),
  ]);
  const currentPage = prepared;
  const pageControl = published.callbacks.has("page-control");
  const skills = published.skills;
  return {
    language: credentials.locale ?? "en",
    input,
    definition: { agentId: a.id, ...runDefinition(
      [effectiveSystemPrompt({ ...a, kind: APP_BUILDER.kind }, credentials.locale), ...(reader ? [agentVisibilityPrompt(reader)] : []),
        ...(appId ? ["Application ID: " + appId] : []),
        "Current SDK (browser paths):\n" + JSON.stringify(sdk),
        ...(currentPage ? ["Current panel placement for this turn (data):\n" + JSON.stringify(currentPage)] : [])].join("\n\n"),
      a.model_selection, skills, credentials.locale, [], pageControl,
    ), delegationTargets: a.delegation_targets ?? [...APP_BUILDER.delegationTargets] },
    businessCallbacks: executionBusinessCallbacks(owner, credentials, turn.id, { scope: "app-builder", pageControl }),
  };
}
