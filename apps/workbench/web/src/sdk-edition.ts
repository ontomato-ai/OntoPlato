import type { SdkEdition } from "@ontomato/apps-sdk";
import { ontomatoBrand } from "@ontomato/design-tokens";
import { enterpriseLanguage } from "@enterprise/workbench-ui-enterprise/language";
import { enterpriseProfile } from "./manager/profile";

/** 应用 SDK：品牌、语言和词条都取平台自己启动时用的那几份。 */
export default {
  brand: ontomatoBrand,
  language: enterpriseLanguage(),
  managerMessages: enterpriseProfile.messages,
} satisfies SdkEdition;
