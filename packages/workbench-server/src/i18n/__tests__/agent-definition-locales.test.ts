import { expect, it } from "vitest";
import { ar } from "../locales/ar";
import { de } from "../locales/de";
import { fr } from "../locales/fr";
import { it as italian } from "../locales/it";
import { ja } from "../locales/ja";
import { zhCN } from "../locales/zh-CN";
import { zhTW } from "../locales/zh-TW";

it.each(Object.entries({ "zh-CN": zhCN, "zh-TW": zhTW, ja, ar, fr, de, it: italian }))(
  "provides localized agent definition messages in %s",
  (_locale, messages) => {
    for (const key of [
      "platformOntology.typeDetails.agentDefinition.rules",
      "platformOntology.typeDetails.agentDefinition.properties.starterPrompts",
      "panels.agentForm.starterPrompts",
      "panels.agentForm.help.starterPrompts",
      "panels.agentForm.showInAgentPicker",
      "panels.agentForm.help.showInAgentPicker",
      "panels.agentForm.engineFollowDefault",
      "panels.agentForm.engineFollowDefaultNamed",
      "panels.agentForm.systemReadOnly",
      "panels.agentForm.systemPromptReadOnly",
      "panels.agentForm.systemCannotDisable",
      "panels.agentForm.systemBuiltInSkillsRequired",
      "assistant.skills.systemBuiltIn.reason",
      "panels.agentDefinition.disabledCannotChat",
      "panels.agentDefinition.systemLevelCannotChat",
      "panels.agentDefinition.useForbidden",
    ] as const) {
      expect(messages[key].trim()).not.toBe("");
    }
  },
);
