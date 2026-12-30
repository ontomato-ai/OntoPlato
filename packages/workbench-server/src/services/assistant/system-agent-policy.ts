import {
  runtimeSkillKey,
  type OntoplatoSkillCallback,
  type RuntimeSkillRef,
  type RuntimeSkillSelection,
} from "@ontomato/contracts/agent-runtime-skills";
import type { AgentDefinitionCategory } from "@ontomato/contracts/platform-object-types";
import { tForLocale } from "../../i18n";
import { APP_BUILDER_KIND, appBuilderSkills } from "../app-builder/definition";
import { OPS_DIAGNOSIS, OPS_DIAGNOSIS_KIND, opsDiagnosisBasePrompt } from "../ops-diagnosis/definition";
import { skillRegistryManager } from "../skills/registry-manager";
import { AgentDefinitionFieldError } from "./definition-form-schema";
import { RUN_SKILL_CALLBACKS } from "./execution-callback";
import {
  isPresetAgentKind,
  presetAgentDefinitions,
  RETRIEVAL_AGENT,
  RETRIEVAL_BUILT_IN_SKILLS,
  RETRIEVAL_KIND,
  RETRIEVAL_SUPPORTED_CALLBACKS,
} from "./preset-definitions";
import { defaultSystemPrompt } from "./prompts";

export { RETRIEVAL_AGENT, RETRIEVAL_BUILT_IN_SKILLS, RETRIEVAL_KIND, RETRIEVAL_SUPPORTED_CALLBACKS };
export const RETRIEVAL_SUPPORTED_CALLBACK_SET: ReadonlySet<OntoplatoSkillCallback> = new Set(RETRIEVAL_SUPPORTED_CALLBACKS);
export function isRetrievalKind(kind: string): kind is typeof RETRIEVAL_KIND {
  return kind === RETRIEVAL_KIND;
}

/** Platform callbacks supported by an agent kind at runtime; shared by picker, REST validation, and runtime. */
export function supportedCallbacksForAgent(kind?: string): ReadonlySet<OntoplatoSkillCallback> {
  return kind !== undefined && isRetrievalKind(kind) ? RETRIEVAL_SUPPORTED_CALLBACK_SET : RUN_SKILL_CALLBACKS;
}

export const SYSTEM_AGENT_KINDS = [
  APP_BUILDER_KIND, OPS_DIAGNOSIS_KIND, RETRIEVAL_KIND, "gewu-modeling", "gewu-knowledge", "taxis-project",
] as const;
export type SystemAgentKind = (typeof SYSTEM_AGENT_KINDS)[number];

const SYSTEM_AGENT_KIND_SET: ReadonlySet<string> = new Set(SYSTEM_AGENT_KINDS);

export function isSystemAgentKind(kind: string): kind is SystemAgentKind {
  return SYSTEM_AGENT_KIND_SET.has(kind);
}

export function agentDelegationProviderId(kind: string): "workbench" | "ontology" {
  return isRetrievalKind(kind) ? "ontology" : "workbench";
}

export function agentDefinitionCategory(kind: string): AgentDefinitionCategory {
  if (isSystemAgentKind(kind)) return "system";
  return isPresetAgentKind(kind) ? "preset" : "custom";
}

/**
 * Platform built-in skills for one system agent in the caller's locale.
 * Resolved dynamically from platform sources so product releases update them without touching stored definitions.
 */
export async function systemAgentBuiltInSkills(
  kind: SystemAgentKind,
  locale?: string,
): Promise<RuntimeSkillSelection[]> {
  if (isPresetAgentKind(kind) && "builtInSkills" in presetAgentDefinitions[kind])
    return [...presetAgentDefinitions[kind].builtInSkills];
  if (kind === APP_BUILDER_KIND) {
    const publicById = new Map((await skillRegistryManager.publicSkills(locale)).map(meta => [meta.id, meta]));
    return (await appBuilderSkills(locale)).filter(ref => {
      const meta = publicById.get(ref.name);
      return meta !== undefined && meta.config.callbacks.every(callback => RUN_SKILL_CALLBACKS.has(callback));
    });
  }
  if (kind === OPS_DIAGNOSIS_KIND) {
    return [...OPS_DIAGNOSIS.skills];
  }
  return [...RETRIEVAL_BUILT_IN_SKILLS];
}

/** Merge platform built-in skills in front of domain-added skills, deduplicated by runtime identity. */
export function mergeSystemAgentSkills(
  builtIn: readonly RuntimeSkillSelection[],
  extra: readonly RuntimeSkillSelection[],
): RuntimeSkillSelection[] {
  const seen = new Set(builtIn.map(runtimeSkillKey));
  const merged: RuntimeSkillSelection[] = [...builtIn];
  for (const skill of extra) {
    const key = runtimeSkillKey(skill);
    if (seen.has(key)) continue;
    seen.add(key);
    merged.push(skill);
  }
  return merged;
}

/**
 * Resolve the platform-managed system prompt for a system agent.
 * App Builder and Quality Diagnosis live in Workbench; Data Retrieval's prompt stays uniquely owned by Java.
 */
export async function systemAgentPrompt(
  kind: SystemAgentKind,
  locale: string | undefined,
  readRetrieverPrompt: () => Promise<string>,
): Promise<string> {
  if (isPresetAgentKind(kind)) return defaultSystemPrompt(kind, locale) ?? "";
  if (kind === APP_BUILDER_KIND) return defaultSystemPrompt(APP_BUILDER_KIND, locale) ?? "";
  if (kind === OPS_DIAGNOSIS_KIND) return opsDiagnosisBasePrompt();
  return readRetrieverPrompt();
}

/** Lock 3: built-in system agents cannot be deleted. */
export function systemAgentDeletionRestriction(kind: string, locale?: string): { reason: string } | undefined {
  if (!isSystemAgentKind(kind)) return undefined;
  return { reason: tForLocale(locale, "panels.agentDefinition.systemCannotDelete") };
}

/** Form field locks for the 4 platform-governed properties of system agents (prompt and enabled state). */
export function systemAgentFieldLock(
  kind: string,
  fieldKey: string,
  locale?: string,
): { readOnly: true; readOnlyReason: string } | undefined {
  if (!isSystemAgentKind(kind)) return undefined;
  if (fieldKey === "systemPrompt") {
    return { readOnly: true, readOnlyReason: tForLocale(locale, "panels.agentForm.systemPromptReadOnly") };
  }
  if (fieldKey === "enabled") {
    return { readOnly: true, readOnlyReason: tForLocale(locale, "panels.agentForm.systemCannotDisable") };
  }
  return undefined;
}

/**
 * Single enforcement point for system agent write locks (prompt immutable, built-in skills non-removable,
 * cannot disable). Returns the domain-added skills to persist (built-ins are stripped because they are merged dynamically).
 */
export function enforceSystemAgentUpdateLocks(
  kind: SystemAgentKind,
  params: {
    enabled?: boolean;
    systemPrompt?: string;
    currentSystemPrompt: string;
    skills?: readonly RuntimeSkillSelection[];
    builtInSkills: readonly RuntimeSkillSelection[];
    changed?: (field: "enabled" | "systemPrompt" | "skills") => boolean;
  },
  locale?: string,
): { extraSkills?: RuntimeSkillSelection[] } {
  const isChanged = params.changed ?? (() => true);
  if (isChanged("enabled") && params.enabled === false) {
    const message = tForLocale(locale, "panels.agentForm.systemCannotDisable");
    throw new AgentDefinitionFieldError(400, message, "SYSTEM_AGENT_FIELD_LOCKED", [
      { field: "/enabled", code: "invalid_option", message },
    ]);
  }
  if (
    isChanged("systemPrompt")
    && params.systemPrompt !== undefined
    && params.systemPrompt.trim() !== params.currentSystemPrompt.trim()
  ) {
    const message = tForLocale(locale, "panels.agentForm.systemPromptReadOnly");
    throw new AgentDefinitionFieldError(400, message, "SYSTEM_AGENT_FIELD_LOCKED", [
      { field: "/systemPrompt", code: "invalid_option", message },
    ]);
  }
  if (params.skills === undefined || !isChanged("skills")) {
    return {};
  }
  const submittedKeys = new Set(params.skills.map(runtimeSkillKey));
  const builtInKeys = new Set(params.builtInSkills.map(runtimeSkillKey));
  for (const key of builtInKeys) {
    if (!submittedKeys.has(key)) {
      const message = tForLocale(locale, "panels.agentForm.systemBuiltInSkillsRequired");
      throw new AgentDefinitionFieldError(400, message, "SYSTEM_AGENT_FIELD_LOCKED", [
        { field: "/skills", code: "invalid_option", message },
      ]);
    }
  }
  const extraSkills: RuntimeSkillSelection[] = [];
  const seenExtra = new Set<string>();
  for (const skill of params.skills) {
    const key = runtimeSkillKey(skill);
    if (builtInKeys.has(key) || seenExtra.has(key)) continue;
    seenExtra.add(key);
    extraSkills.push(skill);
  }
  return { extraSkills };
}

export function systemAgentLockedSkillKeys(builtIn: readonly RuntimeSkillRef[]): ReadonlySet<string> {
  return new Set(builtIn.map(runtimeSkillKey));
}
