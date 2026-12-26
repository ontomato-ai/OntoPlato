import type { AgentRef } from "@ontomato/contracts/agent-channel";
import { defaultAssistantSkills, regularAssistantSkills } from "../../config/assistant-defaults";
import {
  platformSkillRef,
  runtimeSkillKey,
  type OntoplatoSkillCallback,
  type RuntimeSkillRef,
  type RuntimeSkillSelection,
} from "@ontomato/contracts/agent-runtime-skills";
import { RETRIEVAL_AGENT_ID } from "@ontomato/contracts/product-governance";
import { SkillScanner } from "../../core/skills/discovery/scanner";
import { APP_BUILDER, APP_BUILDER_KIND } from "../app-builder/definition";
import { OPS_DIAGNOSIS, OPS_DIAGNOSIS_KIND } from "../ops-diagnosis/definition";
import { GOVERNANCE_KIND, GOVERNANCE_SKILLS } from "./governance-definition";
import { RUN_SKILL_CALLBACKS } from "./execution-callback";

export const RETRIEVAL_KIND = "retrieval";
export const RETRIEVAL_SUPPORTED_CALLBACKS: readonly OntoplatoSkillCallback[] = ["retrieval", "retrieval-session"];
export const RETRIEVAL_BUILT_IN_SKILLS: readonly RuntimeSkillSelection[] = [
  { ...platformSkillRef("ontoplato-query"), preload: true },
  { ...platformSkillRef("ontoplato-data-retrieval"), preload: true },
];
export const RETRIEVAL_AGENT = {
  id: RETRIEVAL_AGENT_ID,
  kind: RETRIEVAL_KIND,
  applicationId: null as string | null,
  name: "Data retrieval",
  description: "Answer a data question using the ontology",
  skills: RETRIEVAL_BUILT_IN_SKILLS,
  supportedCallbacks: RETRIEVAL_SUPPORTED_CALLBACKS,
  delegationTargets: [] as readonly AgentRef[],
};

export const RETRIEVER_AGENT_REF: AgentRef = { providerId: "ontology", agentId: RETRIEVAL_AGENT_ID };

const DEFAULT_PAGE_OPERATOR_SKILL = platformSkillRef("ontoplato-page-operator");
const DEFAULT_WORKFLOW_OPERATOR_SKILL = platformSkillRef("ontoplato-workflow-operator");

const withPageOperator = (skills: readonly RuntimeSkillRef[]): RuntimeSkillRef[] => [
  ...skills.filter(skill => skill.name !== DEFAULT_PAGE_OPERATOR_SKILL.name),
  DEFAULT_PAGE_OPERATOR_SKILL,
];

const withWorkflowOperator = (skills: readonly RuntimeSkillRef[]): RuntimeSkillRef[] => [
  ...skills.filter(skill => skill.name !== DEFAULT_WORKFLOW_OPERATOR_SKILL.name),
  DEFAULT_WORKFLOW_OPERATOR_SKILL,
];

export const presetAgentDefinitions = {
  regular: {
    kind: "regular",
    applicationId: "agents",
    name: "Assistant",
    description: "Ask questions about your data",
    skills: withWorkflowOperator(regularAssistantSkills),
    delegationTargets: [RETRIEVER_AGENT_REF] as readonly AgentRef[],
    icon: JSON.stringify({ key: "MessageSquare", color: "#EEF7FF" }),
  },
  analysis: {
    kind: "analysis",
    applicationId: "agents",
    name: "Analyst",
    description: "Investigate questions and produce reports",
    skills: defaultAssistantSkills.filter(skill => skill.name !== DEFAULT_PAGE_OPERATOR_SKILL.name),
    delegationTargets: [RETRIEVER_AGENT_REF] as readonly AgentRef[],
    icon: JSON.stringify({ key: "BarChart3", color: "#F1EFFF" }),
  },
  [GOVERNANCE_KIND]: {
    kind: GOVERNANCE_KIND,
    applicationId: "agents",
    name: "Knowledge governance",
    description: "Review business knowledge with traceable evidence",
    skills: withPageOperator(GOVERNANCE_SKILLS),
    delegationTargets: [] as readonly AgentRef[],
    icon: JSON.stringify({ key: "BookOpenCheck", color: "#EFFFF8" }),
  },
  "gewu-modeling": {
    kind: "gewu-modeling",
    applicationId: "app-datagov-workbench",
    name: "格物建模助手",
    description: "在格物工作台中基于当前可访问的数据源推进本体建模，并核对投影回读。",
    skills: [] as readonly RuntimeSkillSelection[],
    builtInSkills: [
      { ...platformSkillRef("ontoplato-gewu-modeling"), preload: true },
      platformSkillRef("gewu-mapping-rule-design"),
      platformSkillRef("gewu-ontology-direct-mapping"),
      platformSkillRef("gewu-ontology-incremental-modeling"),
      { ...platformSkillRef("gewu-ontology-modeling"), preload: true },
      platformSkillRef("gewu-ontology-modeling-report"),
      platformSkillRef("ontoplato-gewu-questions"),
      platformSkillRef("ontoplato-gewu-semantics"),
      platformSkillRef("ontoplato-gewu-quality"),
      platformSkillRef("ontoplato-gewu-extraction"),
      { ...platformSkillRef("ontoplato-gewu-import"), preload: true },
      DEFAULT_PAGE_OPERATOR_SKILL,
    ],
    supportedCallbacks: ["page-control"] as readonly OntoplatoSkillCallback[],
    delegationTargets: [] as readonly AgentRef[],
    icon: JSON.stringify({ key: "Workflow", color: "#EAF3FF" }),
  },
  "gewu-knowledge": {
    kind: "gewu-knowledge",
    applicationId: "app-datagov-workbench",
    name: "格物知识访谈助手",
    description: "在格物工作台中通过业务访谈沉淀有依据的对象、关系、术语、规则、流程与访谈纪要。",
    skills: [] as readonly RuntimeSkillSelection[],
    builtInSkills: [
      { ...platformSkillRef("ontoplato-gewu-modeling"), preload: true },
      { ...platformSkillRef("ontoplato-gewu-knowledge"), preload: true },
      { ...platformSkillRef("ontoplato-gewu-extraction"), preload: true },
      { ...platformSkillRef("ontoplato-gewu-questions"), preload: true },
      DEFAULT_PAGE_OPERATOR_SKILL,
    ],
    supportedCallbacks: ["page-control"] as readonly OntoplatoSkillCallback[],
    delegationTargets: [] as readonly AgentRef[],
    icon: JSON.stringify({ key: "BookOpenCheck", color: "#FFF4E5" }),
  },
} as const;

export type PresetAgentKind = keyof typeof presetAgentDefinitions;

export function isPresetAgentKind(kind: string): kind is PresetAgentKind {
  return Object.hasOwn(presetAgentDefinitions, kind);
}

export type PresetAgent = {
  id?: string;
  kind: string;
  applicationId: string | null;
  name: string;
  description: string;
  skills: readonly RuntimeSkillSelection[];
  builtInSkills?: readonly RuntimeSkillSelection[];
  supportedCallbacks?: readonly OntoplatoSkillCallback[];
  delegationTargets: readonly AgentRef[];
  icon?: string;
};

/**
 * Every platform-shipped agent installed in a domain (presets and system agents), in list order.
 * System agents store only domain-added skills in `definition.skills` (`[]` initially); their platform
 * built-in skills are merged dynamically at read/run time so product releases update them automatically.
 */
export const presetAgents: readonly PresetAgent[] = [
  presetAgentDefinitions.regular,
  presetAgentDefinitions.analysis,
  presetAgentDefinitions[GOVERNANCE_KIND],
  presetAgentDefinitions["gewu-modeling"],
  presetAgentDefinitions["gewu-knowledge"],
  { ...APP_BUILDER, kind: APP_BUILDER_KIND, skills: [] },
  { ...OPS_DIAGNOSIS, kind: OPS_DIAGNOSIS_KIND, skills: [], builtInSkills: OPS_DIAGNOSIS.skills },
  { ...RETRIEVAL_AGENT, skills: [], builtInSkills: RETRIEVAL_BUILT_IN_SKILLS },
];

/** Derive the default skills for the regular preset from platform skill descriptors and host callbacks. */
export function regularPresetSkillsFromCatalogue(
  entries: readonly { id: string; config: { selectionScope?: string; callbacks: readonly OntoplatoSkillCallback[] } }[],
): RuntimeSkillSelection[] {
  const selections = new Map<string, RuntimeSkillSelection>();
  for (const { id, config } of entries) {
    if (config.selectionScope === "system-only" || !config.callbacks.every(callback => RUN_SKILL_CALLBACKS.has(callback))) continue;
    const skill = platformSkillRef(id);
    selections.set(runtimeSkillKey(skill), id === "ontoplato-analyst" ? { ...skill, preload: true } : skill);
  }
  return [...selections.values()].sort((a, b) =>
    Number(Boolean(b.preload)) - Number(Boolean(a.preload)) || a.name.localeCompare(b.name, "en"));
}

/** The new-domain catalog uses current platform skills. Offline migration uses the legacy preset definitions above. */
export async function presetAgentsForDomainSeed(platformSkillsDirectory: string): Promise<readonly PresetAgent[]> {
  const catalogue = await new SkillScanner(platformSkillsDirectory, true).scan();
  const skills = regularPresetSkillsFromCatalogue(catalogue);
  return presetAgents.map(preset => preset.kind === "regular" ? { ...preset, skills } : preset);
}

export const presetAgentsByKind: ReadonlyMap<string, PresetAgent> = new Map(
  presetAgents.map(agent => [agent.kind, agent]),
);

/** A preset's place in the list above, or undefined for a user-built agent. */
export function presetSortOrder(kind: string): number | undefined {
  const index = presetAgents.findIndex(preset => preset.kind === kind);
  return index < 0 ? undefined : index;
}
