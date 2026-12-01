import zhCn from "element-plus/es/locale/lang/zh-cn";
import en from "element-plus/es/locale/lang/en";
import ja from "element-plus/es/locale/lang/ja";
import ar from "element-plus/es/locale/lang/ar";
import zhTw from "element-plus/es/locale/lang/zh-tw";
import fr from "element-plus/es/locale/lang/fr";
import de from "element-plus/es/locale/lang/de";
import it from "element-plus/es/locale/lang/it";
import type { SupportedLocale, WorkbenchLanguage } from "@ontomato/workbench-ui";
import { SUPPORTED_LOCALES, enterpriseMessages } from "./messages";
export { SUPPORTED_LOCALES, mergeMessages } from "./messages";

const STORAGE_KEY = "app-locale";

// 原 App.vue 的 elLocaleMap：未知值用 zh-cn，与默认语言无关。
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

// 原 config/app.ts：对 runtime || VITE 选中的第一个非空字符串 trim，trim 后为空用 fallback。
function normalizeLocale(value: string | undefined, fallback: SupportedLocale): SupportedLocale {
  const normalized = value?.trim();
  if (!normalized) return fallback;
  return normalized as SupportedLocale;
}

function savedLocale(fallback: SupportedLocale): SupportedLocale {
  try {
    const saved = localStorage.getItem(STORAGE_KEY) ?? localStorage.getItem("ontology_manager_locale");
    if (saved && SUPPORTED_LOCALES.includes(saved as SupportedLocale)) {
      return saved as SupportedLocale;
    }
  } catch {
    // localStorage unavailable
  }
  return fallback;
}

function saveLocale(locale: SupportedLocale): void {
  try {
    localStorage.setItem(STORAGE_KEY, locale);
  } catch {
    // localStorage unavailable
  }
}

/**
 * 企业语言档（原 config/app.ts + i18n/index.ts 的企业分支）：默认语言取运行配置 DEFAULT_LOCALE →
 * 构建期 VITE_APP_DEFAULT_LOCALE（取第一个非空字符串，trim 后为空则 zh-CN）→ zh-CN，不受支持时回到 zh-CN；启动语言取已保存且受支持的 app-locale，
 * 否则默认语言；语言切换默认显示，运行配置可显式关闭。
 */
export function enterpriseLanguage(): WorkbenchLanguage {
  const runtime = window.__APP_CONFIG__;
  const appDefault = normalizeLocale(
    runtime?.DEFAULT_LOCALE || import.meta.env.VITE_APP_DEFAULT_LOCALE,
    "zh-CN"
  );
  const defaultLocale = SUPPORTED_LOCALES.includes(appDefault) ? appDefault : "zh-CN";
  return {
    supported: SUPPORTED_LOCALES,
    defaultLocale,
    initialLocale: savedLocale(defaultLocale),
    switchEnabled: runtime?.LANGUAGE_SWITCH_ENABLED ?? true,
    save: saveLocale,
    storedChange: (event) => event.key === STORAGE_KEY ? savedLocale(defaultLocale) : undefined,
    messages: enterpriseMessages,
    elementLocale: (locale) => elementLocales[locale] || zhCn,
  };
}
