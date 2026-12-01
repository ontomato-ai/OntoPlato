import { workbenchI18n, type WorkbenchAuthHost } from "@ontomato/workbench-ui";
import {
  getApiKey,
  getToken,
  getUserInfo,
  platformAuth,
} from "./features/auth";

const t = (key: string) => workbenchI18n().global.t(key);

/**
 * 企业认证宿主：401 只在请求时的凭据仍是当前凭据时走平台认证失效出口（清身份并带回跳去统一登录页），
 * 已被替换的旧凭据的 401 不清新登录态；两种情况都抛会话过期错误。
 */
export const enterpriseAuthHost: WorkbenchAuthHost = {
  getToken,
  getApiKey,
  getUserInfo,
  // single-flight：并发调用共用一次校验，token 在校验期间被替换则返回 unreachable。
  verifySessionOnce: () => platformAuth().verifySessionOnce(),
  handleAuthExpired: () => void platformAuth().expire(),
  responseStatusError(status, credential) {
    if (status === 401) {
      platformAuth().expire(credential);
      return new Error(t("user.sessionExpired"));
    }
    return null;
  },
};
