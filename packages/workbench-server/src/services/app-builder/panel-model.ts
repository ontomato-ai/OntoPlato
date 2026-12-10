import type { ModelSelection } from "@ontomato/contracts/model-settings";
import { tForLocale } from "../../i18n";
import type { AssistantCredentials } from "../../platform/agent-runtime/runtime";
import { effectiveSystemPrompt } from "../assistant/prompts";
import { loadablePlatformSkills } from "../assistant/skills";
import { assistantStore, type AssistantOwner } from "../assistant/store";
import { saveBuilderModel } from "./agents";
import { APP_BUILDER, APP_BUILDER_KIND, appBuilderSkills } from "./definition";

export function createAppBuilderDefinition(owner: AssistantOwner, viewer: AssistantCredentials) {
  const read = async () => {
    const { id, application_id, model_selection } = await assistantStore.appBuilder(owner.domainId);
    return {
      id,
      applicationId: application_id,
      name: tForLocale(viewer.locale, "panels.simplePages.defaultBuilderAgentName"),
      description: tForLocale(viewer.locale, "panels.simplePages.builderDescription"),
      modelSelection: model_selection,
    };
  };
  /** What the agent runs with, as its run is prepared: the platform defines it, so the page shows it read-only. */
  const definition = async () => {
    const agent = await assistantStore.appBuilder(owner.domainId);
    return {
      systemPrompt: effectiveSystemPrompt(agent, viewer.locale),
      skills: await loadablePlatformSkills(await appBuilderSkills(viewer.locale), viewer.locale),
      delegationTargets: agent.delegation_targets ?? [...APP_BUILDER.delegationTargets],
    };
  };
  const save = (id: string, selection: ModelSelection) => saveBuilderModel(owner, id, selection);
  const matches = async (id: string) => (await assistantStore.findAgent(id, owner.domainId))?.kind === APP_BUILDER_KIND;
  return { read, definition, save, matches };
}
