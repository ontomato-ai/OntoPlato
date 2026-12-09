import { tForLocale } from "../../i18n";
import { APP_BUILDER, isAppBuilderKind } from "../app-builder/definition";
import { isOpsDiagnosisKind } from "../ops-diagnosis/definition";
import { isPresetAgentKind, presetAgentDefinitions } from "./preset-definitions";

export function assistantName(agent: { kind: string; name: string }, locale?: string) {
  if (isOpsDiagnosisKind(agent.kind)) return tForLocale(locale, "panels.simplePages.diagnosisAgent");
  if (isAppBuilderKind(agent.kind) && APP_BUILDER.name === agent.name) {
    return tForLocale(locale, "panels.simplePages.defaultBuilderAgentName");
  }
  return isPresetAgentKind(agent.kind) && presetAgentDefinitions[agent.kind].name === agent.name
    ? tForLocale(locale, `assistant.default.${agent.kind}.name`) : agent.name;
}

/** Localize only shipped descriptions; user-authored descriptions remain domain content. */
export function assistantDescription(agent: { kind: string; description: string }, locale?: string) {
  if (isOpsDiagnosisKind(agent.kind)) return tForLocale(locale, "panels.simplePages.diagnosisDescription");
  if (isAppBuilderKind(agent.kind) && APP_BUILDER.description === agent.description) {
    return tForLocale(locale, "panels.simplePages.builderDescription");
  }
  return isPresetAgentKind(agent.kind) && presetAgentDefinitions[agent.kind].description === agent.description
    ? tForLocale(locale, `assistant.default.${agent.kind}.description`) : agent.description;
}

/**
 * What to store for a name a reader saves. A shipped name, shown in the reader's language, is stored as its original —
 * whether the agent still had it or the reader reset a renamed preset to it — so it keeps following each reader's language.
 */
export function storedAssistantName(agent: { kind: string; name: string }, text: string, locale?: string) {
  if (isPresetAgentKind(agent.kind)) {
    const { name } = presetAgentDefinitions[agent.kind];
    if (text === assistantName({ kind: agent.kind, name }, locale)) return name;
  }
  return text === assistantName(agent, locale) ? agent.name : text;
}

/** What to store for a description a reader saves, by the same rule as {@link storedAssistantName}. */
export function storedAssistantDescription(agent: { kind: string; description: string }, text: string, locale?: string) {
  if (isPresetAgentKind(agent.kind)) {
    const { description } = presetAgentDefinitions[agent.kind];
    if (text === assistantDescription({ kind: agent.kind, description }, locale)) return description;
  }
  return text === assistantDescription(agent, locale) ? agent.description : text;
}
