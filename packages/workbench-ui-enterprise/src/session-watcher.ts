import { isAuthenticated, platformAuth, startSessionWatcher } from "./features/auth";

/** 工作台页面级会话监视：挂载前启动一次，跨标签换凭据整页重建、登出或失效进入统一登录页。 */
export function startWorkbenchSessionWatcher(): void {
  if (isAuthenticated()) startSessionWatcher(platformAuth());
}
