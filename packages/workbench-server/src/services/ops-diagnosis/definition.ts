import type { AgentRef } from "@ontomato/contracts/agent-channel";
import { ARTIFACT_CHART_SKILLS, ARTIFACT_MARKDOWN_PROMPT } from "@ontomato/contracts/agent-artifact-markdown";
import { platformSkillRef, type RuntimeSkillRef } from "@ontomato/contracts/agent-runtime-skills";
import { OPS_DIAGNOSIS_KIND } from "@ontomato/contracts/ops-diagnosis";
import { getPromptTemplate, renderPrompt } from "../../core/prompts/loader";
import { resolveLocale } from "../../i18n";

export { OPS_DIAGNOSIS_KIND };
export function isOpsDiagnosisKind(kind: string) { return kind === OPS_DIAGNOSIS_KIND; }
export const OPS_DIAGNOSIS_SKILL: RuntimeSkillRef = platformSkillRef("ontoplato-ops-diagnosis");
export const OPS_DIAGNOSIS = {
  kind: OPS_DIAGNOSIS_KIND,
  applicationId: "operations",
  name: "Quality diagnosis",
  description: "Read evidence and diagnose faults",
  icon: "wrench",
  skills: [
    OPS_DIAGNOSIS_SKILL,
    ...ARTIFACT_CHART_SKILLS,
    platformSkillRef("ontoplato-page-operator"),
  ],
  delegationTargets: [] as readonly AgentRef[],
};

/** Static platform prompt displayed and compared in agent settings (without runtime server time or output suffixes). */
export function opsDiagnosisBasePrompt(): string {
  return getPromptTemplate("diagnosis-agent.main.system");
}

/** The diagnosis agent's own instructions, before the run adds its reader and current page. */
export function opsDiagnosisSystemPrompt(locale?: string) {
  return [renderPrompt("diagnosis-agent.main.system", {}, resolveLocale(locale)), ARTIFACT_MARKDOWN_PROMPT].join("\n\n");
}
