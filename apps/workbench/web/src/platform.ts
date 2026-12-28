import "element-plus/dist/index.css";
import "element-plus/theme-chalk/dark/css-vars.css";
import "@fontsource-variable/geist";
import "@fontsource-variable/geist-mono";
import "@ontomato/platform-web/styles/style.css";
import "@ontomato/platform-web/styles/admin-common.css";
import "./edition/appearance.css";
import {
  appBuilderPages,
  dashboardPages,
  personalWorkspacePages,
  legacyAdminRoutes,
  platformLayoutRoute,
  schedulePages,
  startWorkbenchWeb,
  workbenchPages,
} from "@ontomato/platform-web";
import { workbenchContent } from "./workbench-content";

import { loadAndApplySiteTabAppearance, platformStandaloneRoutes } from "@ontomato/platform-admin";
import { normalizeManagerEntry, readRuntimeConfig, reloadOnStaleBuild, unknownAddressRoute } from "@ontomato/platform-web";
import { platformServicePages } from "./manager/platform/start";
import ProductPlatformShell from "./edition/ProductPlatformShell.vue";

/**
 * The star map is retired (DESIGN.md §10): the object browser has one browser with instance-graph and table modes.
 * Its former addresses (the workbench `/graph` and the object browser `/browser/graph`) redirect to the object browser.
 */
const retiredStarMapAddresses = ["/graph", "/browser/graph"];
export function startPlatform() {
  normalizeManagerEntry();
  reloadOnStaleBuild();
  void loadAndApplySiteTabAppearance(readRuntimeConfig().apiBase);
  startWorkbenchWeb({
    content: workbenchContent,
    routes: (app, router) => [
      // One layout for every application: the platform shell draws the rail and the column.
      platformLayoutRoute([
        ...workbenchPages({
          meta: { requiresAuth: true },
        }),
        ...dashboardPages(),
        ...personalWorkspacePages(),
        ...schedulePages(),
        ...appBuilderPages(),
        { path: "/settings/execution-adapters", component: () => import("./taxis/ExecutionAdapters.vue"), meta: { requiresAuth: true } },
        { path: "/taxis", component: () => import("./taxis/TaxisPage.vue"), meta: { requiresAuth: true, preserveConversation: true } },
        { path: "/episteme", component: () => import("./episteme/EpistemePage.vue"), meta: { requiresAuth: true, preserveConversation: true } },
        ...platformServicePages(app, router),
      ], ProductPlatformShell),
      ...platformStandaloneRoutes, ...legacyAdminRoutes,
      ...retiredStarMapAddresses.map((path) => ({ path, redirect: "/browser/data" })),
      // 未知地址走平台唯一落点。
      // 本版没有页面的地址：平台的面板入口守卫打开在那里声明的入口，否则落到起始页。
      unknownAddressRoute,
    ],
  });
}
