import zhCnElement from "element-plus/es/locale/lang/zh-cn";
import enElement from "element-plus/es/locale/lang/en";
import jaElement from "element-plus/es/locale/lang/ja";
import arElement from "element-plus/es/locale/lang/ar";
import zhTwElement from "element-plus/es/locale/lang/zh-tw";
import frElement from "element-plus/es/locale/lang/fr";
import deElement from "element-plus/es/locale/lang/de";
import itElement from "element-plus/es/locale/lang/it";
import { mergeMessages, type PlatformLocale } from "./i18n";
import sharedZhCN from "./locales/shared/zh-CN";
import sharedEn from "./locales/shared/en";
import sharedJa from "./locales/shared/ja";
import sharedAr from "./locales/shared/ar";
import sharedZhTW from "./locales/shared/zh-TW";
import sharedFr from "./locales/shared/fr";
import sharedDe from "./locales/shared/de";
import sharedIt from "./locales/shared/it";
import zhCN from "./locales/zh-CN";
import en from "./locales/en";
import ja from "./locales/ja";
import ar from "./locales/ar";
import zhTW from "./locales/zh-TW";
import fr from "./locales/fr";
import de from "./locales/de";
import it from "./locales/it";

/**
 * Platform administration messages in the eight product locales: shared platform page messages plus the sign-in,
 * super-admin and permission administration messages. Manager messages are merged into the same tree by the host.
 */
export const platformLocales: Readonly<Record<string, PlatformLocale>> = {
  "zh-CN": { messages: mergeMessages(sharedZhCN, zhCN), element: zhCnElement },
  en: { messages: mergeMessages(sharedEn, en), element: enElement },
  ja: { messages: mergeMessages(sharedJa, ja), element: jaElement },
  ar: { messages: mergeMessages(sharedAr, ar), element: arElement },
  "zh-TW": { messages: mergeMessages(sharedZhTW, zhTW), element: zhTwElement },
  fr: { messages: mergeMessages(sharedFr, fr), element: frElement },
  de: { messages: mergeMessages(sharedDe, de), element: deElement },
  it: { messages: mergeMessages(sharedIt, it), element: itElement },
};
