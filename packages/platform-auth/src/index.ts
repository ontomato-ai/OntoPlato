// 企业平台浏览器认证：工作台与本体管理器共用的存储、签发／校验／登出请求、失效出口、回跳校验与跨标签会话监视。
// 不依赖任何页面的 i18n、路由或布局；登录界面由管理器应用装配。
export {
  API_KEY_STORAGE_KEY,
  TOKEN_KEY,
  USER_INFO_KEY,
  clearAuth,
  currentCredential,
  getApiKey,
  getToken,
  getUserInfo,
  hasApiKey,
  isAuthenticated,
  isSuperAdmin,
  removeToken,
  setApiKey,
  setToken,
  setUserInfo,
  type UserInfo,
} from "./storage";
export {
  currentPath,
  hashQuery,
  loginLocation,
  standalonePage,
  platformPages,
  replaceDocument,
  safeRedirect,
  type StandalonePage,
  type PlatformPages,
} from "./paths";
export {
  LOGOUT_NOTICE,
  createPlatformAuth,
  isLoginDomains,
  type LoginDomain,
  type LoginFailure,
  type LoginOutcome,
  type LogoutResult,
  type PlatformAuth,
  type PlatformAuthOptions,
  type PublicAuthProviders,
  type PublicPluginIcon,
  type PublicRedirectProvider,
  type SessionVerdict,
} from "./client";
export { AUTH_KEY_EXPIRED, extractLoginPublicKey } from "./password-login.mjs";
export { startSessionWatcher } from "./watcher";
