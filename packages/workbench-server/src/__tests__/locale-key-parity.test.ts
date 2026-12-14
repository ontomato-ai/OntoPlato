import { en } from "../i18n/locales/en";
import { describe, expect, it } from "vitest";
import { ar } from "../i18n/locales/ar";
import { de } from "../i18n/locales/de";
import { fr } from "../i18n/locales/fr";
import { it as italian } from "../i18n/locales/it";
import { ja } from "../i18n/locales/ja";
import { zhCN } from "../i18n/locales/zh-CN";
import { zhTW } from "../i18n/locales/zh-TW";

const isPanelKey = (key: string) => key.startsWith("panels.");
const isPlatformOntologyKey = (key: string) => key.startsWith("platformOntology.");
const isEpistemeErrorKey = (key: string) => key.startsWith("episteme.errors.");
const mqlOpsKeys = ["panels.ops.dsl.mqlStatement", "panels.ops.dsl.noMql"] as const;
const placeholders = (message: string) => [...new Set(message.match(/\{\w+\}/g) ?? [])].sort();

const nonEnglishLocales = Object.entries({ ar, de, fr, it: italian, ja, "zh-CN": zhCN, "zh-TW": zhTW });

function expectContainsEnglish(
  messages: Readonly<Record<string, unknown>>,
  english: ReadonlyArray<readonly [string, unknown]>,
) {
  expect(english.map(([key]) => key).filter((key) => !Object.hasOwn(messages, key))).toEqual([]);
  for (const [key, value] of english) {
    const translation = messages[key];
    expect(typeof translation, key).toBe("string");
    expect(String(translation).trim(), key).not.toBe("");
    expect(placeholders(String(translation)), key).toEqual(placeholders(String(value)));
  }
}

describe("面板与属主操作服务端词包", () => {
  it.each(nonEnglishLocales)(
    "%s 含全部 panels.* 词条和占位符",
    (_locale, messages: Readonly<Record<string, unknown>>) => {
      const english = Object.entries(en).filter(([key]) => isPanelKey(key));
      expect(english.length).toBeGreaterThan(0);
      expectContainsEnglish(messages, english);
      for (const key of mqlOpsKeys) expect(String(messages[key]).trim(), key).not.toBe("");
    },
  );
});

describe("能力图谱服务端词包", () => {
  it.each(nonEnglishLocales)(
    "%s 含全部公共能力图谱词条和占位符",
    (_locale, messages: Readonly<Record<string, unknown>>) => {
      const english = Object.entries(en).filter(([key]) => isPlatformOntologyKey(key));
      expectContainsEnglish(messages, english);
    },
  );
});

describe("表单校验错误词包", () => {
  it.each(nonEnglishLocales)(
    "%s 覆盖全部 validation.field 词条和占位符",
    (_locale, messages: Readonly<Record<string, unknown>>) => {
      const english = Object.entries(en).filter(([key]) => key.startsWith("validation.field."));
      expectContainsEnglish(messages, english);
    },
  );
});

describe("知识库拒绝词包", () => {
  it.each(nonEnglishLocales)(
    "%s 含全部知识库拒绝词条和占位符",
    (_locale, messages: Readonly<Record<string, unknown>>) => {
      const english = Object.entries(en).filter(([key]) => isEpistemeErrorKey(key));
      expect(english.length).toBeGreaterThan(0);
      expectContainsEnglish(messages, english);
    },
  );
});
