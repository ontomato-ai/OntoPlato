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
