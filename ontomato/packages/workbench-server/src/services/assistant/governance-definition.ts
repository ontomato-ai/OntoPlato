import { platformSkillRef } from "@ontomato/contracts/agent-runtime-skills";

export const GOVERNANCE_KIND = "knowledge-governance";
export const GOVERNANCE_SKILL = platformSkillRef("ontoplato-knowledge-governance");
export const GOVERNANCE_KNOWLEDGE_SUBMIT_SKILL = platformSkillRef("ontoplato-knowledge-submit");
export const GOVERNANCE_REPORT_SKILL = platformSkillRef("ontoplato-report");
export const GOVERNANCE_SKILLS = [
  GOVERNANCE_SKILL,
  GOVERNANCE_KNOWLEDGE_SUBMIT_SKILL,
  GOVERNANCE_REPORT_SKILL,
];
