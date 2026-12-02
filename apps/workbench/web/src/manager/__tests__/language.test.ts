import { describe, expect, it } from "vitest";
import { createI18n } from "vue-i18n";
import { englishMessages, managerMessageTree } from "@ontomato/ontology-manager/i18n";
import { serviceLocales } from "@ontomato/platform-web";
import { enterpriseLocales } from "@enterprise/platform-admin-enterprise";
import { enterpriseMessages } from "../language";
import { enterpriseProfile } from "../profile";

/** Every leaf of a message tree with its dotted key. */
function leaves(tree: object, prefix = ""): [string, string][] {
  return Object.entries(tree).flatMap(([key, value]) =>
    typeof value === "string" ? [[`${prefix}${key}`, value] as [string, string]] : leaves(value, `${prefix}${key}.`)
  );
}

// 迁自公共 packages/ontology-manager 的回退用例：企业装配的八语词条沿用原规则。
describe("企业 Manager 词条沿用原回退规则", () => {
  it("renders saved workspace defaults in Chinese and falls back for untranslated product text", () => {
    const i18n = createI18n({ legacy: false, locale: "zh-CN", messages: { "zh-CN": managerMessageTree(enterpriseMessages["zh-CN"]) } as never });
    const { t } = i18n.global as unknown as { t: (key: string) => string };
    expect(t("ontology.productDefaultHomeName")).toBe("个人工作台");
    expect(t("ontology.productDefaultContinueWork")).toBe("继续工作");
    expect(t("ontology.productOpenApplication")).not.toBe("ontology.productOpenApplication");
  });
  it("translates product asset management labels in simplified Chinese", () => {
    const keys = Object.keys(englishMessages.ontology).filter(key => key.startsWith('product'));
    const missing = keys.filter(key => enterpriseMessages['zh-CN'].ontology[key as keyof typeof englishMessages.ontology] === englishMessages.ontology[key as keyof typeof englishMessages.ontology]);
    expect(missing).toEqual([]);
    for (const key of keys as Array<keyof typeof englishMessages.ontology>) {
      const params = (text: string) => [...text.matchAll(/\{(\w+)\}/g)].map(match => match[1]).sort();
      expect(params(enterpriseMessages['zh-CN'].ontology[key]), key).toEqual(params(englishMessages.ontology[key]));
    }
  });
  it("instance graph messages are complete in Chinese", () => {
    const chinese = enterpriseMessages["zh-CN"];
    const keys = Object.keys(englishMessages.ontology).filter((key) => key.startsWith("instanceGraph") || key === "searchInstanceNodes");
    const untranslated = keys.filter((key) => {
      const messageKey = key as keyof typeof englishMessages.ontology;
      return !chinese.ontology[messageKey] || chinese.ontology[messageKey] === englishMessages.ontology[messageKey];
    });

    expect(untranslated).toEqual([]);
  });

  it("没有本地译文的自有词条取英文", () => {
    // zh-CN 有自己的译文；ja 没有，取英文。
    expect(enterpriseMessages["zh-CN"].ontology.backToGraph).not.toBe(englishMessages.ontology.backToGraph);
    expect(enterpriseMessages.ja.ontology.backToGraph).toBe(enterpriseMessages.en.ontology.backToGraph);
  });

  it("流程说明在八个语言包中均有本地文案", () => {
    const descriptions = Object.values(enterpriseMessages).map(({ ontology }) => ontology.workflowDesc);
    expect(descriptions.every((description) => description.trim().length > 0)).toBe(true);
    expect(new Set(descriptions).size).toBe(8);
  });

  it("falls back to English for missing shared keys in other locales", () => {
    expect(enterpriseMessages.en).toBe(englishMessages);
    const ja = enterpriseMessages.ja;
    expect(ja.shared.nav.dataBrowser).not.toBe(englishMessages.shared.nav.dataBrowser);
    expect(ja.shared.nav.triggerManagement).toBe(englishMessages.shared.nav.triggerManagement);
  });
});

describe("页面唯一的 vue-i18n 词树（平台词条 + Manager 词条）", () => {
  const locales = serviceLocales(enterpriseProfile, enterpriseLocales);

  it("八语都有，Element Plus 语言包取平台词包的那一份", () => {
    expect(Object.keys(locales).sort()).toEqual(Object.keys(enterpriseLocales).sort());
    for (const [locale, { element }] of Object.entries(locales)) expect(element).toBe(enterpriseLocales[locale].element);
  });

  it("平台词条与 Manager 共用词条同键时值相同，合并不会悄悄改掉任何一边", () => {
    for (const locale of Object.keys(locales)) {
      const platform = new Map(leaves(enterpriseLocales[locale].messages));
      const conflicts = leaves(managerMessageTree(enterpriseMessages[locale]))
        .filter(([key, value]) => platform.has(key) && platform.get(key) !== value)
        .map(([key]) => `${locale}:${key}`);
      expect(conflicts).toEqual([]);
    }
  });

  it("每条词条经 vue-i18n 原样输出（含参数），没有误触链接、复数或转义语法", () => {
    for (const [locale, { messages }] of Object.entries(locales)) {
      const i18n = createI18n({ legacy: false, locale, messages: { [locale]: messages } as never });
      const { t } = i18n.global as unknown as { t: (key: string, params: Record<string, string>) => string };
      for (const [key, text] of leaves(messages)) {
        const params = Object.fromEntries([...text.matchAll(/\{(\w+)\}/g)].map(([, name]) => [name, `<${name}>`]));
        const expected = Object.entries(params).reduce((result, [name, value]) => result.split(`{${name}}`).join(value), text);
        expect(t(key, params), `${locale}:${key}`).toBe(expected);
      }
    }
  });

  it("公共英文里的每一条 Manager 词条，企业版每个语种都有", () => {
    /*
     * 守的是什么：公共包新增 Manager 词条后，企业版若一个语种都没翻，界面上直接显示原始键（知识治理栏的
     * `governance.text.feedback`，2026-11-06 的 128 截图）。企业各语种之间比对查不出这种缺，因为大家都缺；
     * 只有拿公共英文的键逐语种对，缺的那一条才会露出来。页面词树的另两部分已各有这道检查：平台词条见
     * platform-admin-enterprise 的 locales.test.ts，工作台词条见 workbench-ui-enterprise 的 locale-key-parity.test.ts
     * （en 取公共英文，与 zh-CN 比对时多出的键同样会报出来）。
     */
    const publicKeys = leaves(managerMessageTree(englishMessages)).map(([key]) => key);
    for (const [locale, messages] of Object.entries(enterpriseMessages)) {
      if (locale === "en") continue;
      const own = new Set(leaves(managerMessageTree(messages)).map(([key]) => key));
      const missing = publicKeys.filter((key) => !own.has(key));
      expect(missing, `${locale}: 缺 ${missing.length} 条公共词条`).toEqual([]);
    }
  });
});
