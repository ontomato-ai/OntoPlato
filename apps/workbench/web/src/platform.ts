import "element-plus/dist/index.css";
import "element-plus/theme-chalk/dark/css-vars.css";
import "@fontsource-variable/geist";
import "@fontsource-variable/geist-mono";
import "@ontomato/workbench-ui/styles/style.css";
import "@ontomato/workbench-ui/styles/admin-common.css";
import "./edition/appearance.css";
import {
  appBuilderPages,
  dashboardPages,
  personalWorkspacePages,
  legacyAdminRoutes,
  hasOntologyServiceEntry,
  platformLayoutRoute,
  schedulePages,
  startWorkbenchWeb,
  workbenchPages,
} from "@ontomato/platform-web";
import { enterpriseBrand, installEnterpriseAppearance } from "@enterprise/brand-enterprise";
import {
  enterpriseAdminRedirects,
  enterpriseAuthHost,
  enterpriseLanguage,
  installEnterpriseGuards,
  startWorkbenchSessionWatcher,
} from "@enterprise/workbench-ui-enterprise";
import { workbenchContent } from "./workbench-content";

import { loadAndApplySiteTabAppearance, standaloneRoutes } from "@enterprise/platform-admin-enterprise";
import { normalizeManagerEntry, readRuntimeConfig, reloadOnStaleBuild, unknownAddressRoute } from "@ontomato/platform-web";
import { enterpriseServicePages } from "./manager/platform/start";
import EnterprisePlatformShell from "./edition/EnterprisePlatformShell.vue";

/**
 * 星空图已下线（DESIGN.md §10）：对象浏览器只有一个浏览器，分实例图谱与表格两种模式。只有企业版有过星空图，
 * 它的旧地址（工作台原来的 `/graph`、对象浏览器原来的 `/browser/graph`）由企业版自己转到对象浏览器。
 */
const retiredStarMapAddresses = ["/graph", "/browser/graph"];
export function startPlatform() {
  normalizeManagerEntry();
  reloadOnStaleBuild();
  installEnterpriseAppearance();
  void loadAndApplySiteTabAppearance(readRuntimeConfig().apiBase);
  startWorkbenchWeb({
    brand: enterpriseBrand,
    language: enterpriseLanguage(),
    auth: enterpriseAuthHost,
    errorPunctuation: { detailSeparator: "：", listSeparator: "；" },
    content: workbenchContent,
    ontologyService: { visible: hasOntologyServiceEntry },
    routes: (app, router) => [
      // One layout for every application: the platform shell draws the rail and the column.
      platformLayoutRoute([
        ...workbenchPages(() => import("@enterprise/workbench-ui-enterprise/features/workbench/EnterpriseUnifiedLayout.vue"), {
          meta: { requiresAuth: true },
        }),
        ...dashboardPages(),
        ...personalWorkspacePages(),
        ...schedulePages(),
        ...appBuilderPages(),
        ...enterpriseServicePages(app, router),
      ], EnterprisePlatformShell),
      ...standaloneRoutes, ...legacyAdminRoutes, ...Object.values(enterpriseAdminRedirects),
      ...retiredStarMapAddresses.map((path) => ({ path, redirect: "/browser/data" })),
      // 未知地址走平台唯一落点。
      // 本版没有页面的地址：平台的面板入口守卫打开在那里声明的入口，否则落到起始页。
      unknownAddressRoute,
    ],
    installGuards: installEnterpriseGuards,
    // 页面级会话监视：挂载前启动一次，不随组件重建重复启动。
    beforeMount: startWorkbenchSessionWatcher,
  });
}
