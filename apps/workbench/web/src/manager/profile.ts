import type { ManagerShellProfile } from "@ontomato/platform-web";
import { managerMessages } from "./language";
import { managerPresentation } from "./presentation";

export const managerProfile: ManagerShellProfile = {
  locale: "en",
  messages: managerMessages,
  dataFallbacks: {
    noBusinessDescription: "No business description provided",
    unnamedAsset: "Unnamed asset",
  },
  presentation: managerPresentation,
};
