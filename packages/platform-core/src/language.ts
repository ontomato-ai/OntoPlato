/// <reference types="vite/client" />
import zhCn from "element-plus/es/locale/lang/zh-cn";
import en from "element-plus/es/locale/lang/en";
import ja from "element-plus/es/locale/lang/ja";
import ar from "element-plus/es/locale/lang/ar";
import zhTw from "element-plus/es/locale/lang/zh-tw";
import fr from "element-plus/es/locale/lang/fr";
import de from "element-plus/es/locale/lang/de";
import it from "element-plus/es/locale/lang/it";
import type { SupportedLocale, WorkbenchLanguage } from "./i18n";
import { SUPPORTED_LOCALES, workbenchMessages } from "./messages";
export { SUPPORTED_LOCALES } from "./messages";

const STORAGE_KEY = "app-locale";

// Unknown UI locales fall back to English, matching the product default.
const elementLocales: Record<string, typeof zhCn> = {
  "zh-CN": zhCn,
  en,
  ja,
  ar,
  "zh-TW": zhTw,
  fr,
  de,
  it,
};

function normalizeLocale(value: string | undefined, fallback: SupportedLocale): SupportedLocale {
  const normalized = value?.trim();
  if (!normalized) return fallback;
  return normalized as SupportedLocale;
}

/**
 * Matches a BCP-47 browser language tag against supported locales:
 * 1) exact match (case-insensitive, e.g. zh-CN, zh-TW, en);
 * 2) Chinese variants: zh-HK / zh-MO / zh-TW / zh-Hant* -> zh-TW, remaining zh* -> zh-CN;
 * 3) primary language subtag (e.g. en-US -> en, ja-JP -> ja).
 */
export function matchBrowserLocale(tag: string | undefined): SupportedLocale | undefined {
  const normalized = tag?.trim().replace(/_/g, "-");
  if (!normalized) return undefined;
  const lower = normalized.toLowerCase();
  const exact = SUPPORTED_LOCALES.find((locale) => locale.toLowerCase() === lower);
  if (exact) return exact;
  const parts = lower.split("-").filter(Boolean);
  const primary = parts[0];
  if (!primary) return undefined;
  if (primary === "zh") {
    const isTraditional = parts.includes("hant") || parts.includes("tw") || parts.includes("hk") || parts.includes("mo");
    const candidate: SupportedLocale = isTraditional ? "zh-TW" : "zh-CN";
    return SUPPORTED_LOCALES.includes(candidate) ? candidate : undefined;
  }
  return SUPPORTED_LOCALES.find((locale) => locale.toLowerCase() === primary);
}

function browserLocale(): SupportedLocale | undefined {
  if (typeof navigator === "undefined") return undefined;
  const candidates = Array.isArray(navigator.languages) && navigator.languages.length > 0
    ? navigator.languages
    : navigator.language ? [navigator.language] : [];
  for (const candidate of candidates) {
    const matched = matchBrowserLocale(candidate);
    if (matched) return matched;
  }
  return undefined;
}

function savedLocale(): SupportedLocale | undefined {
  try {
    const saved = localStorage.getItem(STORAGE_KEY) ?? localStorage.getItem("ontology_manager_locale");
    if (saved && SUPPORTED_LOCALES.includes(saved as SupportedLocale)) {
      return saved as SupportedLocale;
    }
  } catch {
    // localStorage unavailable
  }
  return undefined;
}

function resolveInitialLocale(defaultLocale: SupportedLocale): SupportedLocale {
  return savedLocale() ?? browserLocale() ?? defaultLocale;
}

function saveLocale(locale: SupportedLocale): void {
  try {
    localStorage.setItem(STORAGE_KEY, locale);
  } catch {
    // localStorage unavailable
  }
}

/**
 * Workbench UI language profile:
 * - Deployment default: runtime DEFAULT_LOCALE -> build-time VITE_APP_DEFAULT_LOCALE -> "en" (unsupported falls back to "en").
 * - Startup locale: saved choice -> supported browser language -> deployment default.
 * - Language switcher is enabled by default unless explicitly disabled by runtime config.
 */
type LanguageRuntimeWindow = Window & {
  __APP_CONFIG__?: {
    DEFAULT_LOCALE?: string;
    LANGUAGE_SWITCH_ENABLED?: boolean;
  };
};

export function workbenchLanguageProfile(): WorkbenchLanguage {
  const runtime = (window as LanguageRuntimeWindow).__APP_CONFIG__;
  const appDefault = normalizeLocale(
    runtime?.DEFAULT_LOCALE || import.meta.env.VITE_APP_DEFAULT_LOCALE,
    "en"
  );
  const defaultLocale = SUPPORTED_LOCALES.includes(appDefault) ? appDefault : "en";
  return {
    supported: SUPPORTED_LOCALES,
    defaultLocale,
    initialLocale: resolveInitialLocale(defaultLocale),
    switchEnabled: runtime?.LANGUAGE_SWITCH_ENABLED ?? true,
    save: saveLocale,
    storedChange: (event) => event.key === STORAGE_KEY ? resolveInitialLocale(defaultLocale) : undefined,
    messages: workbenchMessages,
    elementLocale: (locale) => elementLocales[locale] || en,
  };
}
