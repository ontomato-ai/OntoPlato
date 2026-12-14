import { apiUrl } from "../utils/api-base";
import { currentWorkbenchLocale } from "../i18n";
import { createPlatformAuth, type PlatformAuth } from "@ontomato/platform-auth";

let instance: PlatformAuth | null = null;

/** 工作台页面的平台认证实例：按工作台 API 根（P/api）在首次使用时创建，并透传当前界面语言给身份属主。 */
export function platformAuth(): PlatformAuth {
  instance ??= createPlatformAuth(apiUrl(""), { locale: currentWorkbenchLocale });
  return instance;
}
