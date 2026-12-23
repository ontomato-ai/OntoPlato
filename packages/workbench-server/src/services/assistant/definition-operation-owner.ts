import { workbenchManagement } from "@ontomato/contracts/workbench-management";
import { z } from "zod";
import { agentHostCreateSessionResponseSchema, agentHostCreateSessionSchema, agentHostErrorSchema } from "@ontomato/contracts/agent-host";
import { runtimeIdSchema, runtimeJsonObjectSchema } from "@ontomato/contracts/agent-runtime-values";
import { assistantAgentDefinitionSchema } from "@ontomato/contracts/assistant-chat";
import { formFieldErrorSchema } from "@ontomato/contracts/form-fields";
import { AGENT_DEFINITION, DELETE_AGENT } from "@ontomato/contracts/panel-client-requests";
import { panelFormSaveInputSchema } from "@ontomato/contracts/panel-projection";
import { AGENT_SESSION, CREATE_AGENT_SESSION, PRODUCT_PROJECTION } from "@ontomato/contracts/platform-object-identifiers";
import { readStoredProductUsedBy } from "../../infrastructure/product-storage-client";
import { tForLocale as agentDefinitionOperationText } from "../../i18n";
import { HttpError } from "../../utils/errors";
import { agentInVisibilityRange } from "./authorization";
import type { ObjectVisibilityRange } from "../product-governance/authorization";
import { assistantName } from "./labels";
import { assistantStore, type AgentRow } from "./store";
import {
  agentDefinitionDeletionRestriction, createAgentDefinitionSnapshot, presentAgentInUseProjections,
  projectAgentDefinitionSkills, saveAgentDefinitionSnapshot,
} from "./definitions";
import {
  doneMessage,
  formTargetSchema,
  httpRefusal,
  inspectImpact,
  runWithHttpRefusal,
  selectedTargetSchema,
  targetIdentity,
} from "../product-panels/local-operations";
import type {
  PanelImpactInspector, PanelOperationAvailability, PanelOperationHost, PanelOperationTarget, PanelRecordTarget, PanelWriteServerOperation,
} from "../product-panels/server-operations";
import type { PanelOwnerReceipt } from "../product-panels/owner-operation";
import { readyPayload } from "../product-panels/registered-data-read";
import { panelOperationStore } from "../product-panels/operation-store";
import { AgentDefinitionFieldError, agentDefinitionSave, parseAgentDefinitionForm, parseAgentDefinitionUpdateForm } from "./definition-form-schema";
import { isSystemAgentKind, systemAgentDeletionRestriction } from "./system-agent-policy";

const resultSchema = assistantAgentDefinitionSchema;
const inputSchema = panelFormSaveInputSchema.omit({ revision: true }).strict();
const emptyResultSchema = z.object({}).strict();

function draftInput(input: Record<string, unknown>, target: PanelOperationTarget) {
  const { values, submittedFields } = inputSchema.parse(input);
  // Leave business validation to saveDefinition so field-level errors are localized with the caller's locale.
  if (target.kind === "draft") return values;
  if (submittedFields === undefined) return values;
  if (submittedFields.some(field => field === "/skills" || field.startsWith("/skills/"))) return values;
  const { skills: _skills, ...otherValues } = values;
  return otherValues;
}

async function unsuccessfulWrite(response: Response): Promise<Exclude<PanelOwnerReceipt, { kind: "success" }>> {
  const { error, errors, details } = agentHostErrorSchema.extend({
    errors: z.array(formFieldErrorSchema).optional(),
    details: runtimeJsonObjectSchema.optional(),
  }).parse(await response.json());
  if (response.status >= 500) return { kind: "failure", ...error, ...(details && { details }) };
  return { kind: "refusal", ...error, ...(details && { details }), ...(errors && { errors }) };
}

async function definitionLabel(host: PanelOperationHost, target: PanelRecordTarget) {
  const response = await host.requestWorkbench(agentDefinitionSave(target).path, { method: "GET" });
  if (!response.ok) {
    const { error } = agentHostErrorSchema.parse(await response.json());
    throw new HttpError(response.status, error.message, error.code);
  }
  return assistantAgentDefinitionSchema.parse(await response.json()).name;
}

const inspectDelete: PanelImpactInspector["inspect"] = async (host, [call]) => {
  const target = call.target as PanelRecordTarget;
  const { objectType, primaryKey } = target;
  const label = await definitionLabel(host, target);
  const usedBy = await readStoredProductUsedBy({
    domainId: host.initiator.owner.domainId,
    targetKind: "AGENT",
    targetId: primaryKey,
    allDomains: false,
    filterByViewer: true,
  }, host.initiator.credentials);
  if (usedBy.projections.length > 0 || usedBy.hiddenCounts.projections > 0) {
    const locale = host.locale ?? host.initiator.credentials.locale ?? "en";
    const { projections, hiddenCount, message } = presentAgentInUseProjections(usedBy, locale);
    return {
      summary: message,
      objects: projections.map(projection => ({
        target: { objectType: PRODUCT_PROJECTION, primaryKey: projection.id },
        label: projection.name,
      })),
      total: projections.length + hiddenCount,
    };
  }
  return {
    summary: agentDefinitionOperationText(host.locale, "panels.confirmation.deleteAgentImpact"),
    objects: [{ target: { objectType, primaryKey }, label }],
    total: 1,
  };
};

type AgentDeletionFacts = { system: true } | { system: false; editable: boolean; restriction?: { reason: string } };

/** System and preset agents are never deleted. For other definitions the decision uses the stored owner and EDIT access. */
const deleteAvailability: PanelOperationAvailability<undefined, AgentDeletionFacts> = {
  async read(targets, { owner, locale }) {
    const agents = await Promise.all(targets.map(target => assistantStore.agent(target!.primaryKey, owner)));
    const checkable = agents.filter(agent => !isSystemAgentKind(agent.kind));
    return {
      reads: checkable.map(agent => ({
        call: {
          type: AGENT_DEFINITION,
          name: "deleteAvailability",
          parameters: {
            primaryKey: agent.id,
            ownerId: agent.owner_id,
            ...(agent.coauthor_ids?.length ? { coauthorIds: agent.coauthor_ids } : {}),
          },
        },
      })),
      facts: results => Promise.all(agents.map(async (agent): Promise<AgentDeletionFacts> => {
        if (isSystemAgentKind(agent.kind)) return { system: true };
        const editable = z.boolean().parse(readyPayload(results[checkable.indexOf(agent)]!).payload);
        return { system: false, editable, ...(editable && { restriction: await agentDefinitionDeletionRestriction(agent.id, owner, locale) }) };
      })),
    };
  },
  refuse: ({ facts, locale }) => {
    if (facts.system) return systemAgentDeletionRestriction("retrieval", locale);
    if (!facts.editable) return { reason: agentDefinitionOperationText(locale, "panels.agentForm.editReadOnly") };
    return facts.restriction ? { reason: facts.restriction.reason } : undefined;
  },
};

type AgentChatAvailabilityFacts =
  | { kind: "available" }
  | { kind: "disabled" }
  | { kind: "system-level" }
  | { kind: "forbidden" }
  | { kind: "missing" };

/** Whether the reader can start a conversation with this agent: enabled, within AGENT/USE, and application-scoped. */
const createSessionAvailability: PanelOperationAvailability<ObjectVisibilityRange, AgentChatAvailabilityFacts> = {
  shared: {
    reads: [{ visibleKinds: [{ kind: "AGENT", verbs: ["USE"] }] }],
    facts([result]) {
      const use = readyPayload(result!).visibility?.AGENT?.USE;
      if (!use) throw new HttpError(502, "Missing AGENT/USE visibility for createSession", "PANEL_READ_OWNER_RESPONSE_INVALID");
      return use;
    },
  },
  async local(targets, { owner }, useRange) {
    const ids = targets.flatMap(target => target ? [target.primaryKey] : []);
    const stored = ids.length ? await assistantStore.findAgentsByIds(owner.domainId, ids) : new Map<string, AgentRow>();
    return targets.map((target): AgentChatAvailabilityFacts => {
      if (!target) return { kind: "missing" };
      const agent = stored.get(target.primaryKey);
      if (!agent) return { kind: "missing" };
      if (agent.application_id === null) return { kind: "system-level" };
      if (!agentInVisibilityRange(agent, useRange, owner.domainId)) return { kind: "forbidden" };
      if (!agent.enabled) return { kind: "disabled" };
      return { kind: "available" };
    });
  },
  refuse: ({ facts, locale }) => {
    switch (facts.kind) {
      case "available":
        return undefined;
      case "disabled":
        return { reason: agentDefinitionOperationText(locale, "panels.agentDefinition.disabledCannotChat") };
      case "system-level":
        return { reason: agentDefinitionOperationText(locale, "panels.agentDefinition.systemLevelCannotChat") };
      case "forbidden":
        return { reason: agentDefinitionOperationText(locale, "panels.agentDefinition.useForbidden") };
      case "missing":
        return { reason: agentDefinitionOperationText(locale, "panels.agentDefinition.notFound") };
    }
  },
};

const saveId = `${AGENT_DEFINITION}.save`;

async function saveDefinition(host: PanelOperationHost, target: PanelOperationTarget, input: Record<string, unknown>,
  intentId: string): Promise<PanelOwnerReceipt> {
  const { owner, credentials } = host.executor;
  const locale = host.locale ?? credentials.locale;
  const { values, submittedFields } = input as z.infer<typeof inputSchema>;
  try {
    const selection = { credentials: host.initiator.credentials, view: host.skillView! };
    const saved = target.kind === "draft"
      ? await createAgentDefinitionSnapshot(intentId, parseAgentDefinitionForm(values, locale), owner, credentials, selection)
      : await saveAgentDefinitionSnapshot(target.primaryKey,
        submittedFields === undefined ? parseAgentDefinitionUpdateForm(values, locale) : { values, submittedFields },
        owner, credentials, selection);
    return { kind: "success", data: { value: saved.definition, savedId: saved.definition.id } };
  } catch (error) {
    if (!(error instanceof HttpError) || error.status >= 500) throw error;
    const code = error.code ?? "INVALID_REQUEST";
    const refusal = error.status === 403 ? httpRefusal(error, code) : { kind: "refusal" as const, code, message: error.message };
    return { ...refusal, ...(error instanceof AgentDefinitionFieldError && { errors: error.errors }) };
  }
}

const createSessionInput = agentHostCreateSessionSchema.omit({ agentId: true });
const createSessionResult = z.object({ sessionId: agentHostCreateSessionResponseSchema.shape.session.shape.id }).strict();
const agentTargetSchema = selectedTargetSchema(AGENT_DEFINITION, runtimeIdSchema);

async function deleteDefinition(host: PanelOperationHost, target: PanelRecordTarget): Promise<PanelOwnerReceipt> {
  const restriction = await agentDefinitionDeletionRestriction(
    target.primaryKey,
    host.initiator.owner,
    host.locale ?? host.initiator.credentials.locale,
  );
  if (restriction) {
    return { kind: "refusal", code: restriction.code, message: restriction.reason };
  }
  const response = await host.requestWorkbench(agentDefinitionSave(target).path, { method: "DELETE" });
  return response.ok ? { kind: "success", data: {} } : unsuccessfulWrite(response);
}

async function admittedAgentLabel({ initiator }: PanelOperationHost, { primaryKey }: PanelRecordTarget) {
  const { assistantService } = await import("./service");
  const { agent } = await assistantService.admitAgent(primaryKey, initiator.owner, initiator.credentials);
  return assistantName(agent, initiator.credentials.locale);
}

export const agentDefinitionOperations: readonly PanelWriteServerOperation[] = [
  {
    handlerRef: saveId,
    binding: { kind: "PlatformObjectType", id: AGENT_DEFINITION },
    labelKey: "panels.agentDefinition.save",
    kind: "form.save",
    effect: "write",
    managementPermissions: [workbenchManagement.agentSave.id],
    batch: false,
    create: true,
    targetType: AGENT_DEFINITION,
    targetSchema: formTargetSchema(AGENT_DEFINITION, runtimeIdSchema),
    inputSchema,
    resultSchema,
    draftInput,
    projectResult(data, view) {
      return projectAgentDefinitionSkills(resultSchema.parse(data), view);
    },
    execute(host, target, input, intentId) {
      return runWithHttpRefusal(async () => {
        const receipt = await saveDefinition(host, target, inputSchema.parse(input), intentId);
        if (receipt.kind !== "success") return receipt;
        const savedId = runtimeIdSchema.parse(receipt.data.savedId);
        const data = resultSchema.parse(receipt.data.value);
        const saved = { objectType: AGENT_DEFINITION, primaryKey: savedId };
        return {
          kind: "success",
          data,
          ...(target.kind === "draft" && { created: saved }),
          ...(receipt.message !== undefined && { message: receipt.message }),
          affected: { objects: [saved], objectTypes: [AGENT_DEFINITION] },
        };
      });
    },
  },
  {
    handlerRef: DELETE_AGENT,
    binding: { kind: "PlatformOperation", id: DELETE_AGENT },
    labelKey: "panels.agentDefinition.delete",
    kind: "action",
    effect: "write",
    batch: false,
    targetType: AGENT_DEFINITION,
    targetInput: "agent",
    targetSchema: agentTargetSchema,
    targetLabel: definitionLabel,
    done: doneMessage("panels.agentDefinition.deleted"),
    availability: deleteAvailability,
    inspectImpact: inspectImpact(DELETE_AGENT, inspectDelete),
    inputSchema: emptyResultSchema,
    resultSchema: emptyResultSchema,
    execute(host, target) {
      return runWithHttpRefusal(async () => {
        const recordTarget = target as PanelRecordTarget;
        const receipt = await deleteDefinition(host, recordTarget);
        if (receipt.kind !== "success") return receipt;
        const removed = targetIdentity(recordTarget);
        return {
          kind: "success",
          data: {},
          ...(receipt.message !== undefined && { message: receipt.message }),
          affected: { objects: [removed], removed: [removed], objectTypes: [AGENT_DEFINITION] },
        };
      });
    },
  },
  {
    handlerRef: CREATE_AGENT_SESSION,
    binding: { kind: "PlatformOperation", id: CREATE_AGENT_SESSION },
    labelKey: "panels.agentDefinition.createSession",
    kind: "action",
    effect: "write",
    batch: false,
    candidatePreview: true,
    targetType: AGENT_DEFINITION,
    targetInput: "agent",
    targetSchema: agentTargetSchema,
    targetLabel: admittedAgentLabel,
    availability: createSessionAvailability,
    inputSchema: createSessionInput,
    resultSchema: createSessionResult,
    execute(host, target, input, intentId) {
      return runWithHttpRefusal(async () => {
        const receipt = await createPanelAgentSession(host, target as PanelRecordTarget, createSessionInput.parse(input), intentId, intentId);
        if (receipt.kind !== "success") return receipt;
        const data = createSessionResult.parse(receipt.data);
        return {
          kind: "success",
          data,
          created: { objectType: AGENT_SESSION, primaryKey: data.sessionId },
        };
      });
    },
  },
];

/** The intent determines who can start the session. The session ID is the owner write's idempotency key. */
export async function createPanelAgentSession(host: PanelOperationHost, { primaryKey: agentId }: PanelRecordTarget,
  input: Record<string, unknown>, intentId: string, sessionId: string) {
  const record = await panelOperationStore.get(host.initiator.owner, intentId);
  if (record.kind === "current" && record.intent.source.kind === "agent-page" && record.intent.source.autoMode) {
    return { kind: "refusal" as const, code: "FORBIDDEN", message: agentDefinitionOperationText(host.locale, "panels.agentDefinition.humanCreateSessionRequired") };
  }
  const response = await host.requestWorkbench("/assistant/sessions", {
    method: "POST", headers: { "Idempotency-Key": sessionId }, body: JSON.stringify({ ...input, agentId }),
  });
  if (!response.ok) return unsuccessfulWrite(response);
  const { session } = agentHostCreateSessionResponseSchema.parse(await response.json());
  return {
    kind: "success" as const,
    data: { sessionId: session.id },
  };
}
