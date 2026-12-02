import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import en from "element-plus/es/locale/lang/en";
import fr from "element-plus/es/locale/lang/fr";
import { workbenchLanguageProfile, matchBrowserLocale } from "../language";
import { mergeMessages } from "../locales/merge";

function stubBrowserLanguages(languages: readonly string[], language = languages[0] ?? "") {
  vi.spyOn(navigator, "languages", "get").mockReturnValue(languages);
  vi.spyOn(navigator, "language", "get").mockReturnValue(language);
}

describe("workbench UI language profile", () => {
  beforeEach(() => {
    localStorage.clear();
    stubBrowserLanguages([]);
  });
  afterEach(() => {
    delete window.__APP_CONFIG__;
    vi.restoreAllMocks();
    vi.unstubAllEnvs();
  });

  it("resolves defaultLocale: runtime DEFAULT_LOCALE -> VITE_APP_DEFAULT_LOCALE -> en", () => {
    vi.stubEnv("VITE_APP_DEFAULT_LOCALE", "ja");
    window.__APP_CONFIG__ = { DEFAULT_LOCALE: "zh-CN" };
    expect(workbenchLanguageProfile().defaultLocale).toBe("zh-CN");
    window.__APP_CONFIG__ = { DEFAULT_LOCALE: "  " };
    expect(workbenchLanguageProfile().defaultLocale).toBe("en");
    window.__APP_CONFIG__ = { DEFAULT_LOCALE: "" };
    expect(workbenchLanguageProfile().defaultLocale).toBe("ja");
    window.__APP_CONFIG__ = { DEFAULT_LOCALE: "xx" };
    expect(workbenchLanguageProfile().defaultLocale).toBe("en");
    vi.stubEnv("VITE_APP_DEFAULT_LOCALE", "");
    delete window.__APP_CONFIG__;
    expect(workbenchLanguageProfile().defaultLocale).toBe("en");
  });

  it("matches browser language tags: exact -> zh variant -> primary subtag", () => {
    expect(matchBrowserLocale("zh-CN")).toBe("zh-CN");
    expect(matchBrowserLocale("zh-TW")).toBe("zh-TW");
    expect(matchBrowserLocale("zh-HK")).toBe("zh-TW");
    expect(matchBrowserLocale("zh-Hant")).toBe("zh-TW");
    expect(matchBrowserLocale("zh-Hant-MO")).toBe("zh-TW");
    expect(matchBrowserLocale("zh-SG")).toBe("zh-CN");
    expect(matchBrowserLocale("zh-Hans-CN")).toBe("zh-CN");
    expect(matchBrowserLocale("zh")).toBe("zh-CN");
    expect(matchBrowserLocale("en-US")).toBe("en");
    expect(matchBrowserLocale("en-GB")).toBe("en");
    expect(matchBrowserLocale("ja-JP")).toBe("ja");
    expect(matchBrowserLocale("fr-CA")).toBe("fr");
    expect(matchBrowserLocale("ko-KR")).toBeUndefined();
    expect(matchBrowserLocale("")).toBeUndefined();
  });

  it("resolves initialLocale in order: saved -> supported browser -> deployment default", () => {
    window.__APP_CONFIG__ = { DEFAULT_LOCALE: "de" };
    stubBrowserLanguages(["ko-KR", "ru-RU"]);
    expect(workbenchLanguageProfile().initialLocale).toBe("de");

    delete window.__APP_CONFIG__;
    expect(workbenchLanguageProfile().initialLocale).toBe("en");

    stubBrowserLanguages(["ko-KR", "zh-CN"]);
    expect(workbenchLanguageProfile().initialLocale).toBe("zh-CN");

    stubBrowserLanguages(["en-US"]);
    expect(workbenchLanguageProfile().initialLocale).toBe("en");

    localStorage.setItem("app-locale", "fr");
    expect(workbenchLanguageProfile().initialLocale).toBe("fr");

    localStorage.setItem("app-locale", "xx");
    stubBrowserLanguages(["ko-KR"]);
    expect(workbenchLanguageProfile().initialLocale).toBe("en");

    workbenchLanguageProfile().save?.("de");
    expect(localStorage.getItem("app-locale")).toBe("de");
  });

  it("falls back to English Element Plus locale for unknown values", () => {
    window.__APP_CONFIG__ = { DEFAULT_LOCALE: "zh-CN" };
    const language = workbenchLanguageProfile();
    expect(language.elementLocale("fr")).toBe(fr);
    expect(language.elementLocale("xx")).toBe(en);
  });

  it("enables language switcher by default unless runtime config disables it", () => {
    expect(workbenchLanguageProfile().switchEnabled).toBe(true);
    window.__APP_CONFIG__ = { LANGUAGE_SWITCH_ENABLED: false };
    expect(workbenchLanguageProfile().switchEnabled).toBe(false);
  });

  it("merges nested overlays without losing shared messages", () => {
    expect(mergeMessages({ a: { b: "1", c: "2" } }, { a: { c: "3" }, d: "4" })).toEqual({
      a: { b: "1", c: "3" },
      d: "4",
    });
  });

});
