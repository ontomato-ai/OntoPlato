import { scheduledTaskPanelMessages, scheduledTaskPanelText } from "@ontomato/contracts/platform-schedule-text";
import { appBuilderEn, appBuilderZhCN } from "./locales/app-builder";
import { appTextEn } from "./app-text-en";
import { appTextZhCN } from "./app-text-zh-CN";
import { ar, arLocaleMeta } from "./locales/ar";
import { de, deLocaleMeta } from "./locales/de";
import { en, enLocaleMeta } from "./locales/en";
import { fr, frLocaleMeta } from "./locales/fr";
import { it, itLocaleMeta } from "./locales/it";
import { ja, jaLocaleMeta } from "./locales/ja";
import { zhCN, zhCNLocaleMeta } from "./locales/zh-CN";
import { zhTW, zhTWLocaleMeta } from "./locales/zh-TW";
import { createLogger } from "../logging/logger";

export type Locale = "zh-CN" | "en" | "ja" | "ar" | "zh-TW" | "fr" | "de" | "it";

export type TranslationValue = string | ((params?: Record<string, any>) => string);

export interface TranslationMessages {
  [key: string]: TranslationValue;
}

export interface LocalePack {
  messages: TranslationMessages;
  languageName: string;
  outputInstruction: string;
  conclusionPrefix: string;
}

const LOCALES: readonly Locale[] = ["zh-CN", "en", "ja", "ar", "zh-TW", "fr", "de", "it"];

const packs = new Map<Locale, LocalePack>([
  [
    "zh-CN",
    {
      messages: {
        ...zhCN,
        ...appTextZhCN,
        ...scheduledTaskPanelMessages(scheduledTaskPanelText["zh-CN"]),
      },
      ...zhCNLocaleMeta,
    },
  ],
  [
    "en",
    {
      messages: {
        ...en,
        ...appTextEn,
      },
      ...enLocaleMeta,
    },
  ],
  [
    "ja",
    {
      messages: { ...ja, ...scheduledTaskPanelMessages(scheduledTaskPanelText["ja"]) },
      ...jaLocaleMeta,
    },
  ],
  [
    "ar",
    {
      messages: { ...ar, ...scheduledTaskPanelMessages(scheduledTaskPanelText["ar"]) },
      ...arLocaleMeta,
    },
  ],
  [
    "zh-TW",
    {
      messages: { ...zhTW, ...scheduledTaskPanelMessages(scheduledTaskPanelText["zh-TW"]) },
      ...zhTWLocaleMeta,
    },
  ],
  [
    "fr",
    {
      messages: { ...fr, ...scheduledTaskPanelMessages(scheduledTaskPanelText["fr"]) },
      ...frLocaleMeta,
    },
  ],
  [
    "de",
    {
      messages: { ...de, ...scheduledTaskPanelMessages(scheduledTaskPanelText["de"]) },
      ...deLocaleMeta,
    },
  ],
  [
    "it",
    {
      messages: { ...it, ...scheduledTaskPanelMessages(scheduledTaskPanelText["it"]) },
      ...itLocaleMeta,
    },
  ],
]);

let currentLocale: Locale | undefined;

export function supportedLocales(): Locale[] {
  return [...LOCALES];
}

export function getDefaultLocale(): Locale {
  const requested = process.env.APP_DEFAULT_LOCALE || process.env.VITE_APP_DEFAULT_LOCALE;
  const normalized = requested?.trim();
  return LOCALES.includes(normalized as Locale) ? (normalized as Locale) : "en";
}

function appTextLocale(): Locale {
  return getDefaultLocale() === "zh-CN" ? "zh-CN" : "en";
}

/** Only supported locales are accepted; exact match first, then primary/script match (zh-HK/zh-Hant -> zh-TW, other zh-* -> zh-CN, en-US -> en), otherwise fall back to the deployment default locale. */
export function resolveLocale(locale: string | undefined): Locale {
  const defaultLocale = getDefaultLocale();
  const trimmed = locale?.trim().replace(/_/g, "-");
  if (!trimmed) return defaultLocale;
  if (packs.has(trimmed as Locale)) return trimmed as Locale;
  const lower = trimmed.toLowerCase();
  for (const supported of packs.keys()) {
    if (supported.toLowerCase() === lower) return supported;
  }
  const parts = lower.split("-").filter(Boolean);
  const primary = parts[0];
  if (primary === "zh") {
    const isTraditional = parts.includes("hant") || parts.includes("tw") || parts.includes("hk") || parts.includes("mo");
    const candidate: Locale = isTraditional ? "zh-TW" : "zh-CN";
    if (packs.has(candidate)) return candidate;
  } else if (primary && packs.has(primary as Locale)) {
    return primary as Locale;
  }
  return defaultLocale;
}

export function setLocale(locale: Locale): void {
  currentLocale = resolveLocale(locale);
}

export function resetLocale(): void {
  currentLocale = undefined;
}

export function getLocale(): Locale {
  return currentLocale ?? getDefaultLocale();
}

export function getLanguageName(locale?: string): string {
  const target = locale ? resolveLocale(locale) : getLocale();
  return packs.get(target)?.languageName || packs.get(getDefaultLocale())?.languageName || target;
}

export function getOutputLanguageInstruction(locale?: string): string {
  const target = locale ? resolveLocale(locale) : getLocale();
  return packs.get(target)?.outputInstruction || packs.get(getDefaultLocale())?.outputInstruction || target;
}

export function getConclusionPrefix(locale?: string): string {
  const target = locale ? resolveLocale(locale) : getLocale();
  return packs.get(target)?.conclusionPrefix || packs.get(getDefaultLocale())?.conclusionPrefix || target;
}

function translate(locale: Locale, key: string, params?: Record<string, any>): string {
  const message = packs.get(locale)?.messages[key]
    || packs.get(getDefaultLocale())?.messages[key]
    || packs.get(appTextLocale())?.messages[key]
    || (locale === "zh-CN" ? appBuilderZhCN : appBuilderEn)[key];
  if (!message) {
    createLogger("i18n").warn(`Missing translation key: ${key}`);
    return key;
  }
  if (typeof message === "function") return message(params);
  if (!params) return message;
  return message.replace(/\{(\w+)\}/g, (_, paramKey) => {
    return params[paramKey] !== undefined ? String(params[paramKey]) : `{${paramKey}}`;
  });
}

export function t(key: string, params?: Record<string, any>): string {
  return translate(getLocale(), key, params);
}

/** Fixed app text. Follows deployment default locale (zh-CN or en), independent of per-request setLocale. */
export function tApp(key: string, params?: Record<string, any>): string {
  return translate(appTextLocale(), key, params);
}

export function tForLocale(
  locale: string | undefined,
  key: string,
  params?: Record<string, any>
): string {
  return translate(locale ? resolveLocale(locale) : getLocale(), key, params);
}
