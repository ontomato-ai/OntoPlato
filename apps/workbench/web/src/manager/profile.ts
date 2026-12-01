import type { ManagerShellProfile } from "@ontomato/platform-web";
import { enterpriseMessages } from "./language";
import { enterprisePresentation } from "./presentation";

export const enterpriseProfile: ManagerShellProfile = {
  locale: "zh-CN",
  messages: enterpriseMessages,
  dataFallbacks: {
    noBusinessDescription: "未填写业务说明",
    unnamedAsset: "未命名资产",
  },
  presentation: enterprisePresentation,
};
