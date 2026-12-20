import { platformSkillRef } from "@ontomato/contracts/agent-runtime-skills";
import { GEWU_ENTRY, GEWU_KIND } from "./definition";

export const GEWU_SKILLS = [
  "gewu-ontology-modeling", "gewu-ontology-direct-mapping", "gewu-ontology-incremental-modeling",
  "gewu-mapping-rule-design", "gewu-ontology-modeling-report",
] as const;

// Resolved against the application's registered placement, never a general chat fallback.
export const GEWU_AGENT = {
  kind: GEWU_KIND,
  applicationId: GEWU_ENTRY.applicationId,
  name: "格物 · 本体建模",
  description: "数据源建模、字段映射与本体建模报告",
  skills: [],
  builtInSkills: [
    platformSkillRef("ontoplato-page-operator"),
    ...GEWU_SKILLS.map(name => ({ ...platformSkillRef(name), preload: name === "gewu-ontology-modeling" })),
  ],
  delegationTargets: [],
} as const;
