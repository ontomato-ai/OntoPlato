import { assistantAgentListSchema } from "@ontomato/contracts/assistant-chat";
import type { AssistantAgentsQuery, PageEntrance } from "@ontomato/contracts/page-context";
import type { AssistantCredentials } from "../../platform/agent-runtime/runtime";
import { isAppBuilderKind } from "../app-builder/definition";
import { isOpsDiagnosisKind } from "../ops-diagnosis/definition";
import type { DefinitionVisibilityRange } from "../product-panels/access";
import type { RegisteredDataReadContext } from "../product-panels/registered-data-read";
import { agentInVisibilityRange, allowedAgents } from "./authorization";
import { assistantStore, type AgentRow, type AssistantOwner } from "./store";
import { isPresetAgentKind } from "./preset-definitions";
import { assistantDescription, assistantName } from "./labels";
import { skillRegistryManager } from "../skills/registry-manager";
import { effectiveAssistantSkills, hasDeclaredSkillCallback, hasReportSkill } from "./skills";
import { requirePanelEntry } from "../product-panels/application-use";
import { locateViaJava } from "../product-panels/java-panel-reads";
import { HttpError } from "../../utils/errors";
import { RuntimeClient } from "../../infrastructure/agent-runtime/client";

const AGENTS_APPLICATION = "agents";

type EntryApplication = RegisteredDataReadContext["entryApplication"];
type CandidateContext = {
  entryApplication?: EntryApplication;
  legacyApplicationId?: string;
  page?: PageEntrance;
  allApplications?: boolean;
};

export function listAssistantAgents(owner: AssistantOwner, credentials: AssistantCredentials, query: AssistantAgentsQuery = {}) {
  // The existing chat host sends only an application ID until it binds the registered candidate read.
  const context = "pageKey" in query ? { page: query }
    : "applicationId" in query ? { legacyApplicationId: query.applicationId } : {};
  return readAssistantAgents(owner, credentials, context, agents => allowedAgents(agents, "USE", credentials));
}

export function listAssistantAgentsInRange(
  owner: AssistantOwner, credentials: AssistantCredentials, range: DefinitionVisibilityRange, entryApplication?: EntryApplication,
  { allApplications = false }: { allApplications?: boolean } = {},
) {
  return readAssistantAgents(owner, credentials, { entryApplication, allApplications }, agents =>
    agents.filter(agent => agent.enabled && agentInVisibilityRange(agent, range, owner.domainId)),
  );
}

async function readAssistantAgents(
  owner: AssistantOwner, credentials: AssistantCredentials, { entryApplication, legacyApplicationId, page, allApplications = false }: CandidateContext,
  admit: (agents: AgentRow[]) => AgentRow[] | Promise<AgentRow[]>,
) {
  const admitted = await admit(await assistantStore.channelAgents(owner.domainId));
  // Page composers and reads without an application use the agents platform.
  const applicationId = entryApplication?.applicationId ?? legacyApplicationId ?? page?.applicationId ?? AGENTS_APPLICATION;
  let includePlatformAgents = entryApplication?.includePlatformAgentsInChat !== false;
  let entry: Awaited<ReturnType<typeof requirePanelEntry>> | undefined;
  if (page) {
    // The entry lookup itself is the admission check. The registration facts carry the host application's chat scope;
    // the public entry resolution deliberately does not expose that internal composition fact.
    entry = await requirePanelEntry(credentials, { applicationId: page.applicationId, useId: page.entryKey }, owner);
    const located = await locateViaJava([{ applicationId: page.applicationId, useId: page.entryKey }], credentials);
    const registration = located.entries[0];
    if (registration.kind === "error") throw new HttpError(registration.status, registration.error, registration.code, undefined, { source: "java", params: registration.params });
    includePlatformAgents = registration.entry.includePlatformAgentsInChat !== false;
  }
  const definitions = allApplications
    ? admitted
    : admitted.filter(agent => agent.application_id === applicationId ||
      (includePlatformAgents && agent.application_id === AGENTS_APPLICATION));
  const builder = definitions.find(agent => isAppBuilderKind(agent.kind));
  const [options, registry] = await Promise.all([
    new RuntimeClient(owner.domainId, undefined, owner.userId).modelOptions(),
    skillRegistryManager.forDomain(owner.domainId, credentials.locale),
  ]);
  const vision = new Set(options.models.flatMap(model => model.type === "chat" && model.vision ? [model.name] : []));
  const summary = (agent: AgentRow) => {
    const reportSkill = hasReportSkill(agent, registry);
    return {
      id: agent.id, name: assistantName(agent, credentials.locale), description: assistantDescription(agent, credentials.locale),
      icon: agent.icon, enabled: agent.enabled, applicationId: agent.application_id,
      ...(!page && applicationId === AGENTS_APPLICATION && agent.show_in_agent_picker === false && { showInAgentPicker: false }),
      ...(isPresetAgentKind(agent.kind) || isOpsDiagnosisKind(agent.kind) || isAppBuilderKind(agent.kind) ? { kind: agent.kind } : {}),
      ...(isAppBuilderKind(agent.kind) && { workspaceBound: true }),
      // Every workbench agent runs in a runtime session sandbox, so each has a workspace to receive files in.
      attachments: { files: true, images: vision.has(agent.model_selection.modelId ?? options.defaultModel ?? "") },
      ...(reportSkill ? { reportSkill: true } : {}),
      ...(agent.starter_prompts?.length ? { starterPrompts: agent.starter_prompts } : {}),
    };
  };
  if (!page || !entry) return assistantAgentListSchema.parse({
    agents: definitions.map(summary),
    ...(builder?.enabled && { presetAgentIds: { "app-builder": builder.id } }),
  });

  // An entry's explicit defaultAgent registration selects the default candidate. Without one the platform regular is
  // only the fallback for applications that admit platform agents; applications narrowed to their own agents have no
  // registered default, and their candidates simply speak for themselves.
  const candidates = definitions.filter(agent => agent.enabled
    && hasDeclaredSkillCallback(effectiveAssistantSkills(agent), registry, "page-control"));
  const registration = "defaultAgent" in entry.use ? entry.use.defaultAgent : undefined;
  const defaultAgent = registration ?? (includePlatformAgents ? { kind: "preset" as const, agentKind: "regular" } : undefined);
  const registered = defaultAgent?.kind === "id"
    ? admitted.find(agent => agent.id === defaultAgent.id)
    : defaultAgent
      ? admitted.find(agent => agent.kind === defaultAgent.agentKind)
      : undefined;
  if (registration && registered && registered.application_id !== applicationId
    && !(includePlatformAgents && registered.application_id === AGENTS_APPLICATION)) {
    throw new HttpError(500, `The entry's default agent belongs to application ${registered.application_id}, not ${applicationId}`, "INVALID_DEFAULT_AGENT");
  }
  const selected = defaultAgent?.kind === "id"
    ? candidates.find(agent => agent.id === defaultAgent.id)
    : defaultAgent
      ? candidates.find(agent => agent.kind === defaultAgent.agentKind)
      : undefined;

  const presetAgentIds = Object.fromEntries(candidates
    .filter(agent => isPresetAgentKind(agent.kind))
    .map(agent => [agent.kind, agent.id]));
  return assistantAgentListSchema.parse({
    agents: candidates.map(summary),
    presetAgentIds,
    ...(selected ? { defaultAgentId: selected.id } : {}),
  });
}
