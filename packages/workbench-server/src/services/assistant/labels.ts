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
