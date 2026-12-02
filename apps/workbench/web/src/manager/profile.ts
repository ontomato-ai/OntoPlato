import type { ManagerShellProfile } from "@ontomato/platform-web";
import { enterpriseMessages } from "./language";
import { enterprisePresentation } from "./presentation";

export const enterpriseProfile: ManagerShellProfile = {
  locale: "en",
  messages: enterpriseMessages,
  dataFallbacks: {
    noBusinessDescription: "No business description provided",
    unnamedAsset: "Unnamed asset",
  },
  presentation: enterprisePresentation,
};
