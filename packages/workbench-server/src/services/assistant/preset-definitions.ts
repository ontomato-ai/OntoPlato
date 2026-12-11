import type { AgentRef } from "@ontomato/contracts/agent-channel";
import { defaultAssistantSkills } from "../../config/assistant-defaults";
import { platformSkillRef, type RuntimeSkillRef } from "@ontomato/contracts/agent-runtime-skills";
import { RETRIEVAL_AGENT_ID } from "@ontomato/contracts/product-governance";
import { APP_BUILDER, APP_BUILDER_KIND } from "../app-builder/definition";
import { OPS_DIAGNOSIS, OPS_DIAGNOSIS_KIND } from "../ops-diagnosis/definition";
import { GOVERNANCE_KIND, GOVERNANCE_SKILLS } from "./governance-definition";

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
    skills: withWorkflowOperator(defaultAssistantSkills),
    delegationTargets: [RETRIEVER_AGENT_REF] as readonly AgentRef[],
  },
  analysis: {
    kind: "analysis",
    applicationId: "agents",
    name: "Analyst",
    description: "Investigate questions and produce reports",
    skills: defaultAssistantSkills.filter(skill => skill.name !== DEFAULT_PAGE_OPERATOR_SKILL.name),
    delegationTargets: [RETRIEVER_AGENT_REF] as readonly AgentRef[],
  },
  [GOVERNANCE_KIND]: {
    kind: GOVERNANCE_KIND,
    applicationId: "agents",
    name: "Knowledge governance",
    description: "Review business knowledge with traceable evidence",
    skills: withPageOperator(GOVERNANCE_SKILLS),
    delegationTargets: [] as readonly AgentRef[],
  },
} as const;

export type PresetAgentKind = keyof typeof presetAgentDefinitions;

export function isPresetAgentKind(kind: string): kind is PresetAgentKind {
  return Object.hasOwn(presetAgentDefinitions, kind);
}

export type PresetAgent = {
  kind: string;
  applicationId: string;
  name: string;
  description: string;
  skills: readonly RuntimeSkillRef[];
  delegationTargets: readonly AgentRef[];
  icon?: string;
};

/**
 * Every preset the platform installs in a domain, in the order they appear in agent lists. This list is the only place
 * that order is decided: the stored `sort_order` column orders user-built agents, and a preset's row is brought back to
 * its place here whenever a domain is initialized again.
 */
export const presetAgents: readonly PresetAgent[] = [
  presetAgentDefinitions.regular,
  presetAgentDefinitions.analysis,
  presetAgentDefinitions[GOVERNANCE_KIND],
  // The app builder's skills are the platform catalogue, read when it runs (`appBuilderSkills`); its row keeps none.
  { ...APP_BUILDER, kind: APP_BUILDER_KIND, skills: [] },
  { ...OPS_DIAGNOSIS, kind: OPS_DIAGNOSIS_KIND, skills: withPageOperator(OPS_DIAGNOSIS.skills) },
];

/** A preset's place in the list above, or undefined for a user-built agent. */
export function presetSortOrder(kind: string): number | undefined {
  const index = presetAgents.findIndex(preset => preset.kind === kind);
  return index < 0 ? undefined : index;
}
