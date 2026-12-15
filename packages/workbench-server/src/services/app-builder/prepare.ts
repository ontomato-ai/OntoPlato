import { assistantAgentDefinitionSchema } from "@ontomato/contracts/assistant-chat";
import type { RuntimeStartRunRequest } from "@ontomato/contracts/agent-runtime";
import { resolveLocale } from "../../i18n";
import { runDefinition } from "../../platform/agent-runtime/runtime";
import { effectiveSystemPrompt } from "../assistant/prompts";
import { prepareSkillCallbacks, type AssistantPreparation } from "../assistant/prepare";
import { prepareSystemAgentSkills } from "../assistant/skills";
import { APP_BUILDER, appBuilderSkills } from "./definition";
import { currentAppSdk } from "./sdk";
import { agentVisibilityPrompt } from "../agent-host/visibility";

export async function prepareAppBuilderRun(preparation: AssistantPreparation, appId?: string): Promise<RuntimeStartRunRequest> {
  const { a, turn, input, owner, credentials, reader, pageSkillContext } = preparation;
  const language = resolveLocale(credentials.locale);
  const [sdk, builtInSkills] = await Promise.all([
    currentAppSdk(),
    appBuilderSkills(language),
  ]);
  const { skills, callbacks, pageControl, currentPage } = await prepareSystemAgentSkills(
    owner.domainId, builtInSkills, a.skills, { ...credentials, locale: language }, pageSkillContext, owner.userId,
  );
  const { businessCallbacks } = await prepareSkillCallbacks(callbacks, {
    ...preparation,
    knowledgeSpaceIds: a.knowledge_space_ids,
  });
  const dataScopeContext = turn.class_names.length
    ? `Configured data scope for this run: only these ontology classes are in scope: ${turn.class_names.join(", ")}.`
    : undefined;
  const engine = assistantAgentDefinitionSchema.shape.engine.parse(a.engine);
  return {
    language,
    input,
    definition: {
      agentId: a.id,
      ...(engine !== null ? { engine } : {}),
      ...runDefinition(
        [
          effectiveSystemPrompt({ ...a, kind: APP_BUILDER.kind, system_prompt: null }, language),
          ...(reader ? [agentVisibilityPrompt(reader)] : []),
          ...(appId ? [`Application ID: ${appId}`] : []),
          `Current SDK (browser paths):\n${JSON.stringify(sdk)}`,
          ...(dataScopeContext ? [dataScopeContext] : []),
          ...(currentPage ? [`Current panel placement for this turn (data):\n${JSON.stringify(currentPage)}`] : []),
        ].join("\n\n"),
        a.model_selection,
        skills,
        language,
        a.enabled_mcp_service_ids.map(id => ({ id })),
        pageControl,
      ),
      delegationTargets: a.delegation_targets,
    },
    businessCallbacks,
  };
}
