import mcpCatalog from "../../../../agent-runtime/src/mcp-operation-catalog.json" with { type: "json" };
import { supportedLocales } from "../index";
import { en } from "../locales/en";
import { describe, expect, it } from "vitest";
import { ar } from "../locales/ar";
import { de } from "../locales/de";
import { fr } from "../locales/fr";
import { it as italian } from "../locales/it";
import { ja } from "../locales/ja";
import { zhCN } from "../locales/zh-CN";
import { zhTW } from "../locales/zh-TW";

const isPlatformOntologyKey = (key: string) => key.startsWith("platformOntology.")
  || key.startsWith("panels.platformOntology.");
const isObjectDetailKey = (key: string) => key.startsWith("panels.objectDetail.");
const isOpsKey = (key: string) => key.startsWith("panels.ops.");
const isEpistemeErrorKey = (key: string) => key.startsWith("episteme.errors.");
const isActionTrialKey = (key: string) => key === "panels.action.operations.trial" || key.startsWith("panels.action.trial.");
const mqlOpsKeys = ["panels.ops.dsl.mqlStatement", "panels.ops.dsl.noMql"] as const;
const placeholders = (message: string) => (message.match(/\{\w+\}/g) ?? []).sort();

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

describe("动作试跑服务端词包", () => {
  it.each(nonEnglishLocales)("%s 含全部公共动作试跑词条和占位符", (_locale, messages: Readonly<Record<string, unknown>>) => {
    const english = Object.entries(en).filter(([key]) => isActionTrialKey(key));
    expectContainsEnglish(messages, english);
  });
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

describe("对象详情服务端词包", () => {
  it.each(nonEnglishLocales)("%s 含全部公共对象详情词条和占位符", (_locale, messages: Readonly<Record<string, unknown>>) => {
    const english = Object.entries(en).filter(([key]) => isObjectDetailKey(key));
    expectContainsEnglish(messages, english);
  });
});

describe("运维诊断服务端词包", () => {
  it.each(nonEnglishLocales)("%s 含全部公共运维诊断词条与 MQL 词条", (_locale, messages: Readonly<Record<string, unknown>>) => {
    const english = Object.entries(en).filter(([key]) => isOpsKey(key));
    expectContainsEnglish(messages, english);
    expect(mqlOpsKeys.filter((key) => !Object.hasOwn(messages, key))).toEqual([]);
    for (const key of mqlOpsKeys) {
      expect(typeof messages[key], key).toBe("string");
      expect(String(messages[key]).trim(), key).not.toBe("");
    }
  });
});

describe("表单校验与模型设置错误词包", () => {
  it.each(nonEnglishLocales)(
    "%s 覆盖全部 validation.field 与 panels.modelSettings.errors 词条和占位符",
    (_locale, messages: Readonly<Record<string, unknown>>) => {
      const english = Object.entries(en).filter(([key]) =>
        key.startsWith("validation.field.") || key.startsWith("panels.modelSettings.errors."));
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

describe("External MCP operation messages", () => {
  it.each(supportedLocales())("%s covers the owner's messages and placeholders", locale => {
    expectContainsEnglish(mcpCatalog.locales[locale], Object.entries(mcpCatalog.locales.en));
  });
});
