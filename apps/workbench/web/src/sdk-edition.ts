import type { SdkEdition } from "@ontomato/apps-sdk";
import { enterpriseBrand } from "@enterprise/brand-enterprise";
import { workbenchLanguageProfile } from "@ontomato/workbench-ui/language";
import { enterpriseProfile } from "./manager/profile";

/** 应用 SDK：品牌、语言和词条都取平台自己启动时用的那几份。 */
export default {
  brand: enterpriseBrand,
  language: workbenchLanguageProfile(),
  managerMessages: enterpriseProfile.messages,
} satisfies SdkEdition;
