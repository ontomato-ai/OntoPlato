import type { SdkEdition } from "@ontomato/apps-sdk";
import { ontomatoBrand } from "@ontomato/design-tokens";
import { workbenchLanguageProfile } from "@ontomato/workbench-ui/language";
import { enterpriseProfile } from "./manager/profile";

/** App SDK edition: reuses the same brand, language, and message resources loaded by the platform. */
export default {
  brand: ontomatoBrand,
  language: workbenchLanguageProfile(),
  managerMessages: enterpriseProfile.messages,
} satisfies SdkEdition;
