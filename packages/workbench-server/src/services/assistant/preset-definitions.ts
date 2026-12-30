import type { AgentRef } from "@ontomato/contracts/agent-channel";
import { defaultAssistantSkills, regularAssistantSkills } from "../../config/assistant-defaults";
import {
  platformSkillRef,
  type OntoplatoSkillCallback,
  type RuntimeSkillRef,
  type RuntimeSkillSelection,
} from "@ontomato/contracts/agent-runtime-skills";
import { RETRIEVAL_AGENT_ID, TAXIS_PROJECT_AGENT_ID } from "@ontomato/contracts/product-governance";
import { APP_BUILDER, APP_BUILDER_KIND } from "../app-builder/definition";
import { OPS_DIAGNOSIS, OPS_DIAGNOSIS_KIND } from "../ops-diagnosis/definition";
import { GOVERNANCE_KIND, GOVERNANCE_SKILLS } from "./governance-definition";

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
  "taxis-project": {
    id: TAXIS_PROJECT_AGENT_ID,
    kind: "taxis-project",
    applicationId: "taxis",
    name: "Taxis project assistant",
    description: "Check project progress and prepare work for your confirmation.",
    skills: [] as readonly RuntimeSkillSelection[],
    builtInSkills: [] as readonly RuntimeSkillSelection[],
    delegationTargets: [] as readonly AgentRef[],
    icon: JSON.stringify({ key: "ClipboardList", color: "#EAF3FF" }),
  },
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
  presetAgentDefinitions["taxis-project"],
];

export const presetAgentsByKind: ReadonlyMap<string, PresetAgent> = new Map(
  presetAgents.map(agent => [agent.kind, agent]),
);

/** A preset's place in the list above, or undefined for a user-built agent. */
export function presetSortOrder(kind: string): number | undefined {
  const index = presetAgents.findIndex(preset => preset.kind === kind);
  return index < 0 ? undefined : index;
}
