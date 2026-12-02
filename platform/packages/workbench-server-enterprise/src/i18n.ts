import { scheduledTaskPanelMessages, scheduledTaskPanelText } from "@enterprise/brand-enterprise/scheduled-task-panel-text";
import { configureI18n, type Locale, type LocalePack } from "@ontomato/workbench-server/i18n/index";
import { zhCN, zhCNLocaleMeta } from "./locales/zh-CN";
import { en, enLocaleMeta } from "@ontomato/workbench-server/i18n/locales/en";
import { appTextEn } from "@ontomato/workbench-server/i18n/app-text-en";
import { ja, jaLocaleMeta } from "./locales/ja";
import { ar, arLocaleMeta } from "./locales/ar";
import { zhTW, zhTWLocaleMeta } from "./locales/zh-TW";
import { fr, frLocaleMeta } from "./locales/fr";
import { de, deLocaleMeta } from "./locales/de";
import { it, itLocaleMeta } from "./locales/it";
import { appTextZhCN } from "./locales/app-text-zh-CN";

const LOCALES: Locale[] = ["zh-CN", "en", "ja", "ar", "zh-TW", "fr", "de", "it"];

const packs: Record<Locale, LocalePack> = {
  "zh-CN": {
    messages: {
      ...zhCN,
      ...appTextZhCN,
      ...scheduledTaskPanelMessages(scheduledTaskPanelText["zh-CN"]),
      "auth.error.required": "未授权访问，缺少有效令牌",
      "auth.error.invalid": "登录凭据无效或已过期",
      "auth.error.upstreamUnavailable": "身份验证服务暂不可用",
    },
    ...zhCNLocaleMeta,
  },
  en: {
    messages: {
      ...en,
      ...appTextEn,
      "auth.error.required": "Unauthorized: missing valid token",
      "auth.error.invalid": "Invalid or expired credentials",
      "auth.error.upstreamUnavailable": "Authentication service temporarily unavailable",
      "panels.ops.dsl.mqlStatement": "MQL Statement",
      "panels.ops.dsl.noMql": "No MQL",
      "panels.simplePages.analysisMcpAuth": "Connect with a platform API key to discover agents, start tasks and retrieve results.",
      "panels.simplePages.opsMcpAuth": "Callers need an API key or a login token, plus permission to use the operations diagnosis agent. Call send with a message to start a session; pass the returned sessionId to continue it, and call send with only the sessionId to fetch the result of a run that is still in progress.",
    },
    ...enLocaleMeta,
  },
  ja: {
    messages: { ...ja, ...scheduledTaskPanelMessages(scheduledTaskPanelText["ja"]) },
    ...jaLocaleMeta,
  },
  ar: {
    messages: { ...ar, ...scheduledTaskPanelMessages(scheduledTaskPanelText["ar"]) },
    ...arLocaleMeta,
  },
  "zh-TW": {
    messages: { ...zhTW, ...scheduledTaskPanelMessages(scheduledTaskPanelText["zh-TW"]) },
    ...zhTWLocaleMeta,
  },
  fr: {
    messages: { ...fr, ...scheduledTaskPanelMessages(scheduledTaskPanelText["fr"]) },
    ...frLocaleMeta,
  },
  de: {
    messages: { ...de, ...scheduledTaskPanelMessages(scheduledTaskPanelText["de"]) },
    ...deLocaleMeta,
  },
  it: {
    messages: { ...it, ...scheduledTaskPanelMessages(scheduledTaskPanelText["it"]) },
    ...itLocaleMeta,
  },
};

export function configuredDefaultLocale(): Locale {
  const requested = process.env.APP_DEFAULT_LOCALE || process.env.VITE_APP_DEFAULT_LOCALE;
  const normalized = requested?.trim();
  return LOCALES.includes(normalized as Locale) ? (normalized as Locale) : "en";
}

export function configureEnterpriseI18n(): void {
  const defaultLocale = configuredDefaultLocale();
  configureI18n({
    defaultLocale,
    packs,
    languageSwitchEnabled: true,
    appTextLocale: defaultLocale === "zh-CN" ? "zh-CN" : "en",
  });
}
