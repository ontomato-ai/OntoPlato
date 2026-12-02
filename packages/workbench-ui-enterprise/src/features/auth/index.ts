// 工作台使用的认证出口：身份存储与认证规则归 @ontomato/platform-auth，这里只绑定工作台的平台认证实例。
// 登录、回调和超管是统一路由中独立于平台外壳的页面。
export {
  getApiKey,
  getToken,
  getUserInfo,
  hasApiKey,
  isAuthenticated,
  isSuperAdmin,
  replaceDocument,
  setApiKey,
  startSessionWatcher,
} from "@ontomato/platform-auth";
export { platformAuth } from "./platform";
