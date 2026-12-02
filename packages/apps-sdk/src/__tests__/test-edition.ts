import en from "element-plus/es/locale/lang/en";
import type { SdkEdition } from "../edition";
import { ontomatoBrand } from "@ontomato/design-tokens";
import { englishMessages } from "@ontomato/ontology-manager/i18n";
import publicEn from "@ontomato/workbench-ui/locales/en";

/** Minimal English SdkEdition fixture for package-level unit and build tests inside ontomato/. */
export default {
  brand: ontomatoBrand,
  language: {
    supported: ["en"],
    defaultLocale: "en",
    initialLocale: "en",
    switchEnabled: false,
    save: null,
    messages: { en: publicEn },
    elementLocale: () => en,
  },
  managerMessages: { en: englishMessages },
} satisfies SdkEdition;
