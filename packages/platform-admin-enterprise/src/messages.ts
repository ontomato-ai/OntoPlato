import zhCn from "element-plus/es/locale/lang/zh-cn";
import enElement from "element-plus/es/locale/lang/en";
import jaElement from "element-plus/es/locale/lang/ja";
import arElement from "element-plus/es/locale/lang/ar";
import zhTw from "element-plus/es/locale/lang/zh-tw";
import frElement from "element-plus/es/locale/lang/fr";
import deElement from "element-plus/es/locale/lang/de";
import itElement from "element-plus/es/locale/lang/it";
import { mergeMessages, type PlatformLocale } from "@ontomato/platform-admin";
import publicEn from "@ontomato/platform-admin/locales/en";
import baseZhCN from "./locales/base/zh-CN";
import baseJa from "./locales/base/ja";
import baseAr from "./locales/base/ar";
import baseZhTW from "./locales/base/zh-TW";
import baseFr from "./locales/base/fr";
import baseDe from "./locales/base/de";
import baseIt from "./locales/base/it";
import zhCN from "./locales/zh-CN";
import en from "./locales/en";
import ja from "./locales/ja";
import ar from "./locales/ar";
import zhTW from "./locales/zh-TW";
import fr from "./locales/fr";
import de from "./locales/de";
import it from "./locales/it";

/**
 * 企业平台八语词包 = 公共平台词条（en 取公共英文词包，其余七语是公共键的企业译文 locales/base）+ 企业页面
 * 自己的词条（locales/<语言>）。键即本体服务页接受的语言；Manager 词条由应用再合进同一棵树。
 */
export const enterpriseLocales: Readonly<Record<string, PlatformLocale>> = {
  "zh-CN": { messages: mergeMessages(baseZhCN, zhCN), element: zhCn },
  en: { messages: mergeMessages(publicEn, en), element: enElement },
  ja: { messages: mergeMessages(baseJa, ja), element: jaElement },
  ar: { messages: mergeMessages(baseAr, ar), element: arElement },
  "zh-TW": { messages: mergeMessages(baseZhTW, zhTW), element: zhTw },
  fr: { messages: mergeMessages(baseFr, fr), element: frElement },
  de: { messages: mergeMessages(baseDe, de), element: deElement },
  it: { messages: mergeMessages(baseIt, it), element: itElement },
};
