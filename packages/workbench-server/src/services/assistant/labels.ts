import { tForLocale } from "../../i18n";
import { APP_BUILDER_KIND } from "../app-builder/definition";
import { OPS_DIAGNOSIS_KIND } from "../ops-diagnosis/definition";
import { presetAgentsByKind, RETRIEVAL_KIND } from "./preset-definitions";

const SHIPPED_LABEL_KEYS: Readonly<Record<string, { nameKey: string; descriptionKey: string }>> = {
  "taxis-project": {
    nameKey: "assistant.default.taxis-project.name",
    descriptionKey: "assistant.default.taxis-project.description",
  },
  regular: { nameKey: "assistant.default.regular.name", descriptionKey: "assistant.default.regular.description" },
  analysis: { nameKey: "assistant.default.analysis.name", descriptionKey: "assistant.default.analysis.description" },
  "knowledge-governance": {
    nameKey: "assistant.default.knowledge-governance.name",
    descriptionKey: "assistant.default.knowledge-governance.description",
  },
  [APP_BUILDER_KIND]: {
    nameKey: "panels.simplePages.defaultBuilderAgentName",
    descriptionKey: "panels.simplePages.builderDescription",
  },
  [OPS_DIAGNOSIS_KIND]: {
    nameKey: "panels.simplePages.diagnosisAgent",
    descriptionKey: "panels.simplePages.diagnosisDescription",
  },
  [RETRIEVAL_KIND]: {
    nameKey: "panels.agentDefinition.retrievalName",
    descriptionKey: "panels.agentDefinition.retrievalDescription",
  },
};

function localizeShippedField(
  kind: string,
  stored: string,
  field: "name" | "description",
  locale?: string,
): string {
  const shipped = presetAgentsByKind.get(kind);
  const keys = SHIPPED_LABEL_KEYS[kind];
  if (shipped && keys && shipped[field] === stored) {
    return tForLocale(locale, field === "name" ? keys.nameKey : keys.descriptionKey);
  }
  return stored;
}

function storeShippedField(
  agent: { kind: string; name: string; description: string },
  text: string,
  field: "name" | "description",
  locale?: string,
): string {
  const shipped = presetAgentsByKind.get(agent.kind);
  if (shipped && text === localizeShippedField(agent.kind, shipped[field], field, locale)) {
    return shipped[field];
  }
  return text === localizeShippedField(agent.kind, agent[field], field, locale) ? agent[field] : text;
}

/** Localize only shipped names across presets and system agents; domain-authored names remain verbatim. */
export function assistantName(agent: { kind: string; name: string }, locale?: string) {
  return localizeShippedField(agent.kind, agent.name, "name", locale);
}

/** Localize only shipped descriptions across presets and system agents; domain-authored descriptions remain verbatim. */
export function assistantDescription(agent: { kind: string; description: string }, locale?: string) {
  return localizeShippedField(agent.kind, agent.description, "description", locale);
}

/**
 * What to store for a name a reader saves. A shipped name, shown in the reader's language, is stored as its original —
 * whether the agent still had it or the reader reset a renamed agent to it — so it keeps following each reader's language.
 */
export function storedAssistantName(agent: { kind: string; name: string }, text: string, locale?: string) {
  return storeShippedField({ ...agent, description: "" }, text, "name", locale);
}

/** What to store for a description a reader saves, by the same rule as {@link storedAssistantName}. */
export function storedAssistantDescription(agent: { kind: string; description: string }, text: string, locale?: string) {
  return storeShippedField({ ...agent, name: "" }, text, "description", locale);
}
