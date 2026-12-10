import { expect, it } from "vitest";
import { ar } from "../locales/ar";
import { de } from "../locales/de";
import { fr } from "../locales/fr";
import { it as italian } from "../locales/it";
import { ja } from "../locales/ja";
import { zhCN } from "../locales/zh-CN";
import { zhTW } from "../locales/zh-TW";

it.each(Object.entries({ "zh-CN": zhCN, "zh-TW": zhTW, ja, ar, fr, de, it: italian }))(
  "provides localized agent grant messages in %s",
  (_locale, messages) => {
    for (const key of [
      "platformOntology.typeDetails.agentDefinition.rules",
      "panels.agentForm.editReadOnly",
      "panels.agentForm.systemReadOnly",
      "panels.agentDefinition.grant",
      "panels.agentDefinition.revoke",
      "panels.agentDefinition.share",
    ] as const) {
      expect(messages[key].trim()).not.toBe("");
    }
  },
);
