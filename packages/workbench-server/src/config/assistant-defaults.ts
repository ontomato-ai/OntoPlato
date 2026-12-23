import { ARTIFACT_CHART_SKILLS } from "@ontomato/contracts/agent-artifact-markdown";
import { platformSkillRef, type RuntimeSkillSelection } from "@ontomato/contracts/agent-runtime-skills";

export const defaultAssistantSkills: RuntimeSkillSelection[] = [
  { ...platformSkillRef("ontoplato-analyst"), preload: true },
  platformSkillRef("ontoplato-query"),
  platformSkillRef("ontoplato-knowledge-submit"),
  platformSkillRef("ontoplato-report"),
  platformSkillRef("ontoplato-product-guide"),
  platformSkillRef("ontoplato-feedback"),
  ...ARTIFACT_CHART_SKILLS,
  platformSkillRef("ontoplato-page-operator"),
];

/**
 * Every official platform skill a regular (non-system) agent may select.
 * Skills marked system-only stay with their owning system agents.
 */
export const regularAssistantSkills: RuntimeSkillSelection[] = [
  ...defaultAssistantSkills,
  platformSkillRef("ontoplato-adapter-builder"),
  platformSkillRef("ontoplato-agent-builder"),
  platformSkillRef("ontoplato-book-modeling"),
  platformSkillRef("ontoplato-capability-builder"),
  platformSkillRef("ontoplato-demo"),
  platformSkillRef("ontoplato-domain-config"),
  platformSkillRef("ontoplato-engine-adapter-builder"),
  platformSkillRef("ontoplato-identity-plugin-builder"),
  platformSkillRef("ontoplato-knowledge-governance"),
  platformSkillRef("ontoplato-model-builder"),
  platformSkillRef("ontoplato-ops-diagnosis"),
  platformSkillRef("ontoplato-panel-builder"),
  platformSkillRef("ontoplato-permission"),
  platformSkillRef("ontoplato-workflow-admin"),
  platformSkillRef("ontoplato-workflow-operator"),
];
