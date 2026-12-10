import { z } from "zod";
import { agentHostCreateSessionResponseSchema, agentHostCreateSessionSchema, agentHostErrorSchema } from "@ontomato/contracts/agent-host";
import { assistantAgentDefinitionSchema } from "@ontomato/contracts/assistant-chat";
import { formFieldErrorSchema } from "@ontomato/contracts/form-fields";
import { AGENT_DEFINITION, DELETE_AGENT } from "@ontomato/contracts/panel-client-requests";
import { panelFormSaveInputSchema } from "@ontomato/contracts/panel-projection";
import { AGENT_SESSION, CREATE_AGENT_SESSION } from "@ontomato/contracts/platform-object-identifiers";
import { RETRIEVAL_AGENT_ID } from "@ontomato/contracts/product-governance";
import { cachedZodToRuntimeJsonSchema } from "../../utils/zod-json-schema";
import { agentDefinitionOperationText } from "./definition-operation-locales";
import { HttpError } from "../../utils/errors";
import { replaceAgentLevel, setAgentDomainUse } from "../product-governance/authorization";
import { requireAgent } from "./authorization";
import { assistantName } from "./labels";
import { assistantStore, type AgentRow } from "./store";
import {
  agentDefinitionDeletionRestriction, createAgentDefinitionSnapshot, projectAgentDefinitionSkills, saveAgentDefinitionSnapshot,
} from "./definitions";
import type {
  PanelImpactInspector, PanelOperationAvailability, PanelOperationHost, PanelOperationTarget, PanelRecordTarget,
} from "../product-panels/server-operations";
import type { DeclaredOperation, OperationOwner, PanelOwnerReceipt } from "../product-panels/owner-operation";
import { readyPayload } from "../product-panels/registered-data-read";
import { panelOperationStore } from "../product-panels/operation-store";
import { AgentDefinitionFieldError, agentDefinitionSave, parseAgentDefinitionForm, parseAgentDefinitionUpdateForm } from "./definition-form-schema";
import { modelSelectionWrite, systemFormValues } from "./model-panel-form";
import { agentPolicyDefinition, createSystemAgentOwners } from "../product-panels/agent-definition-directory";

const resultSchema = z.union([assistantAgentDefinitionSchema, modelSelectionWrite]);
const inputSchema = panelFormSaveInputSchema.omit({ revision: true }).strict();
const emptyResultSchema = z.object({}).strict();
function draftInput(input: Record<string, unknown>, target: PanelOperationTarget) {
  const { values, submittedFields } = inputSchema.parse(input);
  if (target.kind === "draft") return parseAgentDefinitionForm(values);
  const system = systemFormValues.safeParse(values);
  if (system.success) return { modelSelection: system.data.modelSelection };
  if (submittedFields === undefined) return parseAgentDefinitionUpdateForm(values);
  if (submittedFields.some(field => field === "/skills" || field.startsWith("/skills/"))) return values;
  const { skills: _skills, ...otherValues } = values;
  return otherValues;
}

function parseSystemModelSelection(values: unknown, locale: string | undefined) {
  const parsed = systemFormValues.safeParse(values);
  if (!parsed.success)
    throw new HttpError(400, agentDefinitionOperationText(locale, "panels.agentDefinition.invalidSystemModelSelection"), "INVALID_REQUEST");
  return parsed.data.modelSelection;
}

async function unsuccessfulWrite(response: Response): Promise<Exclude<PanelOwnerReceipt, { kind: "success" }>> {
  const { error, errors } = agentHostErrorSchema.extend({
    errors: z.array(formFieldErrorSchema).optional(),
  }).parse(await response.json());
  if (response.status >= 500) return { kind: "failure", ...error };
  return { kind: "refusal", ...error, ...(errors && { errors }) };
}

async function definitionLabel(host: PanelOperationHost, target: PanelRecordTarget) {
  const { owner, credentials } = host.initiator;
  const source = await createSystemAgentOwners(owner, credentials).forTarget(target.primaryKey);
  if (source) {
    if (target.primaryKey !== RETRIEVAL_AGENT_ID)
      await requireAgent(await assistantStore.agent(target.primaryKey, owner), "VIEW", credentials);
    return (await source.read()).name;
  }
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
  return {
    summary: agentDefinitionOperationText(host.locale, "panels.confirmation.deleteAgentImpact"),
    objects: [{ target: { objectType, primaryKey }, label: await definitionLabel(host, target) }],
    total: 1,
  };
};

type AgentDeletionActor = Pick<PanelOperationHost, "initiator" | "locale">;

async function systemDeletionRestriction(host: AgentDeletionActor, target: PanelRecordTarget) {
  const { owner, credentials } = host.initiator;
  if (await createSystemAgentOwners(owner, credentials).forTarget(target.primaryKey))
    return { reason: agentDefinitionOperationText(host.locale, "panels.agentDefinition.systemCannotDelete") };
}

type AgentDeletionFacts = { system: true } | { system: false; editable: boolean; restriction?: { reason: string } };

/** A system agent is never deleted. For other definitions the decision uses the stored owner and preset status. */
const deleteAvailability: PanelOperationAvailability<undefined, AgentDeletionFacts> = {
  async read(targets, { owner, credentials, locale }) {
    const systems = createSystemAgentOwners(owner, credentials);
    const agents = await Promise.all(targets.map(async target =>
      await systems.forTarget(target!.primaryKey) ? undefined : assistantStore.agent(target!.primaryKey, owner)));
    const stored = agents.filter((agent): agent is AgentRow => agent !== undefined);
    return {
      reads: stored.map(agent => ({
        call: { type: AGENT_DEFINITION, name: "deleteAvailability", parameters: { primaryKey: agent.id, ownerId: agent.owner_id } },
      })),
      facts: results => Promise.all(agents.map(async (agent): Promise<AgentDeletionFacts> => {
        if (!agent) return { system: true };
        const editable = z.boolean().parse(readyPayload(results[stored.indexOf(agent)]!).payload);
        return { system: false, editable, ...(editable && { restriction: await agentDefinitionDeletionRestriction(agent.id, owner, locale) }) };
      })),
    };
  },
  refuse: ({ facts, locale }) => {
    if (facts.system) return { reason: agentDefinitionOperationText(locale, "panels.agentDefinition.systemCannotDelete") };
    if (!facts.editable) return { reason: agentDefinitionOperationText(locale, "panels.agentForm.editReadOnly") };
    return facts.restriction;
  },
};

const policyInput = z.object({ policyId: z.string().trim().min(1) }).strict();
const grantInput = policyInput.extend({ verb: z.enum(["use", "view", "edit"]) });
const verbs = { use: "USE", view: "VIEW", edit: "EDIT" } as const;

const shareInput = z.object({ shared: z.boolean() }).strict();
const saveId = `${AGENT_DEFINITION}.save`;

async function saveDefinition(host: PanelOperationHost, target: PanelOperationTarget, input: Record<string, unknown>,
  intentId: string): Promise<PanelOwnerReceipt> {
  const { owner, credentials } = host.executor;
  const locale = host.locale ?? credentials.locale;
  const { values, submittedFields } = input as z.infer<typeof inputSchema>;
  try {
    if (target.kind === "object") {
      const caller = host.initiator;
      const source = await createSystemAgentOwners(caller.owner, caller.credentials).forTarget(target.primaryKey);
      if (source) {
        if (target.primaryKey !== RETRIEVAL_AGENT_ID)
          await requireAgent(await assistantStore.agent(target.primaryKey, caller.owner), "EDIT", caller.credentials);
        if (submittedFields?.some(path => path !== "/modelSelection"))
          throw new HttpError(400, agentDefinitionOperationText(locale, "panels.agentDefinition.systemModelSelectionOnly"), "INVALID_REQUEST");
        const data = submittedFields?.length === 0
          ? { modelSelection: (await source.read()).modelSelection }
          : await source.save(target.primaryKey, parseSystemModelSelection(values, locale));
        return { kind: "success", data: { value: data, savedId: target.primaryKey } };
      }
    }
    const selection = { credentials: host.initiator.credentials, view: host.skillView! };
    const saved = target.kind === "draft"
      ? await createAgentDefinitionSnapshot(intentId, parseAgentDefinitionForm(values, locale), owner, credentials, selection)
      : await saveAgentDefinitionSnapshot(target.primaryKey,
        submittedFields === undefined ? parseAgentDefinitionUpdateForm(values, locale) : { values, submittedFields },
        owner, credentials, selection);
    return { kind: "success", data: { value: saved.definition, savedId: saved.definition.id } };
  } catch (error) {
    if (!(error instanceof HttpError) || error.status >= 500) throw error;
    return { kind: "refusal", code: error.code ?? "INVALID_REQUEST", message: error.message,
      ...(error instanceof AgentDefinitionFieldError && { errors: error.errors }) };
  }
}

function changeAgentAccess<Input>(
  mutate: (definition: Awaited<ReturnType<typeof agentPolicyDefinition>>, credentials: PanelOperationHost["executor"]["credentials"], input: Input) => Promise<void>,
) {
  return async ({ executor: { owner, credentials } }: PanelOperationHost, { primaryKey }: PanelRecordTarget, input: Record<string, unknown>) => {
    await mutate(await agentPolicyDefinition(owner, credentials, primaryKey), credentials, input as Input);
    return {};
  };
}

const createSessionInput = agentHostCreateSessionSchema.omit({ agentId: true });
const createSessionResult = z.object({ sessionId: agentHostCreateSessionResponseSchema.shape.session.shape.id }).strict();
const schema = (value: z.ZodTypeAny) => cachedZodToRuntimeJsonSchema(value, { effectStrategy: "input" });
const targetIdentity = { from: "target" };
const definitionRefresh = { objects: [targetIdentity], objectTypes: [AGENT_DEFINITION] };

function definitionAction(id: string, label: string, input: z.ZodTypeAny, output: z.ZodTypeAny,
  extra: Pick<DeclaredOperation, "call" | "targetLabelCall" | "result" | "candidatePreview" | "doneKey" | "impact" | "availability">): DeclaredOperation {
  return {
    id, kind: "action", effect: "write", batch: false, objectType: AGENT_DEFINITION,
    target: { source: "input", input: "agent" }, targetKey: { format: "uuid" }, permission: [],
    labelKey: `panels.agentDefinition.${label}`,
    inputSchema: schema(input), resultSchema: schema(output), ...extra,
  };
}

async function deleteDefinition(host: PanelOperationHost, target: PanelRecordTarget): Promise<PanelOwnerReceipt> {
  const restriction = await systemDeletionRestriction(host, target);
  if (restriction) return { kind: "refusal", code: "SYSTEM_AGENT_READ_ONLY", message: restriction.reason };
  const response = await host.requestWorkbench(agentDefinitionSave(target).path, { method: "DELETE" });
  return response.ok ? { kind: "success", data: {} } : unsuccessfulWrite(response);
}

async function admittedAgentLabel({ initiator }: PanelOperationHost, { primaryKey }: PanelRecordTarget) {
  const { assistantService } = await import("./service");
  const { agent } = await assistantService.admitAgent(primaryKey, initiator.owner, initiator.credentials);
  return assistantName(agent, initiator.credentials.locale);
}

const accessAction = (id: "grant" | "revoke" | "share", input: z.ZodTypeAny) =>
  definitionAction(`agents.${id}`, id, input, emptyResultSchema, {
    call: { name: id, refusalCode: "PRODUCT_WRITE_REFUSED" }, targetLabelCall: "definition", result: definitionRefresh,
  });

export const agentDefinitionOperationOwner: OperationOwner = {
  operations: [
    {
      id: saveId, kind: "form.save", effect: "write", batch: false, objectType: AGENT_DEFINITION,
      target: { source: "draft" }, targetKey: { format: "uuid" }, permission: [], create: true,
      labelKey: "panels.agentDefinition.save", inputSchema: schema(inputSchema), resultSchema: schema(resultSchema),
      call: { name: "saveDefinition", response: "ownerReceipt" },
      result: {
        valueField: "value", objects: [{ objectType: AGENT_DEFINITION, from: "data.savedId" }], objectTypes: [AGENT_DEFINITION],
      },
    },
    definitionAction(DELETE_AGENT, "delete", emptyResultSchema, emptyResultSchema, {
      call: { name: "deleteDefinition", response: "ownerReceipt" }, targetLabelCall: "definition",
      doneKey: "panels.agentDefinition.deleted", impact: { call: "deleteDefinition" },
      availability: { kind: "owner", plan: "deleteDefinition" },
      result: { ...definitionRefresh, removed: [targetIdentity] },
    }),
    accessAction("grant", grantInput),
    accessAction("revoke", policyInput),
    accessAction("share", shareInput),
    definitionAction(CREATE_AGENT_SESSION, "createSession", createSessionInput, createSessionResult, {
      call: { name: "createPanelAgentSession", response: "ownerReceipt" }, targetLabelCall: "admittedAgent", candidatePreview: true,
      result: { created: { objectType: AGENT_SESSION, from: "data.sessionId" } },
    }),
  ],
  text: agentDefinitionOperationText,
  inputSchemas: {
    [saveId]: inputSchema, "agents.grant": grantInput, "agents.revoke": policyInput, "agents.share": shareInput,
    [CREATE_AGENT_SESSION]: createSessionInput,
  },
  resultSchemas: { [saveId]: resultSchema, [CREATE_AGENT_SESSION]: createSessionResult },
  formHooks: {
    [saveId]: {
      draftInput,
      projectResult(data, view) {
        const saved = resultSchema.parse(data);
        return "id" in saved ? projectAgentDefinitionSkills(saved, view) : saved;
      },
    },
  },
  calls: {
    impacts: { deleteDefinition: inspectDelete },
    availability: { deleteDefinition: deleteAvailability },
    labels: { definition: definitionLabel, admittedAgent: admittedAgentLabel },
    writes: {
      saveDefinition: (host, target, input, intentId) => saveDefinition(host, target!, input, intentId),
      deleteDefinition,
      createPanelAgentSession: (host, target, input, intentId) => createPanelAgentSession(host, target!, input, intentId, intentId),
      grant: changeAgentAccess<z.infer<typeof grantInput>>((definition, credentials, { policyId, verb }) =>
        replaceAgentLevel(definition, policyId, verbs[verb], credentials)),
      revoke: changeAgentAccess<z.infer<typeof policyInput>>((definition, credentials, { policyId }) =>
        replaceAgentLevel(definition, policyId, null, credentials)),
      share: changeAgentAccess<z.infer<typeof shareInput>>((definition, credentials, { shared }) =>
        setAgentDomainUse(definition, shared, credentials)),
    },
  },
};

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
