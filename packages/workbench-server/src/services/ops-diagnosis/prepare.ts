import { assistantAgentDefinitionSchema } from "@ontomato/contracts/assistant-chat";
import type { RuntimeStartRunRequest } from "@ontomato/contracts/agent-runtime";
import type { RuntimeBusinessCallbacks } from "@ontomato/contracts/agent-runtime-business-callbacks";
import { resolveLocale } from "../../i18n";
import { runDefinition } from "../../platform/agent-runtime/runtime";
import { agentVisibilityPrompt } from "../agent-host/visibility";
import { diagnosisEvidenceCallback, panelOperationsCallback } from "../assistant/execution-callback";
import { prepareSkillCallbacks, type AssistantPreparation } from "../assistant/prepare";
import { prepareAssistantSkills } from "../assistant/skills";
import { opsDiagnosisSystemPrompt } from "./definition";

/**
 * Prepares a quality diagnosis turn on the unified `assistant_sessions` host.
 * Dispatched by agent definition `kind === "ops-diagnosis"` rather than a hardcoded agent ID.
 */
export async function prepareOpsDiagnosisRun(preparation: AssistantPreparation): Promise<RuntimeStartRunRequest> {
  const { a, turn, input, owner, credentials, pageSkillContext, reader } = preparation;
  const language = resolveLocale(credentials.locale);
  const { skills, callbacks, pageControl, currentPage } = await prepareAssistantSkills(
    owner.domainId, a, { ...credentials, locale: language }, pageSkillContext, owner.userId,
    input.role === "user" ? input.referencedSkills : undefined,
  );
  const needsScope = callbacks.has("retrieval") || callbacks.has("knowledge-submit") || callbacks.has("governance")
    || Boolean(a.knowledge_space_ids?.length);
  const businessCallbacks: RuntimeBusinessCallbacks = needsScope
    ? (await prepareSkillCallbacks(callbacks, { ...preparation, knowledgeSpaceIds: a.knowledge_space_ids })).businessCallbacks
    : {
      ...(callbacks.has("diagnosis-evidence") && { diagnosisEvidence: diagnosisEvidenceCallback(turn.id, preparation.executionCredentials) }),
      ...(pageControl ? { panelOperations: panelOperationsCallback(turn.id, credentials) } : {}),
    };
  const dataScopeContext = turn.class_names.length
    ? `Configured data scope for this run: only these ontology classes are in scope: ${turn.class_names.join(", ")}.`
    : undefined;
  const instructions = [
    opsDiagnosisSystemPrompt(language),
    ...(reader ? [agentVisibilityPrompt(reader)] : []),
    ...(dataScopeContext ? [dataScopeContext] : []),
    ...(currentPage ? [`Current panel placement for this turn (data):\n${JSON.stringify(currentPage)}`] : []),
  ].join("\n\n");
  const definition = runDefinition(
    instructions,
    a.model_selection,
    skills,
    language,
    a.enabled_mcp_service_ids.map(id => ({ id })),
    pageControl,
  );
  definition.agentId = a.id;
  const engine = assistantAgentDefinitionSchema.shape.engine.parse(a.engine);
  if (engine !== null) definition.engine = engine;
  definition.delegationTargets = a.delegation_targets;

  return {
    language,
    input,
    definition,
    businessCallbacks,
  };
}
