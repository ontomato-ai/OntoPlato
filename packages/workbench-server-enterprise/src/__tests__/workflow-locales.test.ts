import { expect, it } from "vitest";
import { en } from "@ontomato/workbench-server/i18n/locales/en";
import { ar } from "../locales/ar";
import { de } from "../locales/de";
import { fr } from "../locales/fr";
import { it as italian } from "../locales/it";
import { ja } from "../locales/ja";
import { zhCN } from "../locales/zh-CN";
import { zhTW } from "../locales/zh-TW";

const workflowEntries = (messages: Record<string, unknown>) => Object.entries(messages)
  .filter((entry): entry is [string, string] =>
    typeof entry[1] === "string" && (entry[0].startsWith("panels.workflow.") || /^panels\.confirmation\..*WorkflowImpact$/.test(entry[0])),
  )
  .sort(([left], [right]) => left.localeCompare(right));
const placeholders = (value: string) => value.match(/\{\w+\}/g)?.sort() ?? [];
const expectedEntries = workflowEntries(en);

it.each(Object.entries({ "zh-CN": zhCN, "zh-TW": zhTW, ja, ar, fr, de, it: italian }))(
  "contains every English workflow key and matching message parameters in %s",
  (_locale, messages: Readonly<Record<string, unknown>>) => {
    expect(expectedEntries.map(([key]) => key).filter((key) => !Object.hasOwn(messages, key))).toEqual([]);
    for (const [key, value] of expectedEntries) {
      const translation = messages[key];
      expect(typeof translation, key).toBe("string");
      expect(String(translation).trim(), key).not.toBe("");
      expect(placeholders(String(translation)), key).toEqual(placeholders(value));
    }
  },
);
