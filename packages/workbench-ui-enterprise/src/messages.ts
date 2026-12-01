import type { SupportedLocale } from "@ontomato/workbench-ui/i18n";
import publicEn from "@ontomato/workbench-ui/locales/en";
import baseZhCN from "./locales/base/zh-CN";
import baseJa from "./locales/base/ja";
import baseAr from "./locales/base/ar";
import baseZhTW from "./locales/base/zh-TW";
import baseFr from "./locales/base/fr";
import baseDe from "./locales/base/de";
import baseIt from "./locales/base/it";
import overlayZhCN from "./locales/zh-CN";
import overlayEn from "./locales/en";
import overlayJa from "./locales/ja";
import overlayAr from "./locales/ar";
import overlayZhTW from "./locales/zh-TW";
import overlayFr from "./locales/fr";
import overlayDe from "./locales/de";
import overlayIt from "./locales/it";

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

type Messages = { [key: string]: string | Messages };

/**
 * 企业词条 = 基础词条 + 企业独有键与企业原值（overlay 同名叶子覆盖基础值）。基础词条：en 取公共英文词包，
 * 其余七语是公共英文键的企业译文（locales/base，公共仓只维护英文）。
 */
export function mergeMessages(base: Messages, overlay: Messages): Messages {
  const merged: Messages = { ...base };
  for (const [key, value] of Object.entries(overlay)) {
    const current = merged[key];
    merged[key] =
      typeof value === "string" || typeof current !== "object"
        ? value
        : mergeMessages(current, value);
  }
  return merged;
}

export const enterpriseMessages = {
  "zh-CN": mergeMessages(baseZhCN, overlayZhCN),
  en: mergeMessages(publicEn, overlayEn),
  ja: mergeMessages(baseJa, overlayJa),
  ar: mergeMessages(baseAr, overlayAr),
  "zh-TW": mergeMessages(baseZhTW, overlayZhTW),
  fr: mergeMessages(baseFr, overlayFr),
  de: mergeMessages(baseDe, overlayDe),
  it: mergeMessages(baseIt, overlayIt),
};
