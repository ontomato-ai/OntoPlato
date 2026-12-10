import {
  englishMessages,
  type ManagerMessages,
  type SharedMessages,
} from "./i18n-en";
import { assetSubtitles } from "./locales/asset-subtitles";
import { objectViewMessages } from "./locales/object-views";
import ontologyZhCN from "./locales/ontology-zh-CN";
import { productMessages } from "./locales/products";
import sharedAr from "./locales/shared-ar";
import sharedDe from "./locales/shared-de";
import sharedFr from "./locales/shared-fr";
import sharedIt from "./locales/shared-it";
import sharedJa from "./locales/shared-ja";
import sharedZhCN from "./locales/shared-zh-CN";
import sharedZhTW from "./locales/shared-zh-TW";

export * from "./i18n-en";
export { objectViewMessages } from "./locales/object-views";

type PartialShared = { readonly [Group in keyof SharedMessages]: Partial<SharedMessages[Group]> };

/** Missing shared keys in other locales fall back to English. */
function withEnglishFallback(shared: PartialShared): SharedMessages {
  return {
    admin: { ...englishMessages.shared.admin, ...shared.admin },
    common: { ...englishMessages.shared.common, ...shared.common },
    dataBrowser: { ...englishMessages.shared.dataBrowser, ...shared.dataBrowser },
    hotData: { ...englishMessages.shared.hotData, ...shared.hotData },
    nav: { ...englishMessages.shared.nav, ...shared.nav },
  };
}

/** Untranslated Manager keys in other locales fall back to English. */
function otherLocale(shared: PartialShared, locale: keyof typeof assetSubtitles): ManagerMessages {
  return {
    ontology: {
      ...englishMessages.ontology,
      ...objectViewMessages[locale],
      ...productMessages[locale],
      ...assetSubtitles[locale],
    },
    shared: withEnglishFallback(shared),
  };
}

/**
 * Platform Manager messages for all eight locales. Element Plus locales come from platform-admin
 * (`platformLocales`), keeping one bundle per page; unknown locales fall back to English.
 */
export const managerMessages: Readonly<Record<string, ManagerMessages>> = {
  "zh-CN": {
    ontology: {
      ...englishMessages.ontology,
      ...ontologyZhCN,
      ...objectViewMessages["zh-CN"],
      ...productMessages["zh-CN"],
      ...assetSubtitles["zh-CN"],
    },
    shared: sharedZhCN,
  },
  en: englishMessages,
  ja: otherLocale(sharedJa, "ja"),
  ar: otherLocale(sharedAr, "ar"),
  "zh-TW": otherLocale(sharedZhTW, "zh-TW"),
  fr: otherLocale(sharedFr, "fr"),
  de: otherLocale(sharedDe, "de"),
  it: otherLocale(sharedIt, "it"),
};
