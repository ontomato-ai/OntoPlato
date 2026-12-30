import { queryKnowledge } from "../episteme/service";
import { tForLocale as agentDefinitionOperationText } from "../../i18n";
import { z } from "zod";
import type { AgentRef } from "@ontomato/contracts/agent-channel";
import type { RuntimeEngineCatalog } from "@ontomato/contracts/agent-runtime";
import type { AssistantCredentials } from "../../platform/agent-runtime/runtime";
import { validateEngineSelection } from "../../platform/agent-runtime/engine-selection";
import { validateModelSelection } from "../../platform/agent-runtime/model-selection";
import {
  assistantAgentDefinitionSchema,
  type AssistantAgentDefinitionList,
  type AssistantAgentDefinitionPageQuery,
  type AssistantAgentInput,
  type AssistantAgentUpdateInput,
  type AssistantAgentValidation,
} from "@ontomato/contracts/assistant-chat";
import { RETRIEVAL_AGENT_ID } from "@ontomato/contracts/product-governance";
import type { ProductStorageUsedBy } from "@ontomato/contracts/java-product-storage";
import { extractAgentReferenceEdges } from "@ontomato/contracts/product-reference-edges";
import {
  deleteStoredProduct,
  parseProductStorageConflict,
  toStorageFirstPublication,
  upsertStoredProduct,
} from "../../infrastructure/product-storage-client";
import {
  agentRowFromStoredRecord,
  assistantStore,
  storedAgentDefinitionFromRow,
  type AgentRow,
  type AssistantOwner,
  type StoredAgentDefinition,
} from "./store";
import { HttpError } from "../../utils/errors";
import { agentObject, allowedAgents, requireAgent, requireAgentCreation } from "./authorization";
import { decideObjects, readObjectRanges, type ObjectDefinition } from "../product-governance/authorization";
import { resolveAssistantSkillReferences } from "./skill-references";
import { AgentDefinitionFieldError, parseAgentDefinitionUpdateForm } from "./definition-form-schema";
import type { PanelFormValues } from "@ontomato/contracts/panel-projection";
import { applySubmittedFields } from "../product-panels/submitted-form-values";
import {
  hasHiddenAssistantSkillRefs,
  readAssistantSkillView,
  validateAssistantSkills,
  visibleAssistantSkillRefs,
  type AssistantSkillView,
} from "./skills";
import type { RuntimeSkillRef, RuntimeSkillSelection } from "@ontomato/contracts/agent-runtime-skills";
import type { AgentSkillTarget } from "@ontomato/contracts/skills";
import { tForLocale } from "../../i18n";
import { isPresetAgentKind } from "./preset-definitions";
import { withDomainSkills } from "../skills/operations";
import { effectiveSystemPrompt, storedSystemPrompt } from "./prompts";
import { assistantName, assistantDescription, storedAssistantDescription, storedAssistantName } from "./labels";
import { validateExecutionSetting, prepareExecutionSetting } from "./execution-setting";
import { type DefinitionVisibilityRange } from "../product-panels/access";
import { readRetrieverSystemPrompt } from "./model-panel-form";
import {
  enforceSystemAgentUpdateLocks,
  isRetrievalKind,
  isSystemAgentKind,
  mergeSystemAgentSkills,
  systemAgentBuiltInSkills,
  systemAgentDeletionRestriction,
  systemAgentPrompt,
} from "./system-agent-policy";

export const agentDefinitionFromRow = (
  a: AgentRow,
  locale?: string,
  overrides?: { systemPrompt?: string; skills?: readonly RuntimeSkillSelection[] },
) =>
  assistantAgentDefinitionSchema.parse({
    id: a.id,
    executionUserId: a.execution_user_id,
    name: assistantName(a, locale),
    description: assistantDescription(a, locale),
    icon: a.icon ?? null,
    enabled: a.enabled,
    showInAgentPicker: a.show_in_agent_picker,
    applicationId: a.application_id,
    engine: a.engine ?? null,
    modelSelection: a.model_selection,
    skills: overrides?.skills ?? a.skills,
    classNames: a.class_names,
    knowledgeSpaceIds: a.knowledge_space_ids ?? [],
    enabledMcpServiceIds: a.enabled_mcp_service_ids,
    delegationTargets: a.delegation_targets ?? null,
    starterPrompts: a.starter_prompts ?? [],
    sortOrder: a.sort_order,
    systemPrompt: overrides?.systemPrompt ?? effectiveSystemPrompt(a, locale),
  });

/**
 * Resolves a stored agent row into its full effective definition.
 * For system agents, platform-managed prompt and built-in skills are merged dynamically so product updates
 * take effect without mutating stored rows or overwriting domain edits.
 */
export async function resolveAgentDefinition(
  agent: AgentRow,
  owner: AssistantOwner,
  credentials: AssistantCredentials,
  options: { retrieverPrompt?: string } = {},
) {
  const locale = credentials.locale;
  if (!isSystemAgentKind(agent.kind)) {
    return agentDefinitionFromRow(agent, locale);
  }
  const [builtInSkills, systemPrompt] = await Promise.all([
    systemAgentBuiltInSkills(agent.kind, locale),
    systemAgentPrompt(
      agent.kind,
      locale,
      () => options.retrieverPrompt !== undefined
        ? Promise.resolve(options.retrieverPrompt)
        : readRetrieverSystemPrompt(owner, credentials),
    ),
  ]);
  return agentDefinitionFromRow(agent, locale, {
    systemPrompt,
    skills: mergeSystemAgentSkills(builtInSkills, agent.skills),
  });
}

export async function filterReadableAgentDefinitions(
  owner: AssistantOwner, credentials: AssistantCredentials, ids: readonly string[],
): Promise<ReadonlySet<string>> {
  if (!ids.length) return new Set();
  const rows = [...(await assistantStore.findAgentsByIds(owner.domainId, ids)).values()];
  const visible = await allowedAgents(rows, "VIEW", credentials);
  return new Set(visible.map(agent => agent.id));
}

export async function readAgentDefinitionRow(id: string, owner: AssistantOwner) {
  return assistantStore.agent(id, owner);
}

/** The stored agent a skill read is for; system agents carry platform-locked built-in skills. */
export async function readSkillTargetAgent(id: string, owner: AssistantOwner) {
  const agent = await assistantStore.agent(id, owner);
  const systemAgent = isSystemAgentKind(agent.kind);
  if (!systemAgent && agent.application_id !== "agents") {
    throw new HttpError(404, "Agent not found", "NOT_FOUND");
  }
  return { agent, systemAgent };
}

export async function requireAgentSkillSelection(
  owner: AssistantOwner, credentials: AssistantCredentials, target: AgentSkillTarget,
) {
  if (target === "draft") return requireAgentCreation(credentials);
  await requireAgent(await readAgentDefinitionRow(target, owner), "EDIT", credentials);
}

export async function readStoredAgentDefinition(
  id: string,
  owner: AssistantOwner,
  credentialsOrLocale?: AssistantCredentials | string,
  options?: { retrieverPrompt?: string },
) {
  const agent = await readAgentDefinitionRow(id, owner);
  const credentials: AssistantCredentials = typeof credentialsOrLocale === "string" || credentialsOrLocale === undefined
    ? { locale: credentialsOrLocale }
    : credentialsOrLocale;
  return resolveAgentDefinition(agent, owner, credentials, options);
}

export function projectAgentDefinitionSkills(
  definition: Awaited<ReturnType<typeof readStoredAgentDefinition>>,
  skillView: AssistantSkillView,
) {
  return { ...definition, skills: visibleAssistantSkillRefs(definition.skills, skillView) };
}

export async function readAgentDefinition(id: string, owner: AssistantOwner, credentials: AssistantCredentials) {
  const row = await readAgentDefinitionRow(id, owner);
  await requireAgent(row, "VIEW", credentials);
  const definition = await resolveAgentDefinition(row, owner, credentials);
  return projectAgentDefinitionSkills(definition, await readAssistantSkillView(owner.domainId, credentials));
}
export interface AgentDefinitionSkillSelection {
  credentials: AssistantCredentials;
  view: AssistantSkillView;
}

const delegationTargetIdSchema = z.string().uuid();

/** Adding an entry to an agent's delegationTargets grants listed delegation, so the editor must hold USE on each added target. */
export async function checkedDelegationTargets(
  submittedTargets: AssistantAgentUpdateInput["delegationTargets"],
  oldTargets: readonly AgentRef[] | null,
  owner: AssistantOwner,
  credentials: AssistantCredentials,
) {
  if (submittedTargets === undefined || submittedTargets === null || submittedTargets.length === 0) return;
  const existingKeys = oldTargets === null
    ? null
    : new Set(oldTargets.map(target => `${target.providerId}\0${target.agentId}`));
  const seen = new Set<string>();
  const added: AgentRef[] = [];
  for (const target of submittedTargets) {
    const key = `${target.providerId}\0${target.agentId}`;
    if (seen.has(key)) continue;
    seen.add(key);
    if (existingKeys === null || !existingKeys.has(key)) added.push(target);
  }
  if (added.length === 0) return;

  const unavailable = () => {
    const message = tForLocale(credentials.locale, "panels.agentForm.delegationTargetUnavailable");
    return new AgentDefinitionFieldError(400, message, "INVALID_REQUEST", [
      { field: "/delegationTargets", code: "target_unavailable", message },
    ]);
  };

  const candidates: Array<{ object: ObjectDefinition; label: string; publicLabel: boolean }> = [];
  for (const target of added) {
    if (target.providerId === "workbench") {
      if (!delegationTargetIdSchema.safeParse(target.agentId).success) throw unavailable();
      const row = await assistantStore.findAgent(target.agentId, owner.domainId);
      if (!row || isRetrievalKind(row.kind)) throw unavailable();
      candidates.push({
        object: agentObject(row),
        label: assistantName(row, credentials.locale),
        publicLabel: isPresetAgentKind(row.kind) || row.owner_id === null,
      });
    } else if (target.providerId === "ontology") {
      if (target.agentId !== RETRIEVAL_AGENT_ID) throw unavailable();
      const row = await assistantStore.findAgent(RETRIEVAL_AGENT_ID, owner.domainId);
      candidates.push({
        object: agentObject(row ?? { id: RETRIEVAL_AGENT_ID, domain_id: owner.domainId, owner_id: null }),
        label: row ? assistantName(row, credentials.locale) : tForLocale(credentials.locale, "panels.agentDefinition.retrievalName"),
        publicLabel: true,
      });
    } else {
      throw unavailable();
    }
  }

  const decisions = await decideObjects(
    candidates.flatMap(({ object }) => [
      { ...object, verb: "USE" as const },
      { ...object, verb: "VIEW" as const },
    ]),
    credentials,
  );
  for (let index = 0; index < candidates.length; index++) {
    const useDecision = decisions[index * 2];
    const viewDecision = decisions[index * 2 + 1];
    if (!useDecision.allowed) {
      const candidate = candidates[index];
      const agentLabel = candidate.publicLabel || viewDecision.allowed
        ? candidate.label
        : tForLocale(credentials.locale, "panels.agentForm.delegationTargetFallbackName");
      const message = tForLocale(credentials.locale, "panels.agentForm.delegationTargetUseDenied", { agent: agentLabel });
      throw new AgentDefinitionFieldError(403, message, "DELEGATION_TARGET_FORBIDDEN", [
        { field: "/delegationTargets", code: "invalid_option", message },
      ]);
    }
  }
}

/** The operator governs execution settings; the initiator's view governs the skill selection. */
export async function checkedDefinition(
  input: AssistantAgentUpdateInput,
  owner: AssistantOwner,
  credentials: AssistantCredentials,
  oldExecutionUserId: string | null,
  oldSkills: readonly RuntimeSkillRef[],
  selection?: AgentDefinitionSkillSelection,
  oldDelegationTargets: readonly AgentRef[] | null = null,
  systemLock?: {
    kind: string;
    currentSystemPrompt: string;
    builtInSkills: readonly RuntimeSkillSelection[];
    changed?: (field: "enabled" | "systemPrompt" | "skills") => boolean;
  },
  oldEngine?: string | null,
  engineCatalog?: RuntimeEngineCatalog,
) {
  let skillsToCheck = input.skills;
  if (systemLock && isSystemAgentKind(systemLock.kind)) {
    const resolvedSubmittedSkills = input.skills === undefined
      ? undefined
      : resolveAssistantSkillReferences(input.skills, owner.domainId);
    const { extraSkills } = enforceSystemAgentUpdateLocks(systemLock.kind, {
      enabled: input.enabled,
      systemPrompt: input.systemPrompt,
      currentSystemPrompt: systemLock.currentSystemPrompt,
      skills: resolvedSubmittedSkills,
      builtInSkills: systemLock.builtInSkills,
      changed: systemLock.changed,
    }, credentials.locale);
    skillsToCheck = extraSkills;
  }
  const executionUserId = input.executionUserId === undefined ? oldExecutionUserId : input.executionUserId;
  try {
    await validateExecutionSetting(owner, oldExecutionUserId, executionUserId, credentials);
  } catch (error) {
    if (error instanceof HttpError && (error.status === 400 || error.status === 403) && executionUserId !== oldExecutionUserId) {
      throw AgentDefinitionFieldError.fromOption(error, "/executionUserId", "invalid_option");
    }
    throw error;
  }
  try {
    await validateEngineSelection(owner.domainId, input.engine, oldEngine, engineCatalog);
  } catch (error) {
    if (!(error instanceof HttpError) || error.status !== 400 || error.code !== "INVALID_REQUEST") throw error;
    throw AgentDefinitionFieldError.fromOption(error, "/engine", "target_unavailable");
  }
  try {
    await validateModelSelection(owner.domainId, input.modelSelection);
  } catch (error) {
    if (!(error instanceof HttpError) || error.status !== 400 || error.code !== "INVALID_REQUEST") throw error;
    throw AgentDefinitionFieldError.fromOption(error, "/modelSelection", "target_unavailable");
  }
  if (input.knowledgeSpaceIds?.length) {
    const visible = await queryKnowledge({ ...owner, credentials }, "space");
    if (input.knowledgeSpaceIds.some(id => !visible.some(space => space.id === id)))
      throw new AgentDefinitionFieldError(403, "Knowledge scope is unavailable", "KNOWLEDGE_SCOPE_FORBIDDEN", [{ field: "/knowledgeSpaceIds", code: "target_unavailable", message: "Knowledge scope is unavailable" }]);
  }
  await checkedDelegationTargets(input.delegationTargets, oldDelegationTargets, owner, credentials);
  return { executionUserId, ...await checkedAgentDefinitionSkills(skillsToCheck, owner, credentials, oldSkills, selection, systemLock?.kind) };
}

export async function checkedAgentDefinitionSkills(
  submittedSkills: AssistantAgentUpdateInput["skills"],
  owner: AssistantOwner,
  credentials: AssistantCredentials,
  oldSkills: readonly RuntimeSkillRef[],
  selection?: AgentDefinitionSkillSelection,
  agentKind?: string,
) {
  if (submittedSkills === undefined) return {};
  const access = selection ?? { credentials, view: await readAssistantSkillView(owner.domainId, credentials, undefined, agentKind) };
  if (hasHiddenAssistantSkillRefs(oldSkills, access.view)) {
    const message = tForLocale(access.credentials.locale, "panels.agentForm.hiddenSkillSelection");
    throw new AgentDefinitionFieldError(403, message, "SKILL_SELECTION_INCOMPLETE", [
      { field: "/skills", code: "target_unavailable", message },
    ]);
  }
  try {
    const skills = resolveAssistantSkillReferences(submittedSkills, owner.domainId);
    if (agentKind && isRetrievalKind(agentKind)) {
      await validateAssistantSkills(owner.domainId, skills, access.credentials, access.view, agentKind);
    } else {
      await validateAssistantSkills(owner.domainId, skills, access.credentials, access.view);
    }
    return { skills };
  } catch (error) {
    if (!(error instanceof HttpError) || error.status !== 400 || !["SKILL_NOT_FOUND", "INVALID_REQUEST"].includes(error.code ?? "")) throw error;
    throw AgentDefinitionFieldError.fromOption(error, "/skills", "invalid_option");
  }
}
export async function validateAgentDefinition(
  draft: AssistantAgentValidation,
  owner: AssistantOwner,
  credentials: AssistantCredentials,
) {
  const old = "id" in draft.target ? await readAgentDefinitionRow(draft.target.id, owner) : null;
  await requireAgentCreation(credentials);
  if (old) await requireAgent(old, "EDIT", credentials);
  let systemLock: Parameters<typeof checkedDefinition>[7];
  if (old && isSystemAgentKind(old.kind)) {
    const [current, builtInSkills] = await Promise.all([
      resolveAgentDefinition(old, owner, credentials),
      systemAgentBuiltInSkills(old.kind, credentials.locale),
    ]);
    systemLock = { kind: old.kind, currentSystemPrompt: current.systemPrompt, builtInSkills };
  }
  await checkedDefinition(
    draft.form, owner, credentials, old?.execution_user_id ?? null, old?.skills ?? [], undefined, old?.delegation_targets ?? null, systemLock, old ? (old.engine ?? null) : undefined,
  );
}
export async function saveAgentDefinition(
  id: string, input: AssistantAgentUpdateInput, owner: AssistantOwner, credentials: AssistantCredentials,
) {
  const { definition, skillView } = await saveAgentDefinitionSnapshot(id, input, owner, credentials);
  return projectAgentDefinitionSkills(definition, skillView);
}

type SubmittedAgentUpdate = { values: PanelFormValues; submittedFields: readonly string[] };

function matchesIdempotentCreate(
  existing: AgentRow,
  owner: AssistantOwner,
  input: AssistantAgentInput,
  executionUserId: string | null,
  skills: RuntimeSkillRef[],
) {
  if (existing.domain_id !== owner.domainId || existing.owner_id !== owner.userId || existing.application_id !== "agents") {
    return null;
  }
  const actual = agentDefinitionFromRow(existing);
  const { publicationAccess: _publicationAccess, ...definitionInput } = input;
  const expected = assistantAgentDefinitionSchema
    .omit({ id: true, applicationId: true })
    .parse({ ...definitionInput, delegationTargets: input.delegationTargets ?? null, executionUserId, skills });
  const same = (Object.keys(expected) as (keyof typeof expected)[]).every(
    (key) => JSON.stringify(actual[key]) === JSON.stringify(expected[key]),
  );
  return same ? actual : null;
}

export async function saveAgentDefinitionSnapshot(
  id: string,
  update: AssistantAgentUpdateInput | SubmittedAgentUpdate,
  owner: AssistantOwner,
  credentials: AssistantCredentials,
  selection?: AgentDefinitionSkillSelection,
) {
  const locale = credentials.locale;
  await requireAgentCreation(credentials);
  return withDomainSkills(owner.domainId, async () => {
    const agent = await readAgentDefinitionRow(id, owner);
    await requireAgent(agent, "EDIT", credentials);
    const access = selection ?? { credentials, view: await readAssistantSkillView(owner.domainId, credentials, undefined, agent.kind) };
    const systemKind = isSystemAgentKind(agent.kind) ? agent.kind : undefined;
    const isSystem = systemKind !== undefined;
    const builtInSkills = systemKind ? await systemAgentBuiltInSkills(systemKind, locale) : [];
    const current = await resolveAgentDefinition(agent, owner, credentials);
    const partial = "submittedFields" in update ? update : undefined;
    if (partial?.submittedFields.length === 0) return { definition: current, skillView: access.view };
    const changed = (field: keyof AssistantAgentUpdateInput) =>
      partial === undefined || partial.submittedFields.some(path => path === `/${field}` || path.startsWith(`/${field}/`));

    let input: AssistantAgentUpdateInput;
    if ("submittedFields" in update) {
      const { id: _id, sortOrder: _sortOrder, applicationId: _applicationId, ...stored } = current;
      const values = applySubmittedFields(stored, update.values, update.submittedFields);
      if (!changed("skills")) delete values.skills;
      input = parseAgentDefinitionUpdateForm(values, locale);
    } else {
      input = update;
    }
    const { skills, executionUserId } = await checkedDefinition(
      input,
      owner,
      credentials,
      agent.execution_user_id,
      agent.skills,
      access,
      agent.delegation_targets ?? null,
      isSystem ? { kind: agent.kind, currentSystemPrompt: current.systemPrompt, builtInSkills, changed } : undefined,
      agent.engine ?? null,
    );
    if (input.executionUserId != null && input.executionUserId !== agent.execution_user_id)
      await prepareExecutionSetting(owner, agent.execution_user_id, input.executionUserId, credentials);

    const nextDef: StoredAgentDefinition = storedAgentDefinitionFromRow(agent);
    let hasUpdates = false;
    const assign = <K extends keyof StoredAgentDefinition>(
      field: keyof AssistantAgentUpdateInput,
      key: K,
      value: StoredAgentDefinition[K] | undefined,
    ) => {
      if (changed(field) && value !== undefined) {
        nextDef[key] = value;
        hasUpdates = true;
      }
    };
    assign("name", "name", storedAssistantName(agent, input.name, locale));
    assign("description", "description", storedAssistantDescription(agent, input.description, locale));
    if (!isSystem) {
      assign("enabled", "enabled", input.enabled);
      assign("systemPrompt", "systemPrompt", storedSystemPrompt(agent.kind, input.systemPrompt, locale));
    }
    assign("engine", "engine", input.engine);
    assign("modelSelection", "modelSelection", input.modelSelection);
    assign("icon", "icon", input.icon);
    assign("showInAgentPicker", "showInAgentPicker", input.showInAgentPicker);
    assign("classNames", "classNames", input.classNames);
    assign("knowledgeSpaceIds", "knowledgeSpaceIds", input.knowledgeSpaceIds);
    assign("enabledMcpServiceIds", "enabledMcpServiceIds", input.enabledMcpServiceIds);
    assign("delegationTargets", "delegationTargets", input.delegationTargets);
    assign("starterPrompts", "starterPrompts", input.starterPrompts);
    assign("sortOrder", "sortOrder", input.sortOrder);
    assign("executionUserId", "executionUserId", executionUserId);
    assign("skills", "skills", skills);
    if (isSystem) {
      nextDef.enabled = true;
      nextDef.systemPrompt = null;
    }
    if (!hasUpdates) return { definition: current, skillView: access.view };

    try {
      const { record } = await upsertStoredProduct({
        domainId: owner.domainId,
        kind: "AGENT",
        id,
        ownerId: agent.owner_id,
        name: nextDef.name,
        status: nextDef.enabled ? "ACTIVE" : "DISABLED",
        expectedRevision: agent.revision ?? null,
        definition: nextDef as unknown as Record<string, unknown>,
        references: extractAgentReferenceEdges(nextDef),
        enforceUserAuthorization: true,
      }, credentials);
      const savedRow = agentRowFromStoredRecord(record);
      const definition = isSystem
        ? agentDefinitionFromRow(savedRow, locale, {
            systemPrompt: current.systemPrompt,
            skills: mergeSystemAgentSkills(builtInSkills, savedRow.skills),
          })
        : agentDefinitionFromRow(savedRow, locale);
      return { definition, skillView: access.view };
    } catch (error) {
      const conflict = parseProductStorageConflict(error);
      if (conflict?.kind === "OBJECT_NOT_FOUND") {
        throw new HttpError(404, "Agent definition not found", "NOT_FOUND");
      }
      if (conflict?.kind === "REVISION_CONFLICT") {
        throw new HttpError(409, "Agent definition changed; reload before editing", "PRODUCT_CONFLICT");
      }
      throw error;
    }
  });
}
export async function createAgentDefinition(
  id: string, input: AssistantAgentInput, owner: AssistantOwner, credentials: AssistantCredentials,
) {
  const { definition, skillView } = await createAgentDefinitionSnapshot(id, input, owner, credentials);
  return projectAgentDefinitionSkills(definition, skillView);
}

export async function createAgentDefinitionSnapshot(
  id: string,
  input: AssistantAgentInput,
  owner: AssistantOwner,
  credentials: AssistantCredentials,
  selection?: AgentDefinitionSkillSelection,
) {
  await requireAgentCreation(credentials);
  return withDomainSkills(owner.domainId, async () => {
    const access = selection ?? { credentials, view: await readAssistantSkillView(owner.domainId, credentials) };
    const { skills: checkedSkills, executionUserId } = await checkedDefinition(input, owner, credentials, null, [], access, null);
    const skills = checkedSkills ?? [];
    const existing = await assistantStore.findAgent(id, owner.domainId);
    if (existing) {
      const replayed = matchesIdempotentCreate(existing, owner, input, executionUserId, skills);
      if (!replayed) throw new HttpError(409, "Idempotency key reused", "IDEMPOTENCY_CONFLICT");
      return { definition: replayed, skillView: access.view };
    }
    if (input.executionUserId != null)
      await prepareExecutionSetting(owner, null, input.executionUserId, credentials);

    const nextDef: StoredAgentDefinition = {
      kind: id,
      name: input.name,
      description: input.description,
      icon: input.icon ?? null,
      enabled: input.enabled,
      showInAgentPicker: input.showInAgentPicker,
      systemPrompt: input.systemPrompt,
      engine: input.engine,
      modelSelection: input.modelSelection,
      skills,
      classNames: input.classNames,
      knowledgeSpaceIds: input.knowledgeSpaceIds ?? [],
      enabledMcpServiceIds: input.enabledMcpServiceIds,
      delegationTargets: input.delegationTargets ?? null,
      starterPrompts: input.starterPrompts ?? [],
      sortOrder: assistantAgentDefinitionSchema.shape.sortOrder.parse(input.sortOrder),
      applicationId: "agents",
      executionUserId,
    };

    try {
      const { record } = await upsertStoredProduct({
        domainId: owner.domainId,
        kind: "AGENT",
        id,
        ownerId: owner.userId,
        name: nextDef.name,
        status: nextDef.enabled ? "ACTIVE" : "DISABLED",
        expectedRevision: 0,
        definition: nextDef as unknown as Record<string, unknown>,
        references: extractAgentReferenceEdges(nextDef),
        firstPublication: toStorageFirstPublication(input.publicationAccess),
        enforceUserAuthorization: true,
      }, credentials);
      return { definition: agentDefinitionFromRow(agentRowFromStoredRecord(record)), skillView: access.view };
    } catch (error) {
      const conflict = parseProductStorageConflict(error);
      if (conflict?.kind === "REVISION_CONFLICT" || conflict?.kind === "ID_CONFLICT") {
        const concurrent = await assistantStore.findAgent(id, owner.domainId);
        const replayed = concurrent ? matchesIdempotentCreate(concurrent, owner, input, executionUserId, skills) : null;
        if (replayed) return { definition: replayed, skillView: access.view };
        throw new HttpError(409, "Idempotency key reused", "IDEMPOTENCY_CONFLICT");
      }
      throw error;
    }
  });
}

const agentDefinitionCursor = z.object({
  sortOrder: z.number().int().min(-2147483648).max(2147483647), name: z.string(), id: z.string().uuid(),
}).strict();

function decodeAgentDefinitionCursor(cursor: string) {
  try {
    return agentDefinitionCursor.parse(JSON.parse(Buffer.from(cursor, "base64url").toString("utf8")));
  } catch (error) {
    if (error instanceof SyntaxError || error instanceof z.ZodError)
      throw new HttpError(400, "Invalid agent definition cursor", "INVALID_REQUEST");
    throw error;
  }
}

export async function listAgentDefinitions(
  owner: AssistantOwner, credentials: AssistantCredentials, { limit, cursor }: AssistantAgentDefinitionPageQuery,
): Promise<AssistantAgentDefinitionList> {
  const after = cursor === undefined ? undefined : decodeAgentDefinitionCursor(cursor);
  const { VIEW } = await readObjectRanges("AGENT", ["VIEW"], credentials);
  const rows = await assistantStore.agentDefinitionSummaries(owner.domainId, VIEW, { includeSystem: true, limit: limit + 1, after });
  const last = rows[limit - 1];
  return {
    agents: rows.slice(0, limit).map(agent => ({
      id: agent.id, name: assistantName(agent, credentials.locale), description: assistantDescription(agent, credentials.locale),
      icon: agent.icon, enabled: agent.enabled, applicationId: agent.application_id,
    })),
    nextCursor: rows.length <= limit ? null : Buffer.from(JSON.stringify({
      sortOrder: last.sort_order, name: last.name, id: last.id,
    })).toString("base64url"),
  };
}

export async function countVisibleAgentDefinitions(
  owner: AssistantOwner, credentials: AssistantCredentials, range?: DefinitionVisibilityRange,
) {
  const view = range ?? (await readObjectRanges("AGENT", ["VIEW"], credentials)).VIEW;
  return assistantStore.countVisibleAgentDefinitions(owner.domainId, view, { includeSystem: true });
}

function builtInDeletionRestriction(kind: string, locale?: string) {
  const system = systemAgentDeletionRestriction(kind, locale);
  if (system) return { ...system, code: "SYSTEM_AGENT_READ_ONLY" as const };
  if (isPresetAgentKind(kind)) {
    return { reason: agentDefinitionOperationText(locale, "panels.agentDefinition.presetCannotDelete"), code: "PRESET_AGENT_READ_ONLY" as const };
  }
}

export async function agentDefinitionDeletionRestriction(id: string, owner: AssistantOwner, locale?: string) {
  const agent = await assistantStore.findAgent(id, owner.domainId);
  if (!agent) return undefined;
  return builtInDeletionRestriction(agent.kind, locale);
}

export function presentAgentInUseProjections(usedBy: ProductStorageUsedBy, locale = "en") {
  const projections = usedBy.projections.map(projection => ({
    id: projection.id,
    name: projection.name || projection.id,
  }));
  const hiddenCount = usedBy.hiddenCounts.projections;
  const labels = [
    ...projections.map(projection => projection.name),
    ...(hiddenCount > 0 ? [tForLocale(locale, "panels.productCatalog.usedBy.hidden", { count: hiddenCount })] : []),
  ];
  const message = projections.length > 0
    ? agentDefinitionOperationText(locale, "panels.agentDefinition.inUseByProjections", {
        projections: new Intl.ListFormat(locale, { type: "conjunction" }).format(labels),
      })
    : agentDefinitionOperationText(locale, "panels.agentDefinition.inUse");
  return { projections, hiddenCount, message };
}

export async function deleteAgentDefinition(id: string, owner: AssistantOwner, credentials: AssistantCredentials) {
  const agent = await readAgentDefinitionRow(id, owner);
  const restriction = builtInDeletionRestriction(agent.kind, credentials.locale);
  if (restriction) throw new HttpError(403, restriction.reason, restriction.code);
  try {
    await deleteStoredProduct({
      domainId: owner.domainId,
      kind: "AGENT",
      id,
      enforceUserAuthorization: true,
    }, credentials);
  } catch (error) {
    const conflict = parseProductStorageConflict(error);
    if (conflict?.kind === "OBJECT_NOT_FOUND") {
      throw new HttpError(404, "Agent definition not found", "NOT_FOUND");
    }
    if (conflict?.kind === "OBJECT_IN_USE") {
      const locale = credentials.locale ?? "en";
      const { projections, hiddenCount, message } = presentAgentInUseProjections(conflict.error.usedBy, locale);
      throw new HttpError(409, message, "OBJECT_IN_USE", {
        projections,
        ...(hiddenCount > 0 && { hiddenCount }),
      });
    }
    throw error;
  }
}
