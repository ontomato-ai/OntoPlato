import { configureEnterpriseI18n } from "@enterprise/workbench-server/i18n";
import { appTextZhCN } from "@enterprise/workbench-server/locales/app-text-zh-CN";
import { appTextEn } from "@ontomato/workbench-server/i18n/app-text-en";
import { getDefaultLocale, resolveLocale, setLocale, t, tApp } from "@ontomato/workbench-server/i18n/index";
import { en } from "@ontomato/workbench-server/i18n/locales/en";
import { afterEach, expect, it, vi } from "vitest";

afterEach(() => { vi.unstubAllEnvs(); configureEnterpriseI18n(); });

it("defaults deployment locale and app text to English when APP_DEFAULT_LOCALE is unset", () => {
  vi.stubEnv("APP_DEFAULT_LOCALE", "");
  vi.stubEnv("VITE_APP_DEFAULT_LOCALE", "");
  configureEnterpriseI18n();
  expect(getDefaultLocale()).toBe("en");
  expect(tApp("summary.chain.standard")).toBe(appTextEn["summary.chain.standard"]);
  expect(tApp("foundation.validation.body")).toBe(appTextEn["foundation.validation.body"]);
  expect(t("query.status.completed")).toBe(en["query.status.completed"]);
  expect(resolveLocale(undefined)).toBe("en");
  expect(resolveLocale("ko-KR")).toBe("en");
});

it("follows APP_DEFAULT_LOCALE for both defaultLocale and appTextLocale", () => {
  vi.stubEnv("APP_DEFAULT_LOCALE", "zh-CN");
  configureEnterpriseI18n();
  expect(getDefaultLocale()).toBe("zh-CN");
  for (const locale of ["en", "ja"] as const) {
    setLocale(locale);
    expect(tApp("summary.chain.standard")).toBe(appTextZhCN["summary.chain.standard"]);
  }
  expect(resolveLocale(undefined)).toBe("zh-CN");
  expect(resolveLocale("en-US")).toBe("en");
  expect(resolveLocale("ja-JP")).toBe("ja");
  expect(resolveLocale("zh-HK")).toBe("zh-TW");
  expect(resolveLocale("zh-Hant")).toBe("zh-TW");
  expect(resolveLocale("zh-SG")).toBe("zh-CN");

  vi.stubEnv("APP_DEFAULT_LOCALE", "ja");
  configureEnterpriseI18n();
  expect(getDefaultLocale()).toBe("ja");
  expect(tApp("summary.chain.standard")).toBe(appTextEn["summary.chain.standard"]);
});

it("provides enterprise edition text for every shared app-text key", () => {
  const placeholders = (message: string) => (message.match(/\{\w+\}/g) ?? []).sort();
  const entries = Object.entries(appTextEn);
  expect(entries.map(([key]) => key).filter((key) => !Object.hasOwn(appTextZhCN, key))).toEqual([]);
  for (const [key, value] of entries) {
    const translation = (appTextZhCN as Record<string, unknown>)[key];
    expect(typeof translation, key).toBe("string");
    expect(String(translation).trim(), key).not.toBe("");
    expect(placeholders(String(translation)), key).toEqual(placeholders(value));
  }
});
