import type { ModelSelection } from "@ontomato/contracts/model-settings";
import { tForLocale } from "../../i18n";
import type { AssistantCredentials } from "../../platform/agent-runtime/runtime";
import { HttpError } from "../../utils/errors";
import { loadablePlatformSkills } from "../assistant/skills";
import { assistantStore, type AssistantOwner } from "../assistant/store";
import { OPS_DIAGNOSIS, OPS_DIAGNOSIS_KIND, opsDiagnosisSystemPrompt } from "./definition";
import { saveOpsDiagnosisModel } from "./model-settings";

export function createOpsDiagnosisDefinition(owner: AssistantOwner, viewer: AssistantCredentials) {
  const stored = async () => {
    const agent = await assistantStore.opsDiagnosis(owner.domainId);
    if (!agent) throw new HttpError(404, "Operations diagnosis unavailable", "NOT_FOUND");
    return agent;
  };
  const read = async () => {
    const agent = await stored();
    return {
      id: agent.id,
      applicationId: agent.application_id,
      name: tForLocale(viewer.locale, "panels.simplePages.diagnosisAgent"),
      description: tForLocale(viewer.locale, "panels.simplePages.diagnosisDescription"),
      modelSelection: agent.model_selection,
    };
  };
  /** What the agent runs with, as its run is prepared: the platform defines it, so the page shows it read-only. */
  const definition = async () => ({
    systemPrompt: opsDiagnosisSystemPrompt(viewer.locale),
    skills: await loadablePlatformSkills(OPS_DIAGNOSIS.skills, viewer.locale),
    delegationTargets: (await stored()).delegation_targets ?? [...OPS_DIAGNOSIS.delegationTargets],
  });
  const save = (id: string, selection: ModelSelection) => saveOpsDiagnosisModel(owner, id, selection);
  const matches = async (id: string) => (await assistantStore.findAgent(id, owner.domainId))?.kind === OPS_DIAGNOSIS_KIND;
  return { read, definition, save, matches };
}
