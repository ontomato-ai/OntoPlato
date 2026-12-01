import { configureEnterpriseI18n } from "@enterprise/workbench-server/i18n";
import { appTextZhCN } from "@enterprise/workbench-server/locales/app-text-zh-CN";
import { appTextEn } from "@ontomato/workbench-server/i18n/app-text-en";
import { getDefaultLocale, setLocale, t, tApp } from "@ontomato/workbench-server/i18n/index";
import { en } from "@ontomato/workbench-server/i18n/locales/en";
import { afterEach, expect, it, vi } from "vitest";

afterEach(() => { vi.unstubAllEnvs(); configureEnterpriseI18n(); });

it("keeps edition text independent of the request and default language", () => {
  vi.stubEnv("APP_DEFAULT_LOCALE", "en");
  configureEnterpriseI18n();
  expect(getDefaultLocale()).toBe("en");
  for (const locale of ["en", "ja"] as const) {
    setLocale(locale);
    expect(tApp("summary.chain.standard")).toBe(appTextZhCN["summary.chain.standard"]);
  }
  setLocale("en");
  expect(t("query.status.completed")).toBe(en["query.status.completed"]);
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
