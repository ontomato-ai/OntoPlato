import { z } from "zod";
import { AGENT_DEFINITION } from "@ontomato/contracts/platform-object-types";
import type { RuntimeJsonValue } from "@ontomato/contracts/agent-runtime-values";
import type { PanelFormRequest } from "@ontomato/contracts/panel-projection";
import type { AssistantCredentials } from "../../platform/agent-runtime/runtime";
import { formParams, ownerReadRegistration } from "../product-panels/registered-data-read";
import { agentFormExecutionFactsSchema, prepareAgentDefinitionFormFromFacts } from "./definition-form";
import { validateAgentDefinitionId } from "./definition-target";
import { resolveAgentDefinition } from "./definitions";
import { assistantStore, type AssistantOwner } from "./store";
import { isRetrievalKind } from "./system-agent-policy";

const editFormFactsSchema = agentFormExecutionFactsSchema.extend({ editable: z.boolean() });

type FormRead = { call: { type: string; name: string; parameters: Record<string, RuntimeJsonValue> }; present(payload: unknown): unknown };

/**
 * One agent definition form for every agent (custom, preset, and system): owner facts (who may edit,
 * model choices, knowledge spaces, and for Data Retrieval its platform-owned prompt) are fetched in one batch.
 */
async function agentDefinitionFormRead(
  owner: AssistantOwner, credentials: AssistantCredentials, request: PanelFormRequest,
): Promise<FormRead> {
  const { target, ...inputs } = request;
  if (target.kind === "draft") {
    const { parameters, present } = prepareAgentDefinitionFormFromFacts(request, undefined, owner, credentials);
    return {
      call: { type: AGENT_DEFINITION, name: "createForm", parameters: parameters as Record<string, RuntimeJsonValue> },
      present: payload => present({ ...agentFormExecutionFactsSchema.parse(payload), editable: true }),
    };
  }
  const { primaryKey } = target;
  validateAgentDefinitionId(primaryKey);
  const agent = await assistantStore.agent(primaryKey, owner);
  const ownerFacts = {
    primaryKey,
    ownerId: agent.owner_id,
    ...(agent.coauthor_ids?.length ? { coauthorIds: agent.coauthor_ids } : {}),
  };
  // Java's `form` batch supplies Data Retrieval's platform-owned system prompt in the same round-trip.
  const definition = await resolveAgentDefinition(
    agent, owner, credentials, isRetrievalKind(agent.kind) ? { retrieverPrompt: "" } : {},
  );
  const { parameters, present } = prepareAgentDefinitionFormFromFacts(
    { target: { kind: "object", objectType: AGENT_DEFINITION, primaryKey: agent.id }, ...inputs },
    definition, owner, credentials, agent.kind, agent.skills,
  );
  return {
    call: { type: AGENT_DEFINITION, name: "form", parameters: { ...ownerFacts, ...parameters } as Record<string, RuntimeJsonValue> },
    present: payload => present(editFormFactsSchema.parse(payload)),
  };
}

export const agentDefinitionFormReadRegistrations = [
  ownerReadRegistration(AGENT_DEFINITION, "createForm", ({ owner, credentials, params }) =>
    agentDefinitionFormRead(owner, credentials, { target: { kind: "draft" }, ...formParams(params) })),
  ownerReadRegistration(AGENT_DEFINITION, "form", ({ owner, credentials, selection, params }) =>
    agentDefinitionFormRead(owner, credentials, {
      target: { kind: "object", objectType: AGENT_DEFINITION, primaryKey: selection.primaryKey! }, ...formParams(params),
    })),
];
