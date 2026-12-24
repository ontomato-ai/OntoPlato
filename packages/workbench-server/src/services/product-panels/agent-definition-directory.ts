import { z } from "zod";
import { AGENT_DEFINITION } from "@ontomato/contracts/platform-object-types";
import { tForLocale } from "../../i18n";
import type { AssistantCredentials } from "../../platform/agent-runtime/runtime";
import { HttpError } from "../../utils/errors";
import { conversationAgentRow } from "../assistant/definition-directory-reads";
import { validateAgentDefinitionId } from "../assistant/definition-target";
import { agentDefinitionRecord } from "../assistant/definition-record";
import { assistantDescription, assistantName } from "../assistant/labels";
import { assistantStore, type AssistantOwner, type AgentRow } from "../assistant/store";
import { agentDefinitionCategory, agentDelegationProviderId } from "../assistant/system-agent-policy";
import type { ObjectVisibilityRange } from "../product-governance/authorization";
import { allowedAgents } from "../assistant/authorization";
import { localReadRegistration, ownerReadRegistration, type RegisteredDataReadRegistration } from "./registered-data-read";
import { stableJson, type PanelReadVisibility } from "./java-panel-reads";

const agentUseVisibility = [{ kind: "AGENT", verbs: ["USE"] }] satisfies PanelReadVisibility[];

const agentListFactsSchema = z.object({
  applicationNames: z.record(z.string(), z.string()),
});
const recordApplicationNameSchema = z.object({ applicationName: z.string().min(1) });
const localRecordFactsSchema = z.object({ editable: z.boolean(), canViewPermissions: z.boolean().optional(), shared: z.boolean().optional() });

export interface VisibleAgentMcpUsage {
  /** Whether the caller can view at least one MCP-capable agent definition in this domain. */
  readonly hasVisibleAgents: boolean;
  /** Caller-visible agent display names grouped by enabled external MCP service ID. */
  readonly byServiceId: ReadonlyMap<string, readonly string[]>;
}

/**
 * Returns caller-visible agents' external MCP service references using the agent owner's own
 * definition authorization.
 */
export async function readVisibleAgentMcpUsages(
  owner: AssistantOwner,
  viewer: AssistantCredentials,
): Promise<VisibleAgentMcpUsage> {
  const agents = await assistantStore.channelAgents(owner.domainId);
  return visibleAgentMcpUsage(await allowedAgents(agents, "VIEW", viewer), viewer.locale);
}

export async function readVisibleAgentMcpUsagesInRange(domainId: string, locale: string | undefined, view: ObjectVisibilityRange) {
  const agents = await assistantStore.agentDefinitionRelationRows(domainId, view, "enabled_mcp_service_ids");
  return visibleAgentMcpUsage(agents, locale);
}

function visibleAgentMcpUsage(
  visible: readonly Pick<AgentRow, "kind" | "name" | "enabled_mcp_service_ids">[], locale: string | undefined,
): VisibleAgentMcpUsage {
  const byServiceId = new Map<string, string[]>();
  for (const agent of visible) {
    const label = assistantName(agent, locale);
    for (const serviceId of agent.enabled_mcp_service_ids ?? []) {
      const list = byServiceId.get(serviceId);
      if (list) list.push(label);
      else byServiceId.set(serviceId, [label]);
    }
  }
  return { hasVisibleAgents: visible.length > 0, byServiceId };
}

export function createAgentDefinitionDirectory(owner: AssistantOwner, viewer: AssistantCredentials) {
  const systemLevel = () => tForLocale(viewer.locale, "panels.agentDefinition.systemLevel");
  const recordApplicationName = (applicationId: string | null, payload: unknown) =>
    applicationId === null ? systemLevel() : recordApplicationNameSchema.parse(payload).applicationName;

  const storedRecord = (
    agent: Pick<AgentRow, "id" | "kind" | "name" | "description" | "enabled" | "icon" | "application_id">,
    canEdit: boolean,
    applicationName: string,
    domainShared?: boolean,
    canViewPermissions?: boolean,
  ) => agentDefinitionRecord(
    {
      id: agent.id,
      name: assistantName(agent, viewer.locale),
      description: assistantDescription(agent, viewer.locale),
      enabled: agent.enabled,
      icon: agent.icon,
      applicationId: agent.application_id,
    },
    agentDefinitionCategory(agent.kind),
    viewer.locale,
    canEdit,
    domainShared,
    applicationName,
    agentDelegationProviderId(agent.kind),
    canViewPermissions,
  );

  return {
    async listFromBatch({ VIEW, EDIT }: Record<"VIEW" | "EDIT", ObjectVisibilityRange>, payload: unknown, { applicationId }: { applicationId?: string } = {}) {
      const { applicationNames } = agentListFactsSchema.parse(payload);
      const applicationLabel = (id: string | null) =>
        id === null ? systemLevel() : Object.hasOwn(applicationNames, id) ? applicationNames[id] : id;
      const agents = await assistantStore.agentDefinitionSummaries(owner.domainId, VIEW, { includeSystem: true, editRange: EDIT });
      const owned = applicationId === undefined ? agents : agents.filter(agent => agent.application_id === applicationId);
      return owned.map(agent => storedRecord(agent, agent.editable, applicationLabel(agent.application_id)));
    },
    async delegationCandidatesFromBatch(USE: ObjectVisibilityRange, payload: unknown, { applicationId }: { applicationId?: string } = {}) {
      const { applicationNames } = agentListFactsSchema.parse(payload);
      const applicationLabel = (id: string | null) =>
        id === null ? systemLevel() : Object.hasOwn(applicationNames, id) ? applicationNames[id] : id;
      const agents = await assistantStore.agentDefinitionSummaries(owner.domainId, USE, { includeSystem: true });
      const owned = applicationId === undefined ? agents : agents.filter(agent => agent.application_id === applicationId);
      return owned.map(agent => storedRecord(agent, false, applicationLabel(agent.application_id)));
    },
    localRecordFromBatch(agent: AgentRow, payload: unknown) {
      const { editable, canViewPermissions, shared } = localRecordFactsSchema.parse(payload);
      return storedRecord(agent, editable, recordApplicationName(agent.application_id, payload), shared, canViewPermissions ?? editable);
    },
  };
}

async function prepareAgentDefinitionRecord(
  owner: AssistantOwner, viewer: AssistantCredentials, primaryKey: string,
) {
  const directory = createAgentDefinitionDirectory(owner, viewer);
  validateAgentDefinitionId(primaryKey);
  const agent = await assistantStore.agent(primaryKey, owner);
  return {
    call: { type: AGENT_DEFINITION, name: "record", parameters: {
      primaryKey, ownerId: agent.owner_id,
      ...(agent.coauthor_ids?.length ? { coauthorIds: agent.coauthor_ids } : {}),
      ...(agent.application_id !== null && { applicationId: agent.application_id }),
    } },
    present: (payload: unknown) => directory.localRecordFromBatch(agent, payload),
  };
}

export const agentDefinitionDataReadRegistrations: RegisteredDataReadRegistration[] = [
  ownerReadRegistration(AGENT_DEFINITION, "record", ({ owner, credentials, selection }) =>
    prepareAgentDefinitionRecord(owner, credentials, selection.primaryKey!)),
  ownerReadRegistration(AGENT_DEFINITION, "conversationCandidates", ({ owner, credentials, entryApplication, selection, params, cache }) => ({
    visibility: agentUseVisibility,
    present(_payload, ranges) {
      const range = ranges?.AGENT?.USE;
      if (!range) throw new HttpError(502, "The panel read owner did not provide AGENT/USE visibility", "PANEL_READ_OWNER_RESPONSE_INVALID");
      return cache.read(stableJson([selection.typeId, selection.method, selection.primaryKey ?? null, params, range]), async () => {
        const { listAssistantAgentsInRange } = await import("../assistant/agents");
        const { agents } = await listAssistantAgentsInRange(owner, credentials, range, entryApplication);
        return agents.map(agent => {
          const row = conversationAgentRow(agent);
          // Panel outputs hold scalars only, so the shell reads attachment and report skill support as scalar flags.
          const outputs = {
            ...row.outputs,
            attachmentFiles: agent.attachments.files,
            attachmentImages: agent.attachments.images,
            ...(agent.reportSkill ? { reportSkill: true } : {}),
            ...(agent.showInAgentPicker === false ? { showInAgentPicker: false } : {}),
          };
          const fields = agent.starterPrompts?.length
            ? { ...row.fields, starterPrompts: agent.starterPrompts }
            : row.fields;
          return { ...row, fields, outputs: agent.kind ? { ...outputs, kind: agent.kind } : outputs };
        });
      });
    },
  })),
  localReadRegistration(AGENT_DEFINITION, "list", {
    visibility: [{ kind: "AGENT", verbs: ["VIEW", "EDIT"] }],
    readJavaFacts: true,
    read: (owner, ranges, facts, credentials, _key, params) =>
      createAgentDefinitionDirectory(owner, credentials).listFromBatch(ranges!.AGENT, facts, params),
  }),
  localReadRegistration(AGENT_DEFINITION, "delegationCandidates", {
    visibility: [{ kind: "AGENT", verbs: ["USE"] }],
    readJavaFacts: true,
    read: (owner, ranges, facts, credentials, _key, params) =>
      createAgentDefinitionDirectory(owner, credentials).delegationCandidatesFromBatch(ranges!.AGENT.USE, facts, params),
  }),
];
