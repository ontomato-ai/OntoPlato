import {
  englishMessages,
  type ManagerMessages,
  type SharedMessages,
} from "@ontomato/ontology-manager/i18n";
import { assetSubtitles } from "./locales/asset-subtitles";
import ontologyZhCN from "./locales/ontology-zh-CN";
import { objectViewMessages } from "./locales/object-views";
import {productMessages} from './locales/products';
import sharedZhCN from "./locales/shared-zh-CN";
import sharedJa from "./locales/shared-ja";
import sharedAr from "./locales/shared-ar";
import sharedZhTW from "./locales/shared-zh-TW";
import sharedFr from "./locales/shared-fr";
import sharedDe from "./locales/shared-de";
import sharedIt from "./locales/shared-it";

type PartialShared = { readonly [Group in keyof SharedMessages]: Partial<SharedMessages[Group]> };

/** 原 sharedText 规则：其他语种所缺的共用词条取 zh-CN（Manager 构建的默认语言）。 */
function withZhCNFallback(shared: PartialShared): SharedMessages {
  return {
    admin: { ...sharedZhCN.admin, ...shared.admin },
    common: { ...sharedZhCN.common, ...shared.common },
    dataBrowser: { ...sharedZhCN.dataBrowser, ...shared.dataBrowser },
    hotData: { ...sharedZhCN.hotData, ...shared.hotData },
    nav: { ...sharedZhCN.nav, ...shared.nav },
  };
}

/** 其他语种未翻译的 Manager 词条沿用英文。 */
function otherLocale(shared: PartialShared, locale: keyof typeof assetSubtitles): ManagerMessages {
  return { ontology: { ...englishMessages.ontology, ...objectViewMessages[locale], ...productMessages[locale], ...assetSubtitles[locale] }, shared: withZhCNFallback(shared) };
}

/**
 * 企业八语的 Manager 词条：自有词条原有中英两种，共用词条八语；键即页面接受的语言。Element Plus 语言包随平台词包
 * （platform-admin-enterprise 的 enterpriseLocales）给出，一页只有一份。未知语言在页面已落回默认 zh-CN。
 */
export const enterpriseMessages: Readonly<Record<string, ManagerMessages>> = {
  "zh-CN": { ontology: { ...englishMessages.ontology, ...ontologyZhCN, ...objectViewMessages["zh-CN"], ...productMessages['zh-CN'], ...assetSubtitles['zh-CN'] }, shared: sharedZhCN },
  en: englishMessages,
  ja: otherLocale(sharedJa, "ja"),
  ar: otherLocale(sharedAr, "ar"),
  "zh-TW": otherLocale(sharedZhTW, "zh-TW"),
  fr: otherLocale(sharedFr, "fr"),
  de: otherLocale(sharedDe, "de"),
  it: otherLocale(sharedIt, "it"),
};
