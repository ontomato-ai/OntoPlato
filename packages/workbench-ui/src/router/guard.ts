import { platformRoutes as routes } from "@ontomato/platform-shell/routes";
import type { RouteLocationNormalized, Router } from "vue-router";
import {
  getToken,
  hasApiKey,
  isAuthenticated,
  isSuperAdmin,
  platformAuth,
  replaceDocument,
  setApiKey,
} from "@ontomato/platform-core/auth";

/** 目标路由在工作台中的完整同源地址（含部署根与 hash），作为登录回跳。 */
function workbenchAddress(to: Pick<RouteLocationNormalized, "fullPath">): string {
  return `${window.location.pathname}${window.location.search}#${to.fullPath}`;
}

/**
 * 工作台导航守卫（原 router/index.ts 的 beforeEach）：
 * - 需要登录的页面在无凭据时整页去统一登录页（管理器 #/login），带目标地址回跳；
 * - superAdmin 没有域，不使用工作台，整页去管理器超管页；
 * - 要权限的页面（质量诊断）按权限进入，没有权限直接回个人工作台：个人工作台所有域成员都能进，不会再被拦（不经平台根，
 *   以免部署配置的初始路由正是这个无权页面而来回跳转）。
 */
export function installWorkbenchGuards(router: Router): void {
  router.beforeEach(async (to) => {
    if (to.name === routes.login.name || to.name === routes.callback.name) return true;
    const queryApiKey = to.query.apiKey;
    if (!to.meta.service && typeof queryApiKey === "string" && queryApiKey && !getToken() && !hasApiKey()) {
      setApiKey(queryApiKey);
      const { apiKey: _consumed, ...query } = to.query;
      const target = router.resolve({ path: to.path, query });
      replaceDocument(workbenchAddress(target));
      return false;
    }
    // 内置面板在登录后才从目录装配；首次打开时先走 Unknown，装配后在平台外框下。
    const platformEntry = to.name === routes.unknown.name || to.matched.some(record => record.name === routes.layout.name);
    if (
      !isAuthenticated() &&
      (to.meta.requiresAuth ||
        to.meta.workbench ||
        to.meta.service ||
        platformEntry ||
        to.path === "/applications" ||
        to.path.startsWith("/applications/"))
    ) {
      return platformAuth().loginUrl(workbenchAddress(to)).split("#")[1];
    }
    if (isSuperAdmin() && to.name !== routes.superAdmin.name) return { name: routes.superAdmin.name };
    if (!isSuperAdmin() && to.name === routes.superAdmin.name) return { name: routes.ontology.name };

  });
}
