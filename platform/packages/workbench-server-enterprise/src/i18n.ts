import { scheduledTaskPanelMessages, scheduledTaskPanelText } from "@enterprise/brand-enterprise/scheduled-task-panel-text";
import { configureI18n, type Locale, type LocalePack } from "@ontomato/workbench-server/i18n/index";
import { zhCN, zhCNLocaleMeta } from "./locales/zh-CN";
import { en, enLocaleMeta } from "@ontomato/workbench-server/i18n/locales/en";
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
    messages: { ...zhCN, ...appTextZhCN, ...scheduledTaskPanelMessages(scheduledTaskPanelText["zh-CN"]) },
    ...zhCNLocaleMeta,
  },
  en: {
    messages: {
      ...en,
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

function configuredDefaultLocale(): Locale {
  const requested = process.env.APP_DEFAULT_LOCALE || process.env.VITE_APP_DEFAULT_LOCALE;
  const normalized = requested?.trim();
  return LOCALES.includes(normalized as Locale) ? (normalized as Locale) : "zh-CN";
}

export function configureEnterpriseI18n(): void {
  configureI18n({
    defaultLocale: configuredDefaultLocale(),
    packs,
    languageSwitchEnabled: true,
    appTextLocale: "zh-CN",
  });
}
