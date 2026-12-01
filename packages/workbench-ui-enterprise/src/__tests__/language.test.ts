import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import fr from "element-plus/es/locale/lang/fr";
import zhCn from "element-plus/es/locale/lang/zh-cn";
import { enterpriseLanguage, mergeMessages } from "../language";

describe("企业语言档", () => {
  beforeEach(() => localStorage.clear());
  afterEach(() => {
    delete window.__APP_CONFIG__;
    vi.unstubAllEnvs();
  });

  it("默认语言：运行配置 → VITE_APP_DEFAULT_LOCALE → zh-CN，不受支持时 zh-CN", () => {
    vi.stubEnv("VITE_APP_DEFAULT_LOCALE", "ja");
    window.__APP_CONFIG__ = { DEFAULT_LOCALE: "en" };
    expect(enterpriseLanguage().defaultLocale).toBe("en");
    // 原 config/app：先取 runtime || VITE 的第一个非空字符串再 trim；只有空白的运行配置被选中后为空，回到 zh-CN。
    window.__APP_CONFIG__ = { DEFAULT_LOCALE: "  " };
    expect(enterpriseLanguage().defaultLocale).toBe("zh-CN");
    window.__APP_CONFIG__ = { DEFAULT_LOCALE: "" };
    expect(enterpriseLanguage().defaultLocale).toBe("ja");
    window.__APP_CONFIG__ = { DEFAULT_LOCALE: "xx" };
    expect(enterpriseLanguage().defaultLocale).toBe("zh-CN");
    vi.stubEnv("VITE_APP_DEFAULT_LOCALE", "");
    delete window.__APP_CONFIG__;
    expect(enterpriseLanguage().defaultLocale).toBe("zh-CN");
  });

  it("启动语言取已保存且受支持的 app-locale，否则默认语言；选择写回 app-locale", () => {
    localStorage.setItem("app-locale", "fr");
    expect(enterpriseLanguage().initialLocale).toBe("fr");
    localStorage.setItem("app-locale", "xx");
    expect(enterpriseLanguage().initialLocale).toBe("zh-CN");
    enterpriseLanguage().save?.("de");
    expect(localStorage.getItem("app-locale")).toBe("de");
  });

  it("组件语言按原映射，未知值仍用 zh-cn，与默认语言无关", () => {
    window.__APP_CONFIG__ = { DEFAULT_LOCALE: "en" };
    const language = enterpriseLanguage();
    expect(language.elementLocale("fr")).toBe(fr);
    expect(language.elementLocale("xx")).toBe(zhCn);
  });

  it("语言切换默认显示，运行配置可显式关闭", () => {
    expect(enterpriseLanguage().switchEnabled).toBe(true);
    window.__APP_CONFIG__ = { LANGUAGE_SWITCH_ENABLED: false };
    expect(enterpriseLanguage().switchEnabled).toBe(false);
  });

  it("merges nested overlays without losing shared messages", () => {
    expect(mergeMessages({ a: { b: "1", c: "2" } }, { a: { c: "3" }, d: "4" })).toEqual({
      a: { b: "1", c: "3" },
      d: "4",
    });
  });

});
