import { z } from "zod";
import { agentRefSchema } from "@ontomato/contracts/agent-channel";
import { runtimeSkillSelectionSchema } from "@ontomato/contracts/agent-runtime-skills";
import { RETRIEVAL_AGENT_ID } from "@ontomato/contracts/product-governance";
import { AGENT_DEFINITION } from "@ontomato/contracts/platform-object-types";
import type { RuntimeJsonValue } from "@ontomato/contracts/agent-runtime-values";
import type { PanelFormDescription, PanelFormRequest } from "@ontomato/contracts/panel-projection";
import { tForLocale } from "../../i18n";
import { agentDefinitionOperationText } from "./definition-operation-locales";
import type { AssistantCredentials } from "../../platform/agent-runtime/runtime";
import { isAppBuilderKind } from "../app-builder/definition";
import { isOpsDiagnosisKind } from "../ops-diagnosis/definition";
import {
  createSystemAgentOwners, retrievalDefinition, retrieverFactsSchema, type SystemAgent,
} from "../product-panels/agent-definition-directory";
import { formParams, ownerReadRegistration } from "../product-panels/registered-data-read";
import { agentFormExecutionFactsSchema, prepareAgentDefinitionFormFromFacts, systemAgentDefinitionFields } from "./definition-form";
import { validateAgentDefinitionId } from "./definition-target";
import { agentDefinitionFromRow } from "./definitions";
import { formJsonSchema, modelChoicesSchema, modelSelectionField, systemFormValues, type ModelChoices } from "./model-panel-form";
import { assistantStore, type AssistantOwner } from "./store";

const localEditFormFactsSchema = agentFormExecutionFactsSchema.extend({ editable: z.boolean() });
const systemEditFormFactsSchema = z.object({ editable: z.boolean(), modelChoices: modelChoicesSchema });
/** What a system agent runs with, as its owner defines it; the page shows it but nobody can change it. */
const systemAgentDefinitionSchema = z.object({
  systemPrompt: z.string(), skills: z.array(runtimeSkillSelectionSchema), delegationTargets: z.array(agentRefSchema),
}).strict();
type SystemAgentDefinition = z.infer<typeof systemAgentDefinitionSchema>;
const retrievalFormFactsSchema = z.object({
  retriever: retrieverFactsSchema, modelChoices: modelChoicesSchema, definition: systemAgentDefinitionSchema,
});

function systemAgentForm(
  agent: SystemAgent, definition: SystemAgentDefinition, inputs: Pick<PanelFormRequest, "values">, canEdit: boolean,
  modelChoices: ModelChoices, locale?: string,
): PanelFormDescription {
  const { name, description, modelSelection } = agent;
  const text = (key: string) => tForLocale(locale, `panels.agentForm.${key}`);
  const readOnlyField = (key: "name" | "description") => ({
    path: `/${key}`, label: text(key), section: "basics",
    valueSchema: formJsonSchema(z.string()), readOnly: true, required: false,
    control: { kind: "text" as const, ...(key === "description" ? { multiline: true } : {}) },
  });
  return {
    sections: [
      { key: "basics", title: text("sections.basics") },
      { key: "model", title: text("sections.model"), hint: text("sections.modelHint") },
      { key: "prompt", title: text("sections.prompt"), hint: text("sections.promptHint") },
      { key: "capabilities", title: text("sections.capabilities"), hint: text("sections.capabilitiesHint") },
    ],
    fields: [
      readOnlyField("name"),
      readOnlyField("description"),
      {
        ...modelSelectionField(modelChoices, locale), section: "model",
        ...(!canEdit && { readOnly: true, readOnlyReason: agentDefinitionOperationText(locale, "panels.agentForm.editReadOnly") }),
      },
      ...systemAgentDefinitionFields(locale),
    ],
    values: { name, description, modelSelection: inputs.values?.modelSelection ?? modelSelection, ...definition },
    errors: [],
    save: {
      method: "PUT",
      path: `/assistant/agent-definitions/${agent.id}`,
      bodySchema: formJsonSchema(systemFormValues),
    },
  };
}

type FormRead = { call: { type: string; name: string; parameters: Record<string, RuntimeJsonValue> }; present(payload: unknown): unknown };

/**
 * One agent definition form: the owner facts it needs (who may edit, the model choices for the selection it shows, a
 * draft's checks) and how it is presented from them.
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
  const shown = inputs.values?.modelSelection === undefined ? {} : { modelSelection: inputs.values.modelSelection };
  if (primaryKey === RETRIEVAL_AGENT_ID) return {
    call: { type: AGENT_DEFINITION, name: "form", parameters: { primaryKey, ...shown } as Record<string, RuntimeJsonValue> },
    present(payload) {
      const { retriever, modelChoices, definition } = retrievalFormFactsSchema.parse(payload);
      return systemAgentForm(retrievalDefinition(retriever, credentials.locale), definition, inputs, retriever.editable, modelChoices,
        credentials.locale);
    },
  };

  const agent = await assistantStore.agent(primaryKey, owner);
  const ownerFacts = { primaryKey, ownerId: agent.owner_id };
  const systems = createSystemAgentOwners(owner, credentials);
  const system = isAppBuilderKind(agent.kind) ? systems.builder : isOpsDiagnosisKind(agent.kind) ? systems.diagnosis : undefined;
  if (system) {
    const [systemAgent, definition] = await Promise.all([system.read(), system.definition()]);
    return {
      call: {
        type: AGENT_DEFINITION, name: "form",
        parameters: { ...ownerFacts, modelSelection: systemAgent.modelSelection, ...shown } as Record<string, RuntimeJsonValue>,
      },
      present(payload) {
        const { editable, modelChoices } = systemEditFormFactsSchema.parse(payload);
        return systemAgentForm(systemAgent, definition, inputs, editable, modelChoices, credentials.locale);
      },
    };
  }

  const { parameters, present } = prepareAgentDefinitionFormFromFacts(
    { target: { kind: "object", objectType: AGENT_DEFINITION, primaryKey: agent.id }, ...inputs },
    agentDefinitionFromRow(agent, credentials.locale), owner, credentials, agent.kind,
  );
  return {
    call: { type: AGENT_DEFINITION, name: "form", parameters: { ...ownerFacts, ...parameters } as Record<string, RuntimeJsonValue> },
    present: payload => present(localEditFormFactsSchema.parse(payload)),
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
