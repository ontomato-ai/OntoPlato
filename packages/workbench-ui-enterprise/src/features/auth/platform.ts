import { apiUrl } from "@ontomato/workbench-ui";
import { createPlatformAuth, type PlatformAuth } from "@enterprise/platform-auth-enterprise";

let instance: PlatformAuth | null = null;

/** 工作台页面的平台认证实例：按工作台 API 根（P/api）在首次使用时创建。 */
export function platformAuth(): PlatformAuth {
  instance ??= createPlatformAuth(apiUrl(""));
  return instance;
}
