import type { SupportedLocale } from "./i18n";
import zhCN from "./locales/zh-CN";
import en from "./locales/en";
import ja from "./locales/ja";
import ar from "./locales/ar";
import zhTW from "./locales/zh-TW";
import fr from "./locales/fr";
import de from "./locales/de";
import it from "./locales/it";

export const SUPPORTED_LOCALES: readonly SupportedLocale[] = [
  "zh-CN",
  "en",
  "ja",
  "ar",
  "zh-TW",
  "fr",
  "de",
  "it",
];

/** The workbench message tree in every supported UI locale. */
export const workbenchMessages = {
  "zh-CN": zhCN,
  en,
  ja,
  ar,
  "zh-TW": zhTW,
  fr,
  de,
  it,
};
