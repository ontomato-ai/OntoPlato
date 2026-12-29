import "./panel-runtime-setup";
import { followThemeChanges, initializePlatformTheme } from "@ontomato/platform-core/composables/useTheme";
import { createApp, type App as VueApp } from "vue";
import { installProductEmbedding } from './app-host';
import { createPinia } from "pinia";
import ElementPlus from "element-plus";
import { createRouter, createWebHashHistory, type Router, type RouteRecordRaw } from "vue-router";
import App from "./App.vue";
import { installWorkbenchI18n, workbenchLanguage, type WorkbenchI18n } from "@ontomato/platform-core/i18n";
import {
  API_BASE,
  startWorkbenchSessionWatcher,
  workbenchAuth,
} from "@ontomato/platform-core";
import { installWorkbenchGuards } from "./workbench-guard";
import { installWorkbenchContent, type WorkbenchContent } from "./content";
import { installOntomatoTheme } from "@ontomato/design-tokens";
import { installPanelBackPopStateListener } from "@ontomato/panel-runtime";
import { resetApplicationCatalog } from "./catalog";
import { DETAIL_SELECTIONS, detailSelectionGuard } from "./detail-selection";
import { installKeptPageAddressGuard } from "./kept-page-address";
import { addressLandingGuard, panelEntryGuard } from "./panel-entries";
import { registerPlatformRoutes } from "./layout-route";
import { installCatalogueEntryGuard } from "./entry-access";
import { legacyAgentSettingsTab } from "./workbench-routes";

export interface WorkbenchWebOptions {
  /** Static workbench content (original matching rules and sentences; module-level code reads it at call time). */
  content: WorkbenchContent;
  /** Visibility of the entries that open the Ontology Service (function-area link and admin tab). */
  routes: (app: VueApp, router: Router, i18n: WorkbenchI18n) => RouteRecordRaw[];
}

/**
 * The single web startup order: install the product theme, workbench content and language first (module-level code
 * reads them at call time), then create Pinia and the router and install app guards, and finally install everything
 * into the app and mount; the router's first navigation happens after Pinia is installed.
 */
export function startWorkbenchWeb(options: WorkbenchWebOptions): void {
  resetApplicationCatalog();
  initializePlatformTheme();
  installOntomatoTheme();
  installWorkbenchContent(options.content);
  const i18n = installWorkbenchI18n();
  const pinia = createPinia();
  // Install before Vue Router attaches its window `popstate` listener so dirty panel-local Back prompts run first.
  installPanelBackPopStateListener();
  const router = createRouter({ history: createWebHashHistory(), routes: [] });
  // A page's old detail address opens the panel that took the page over, before any other guard sees it.
  router.beforeEach(legacyAgentSettingsTab);
  router.beforeEach(detailSelectionGuard(DETAIL_SELECTIONS));
  // Returning to a kept panel page by bare path restores its last address atomically during navigation.
  installKeptPageAddressGuard(router);
  // A built-in application's panel entry opens at its own address, through the panel route.
  router.beforeEach(panelEntryGuard(router));
  installWorkbenchGuards(router);
  installCatalogueEntryGuard(router);
  // An address nothing serves for this reader, after every guard above: the landing.
  router.beforeResolve(addressLandingGuard(router));
  router.afterEach((to, _from, failure) => {
    if (!failure) reportPageView(to.path);
  });

  const app = createApp(App);
  const followPreferences = (event: StorageEvent) => {
    followThemeChanges(event);
    const locale = workbenchLanguage().storedChange?.(event);
    if (locale) i18n.global.locale.value = locale;
  };
  window.addEventListener("storage", followPreferences);
  app.onUnmount(() => window.removeEventListener("storage", followPreferences));
  app.use(i18n);
  app.use(ElementPlus);
  app.use(pinia);
  registerPlatformRoutes(router, options.routes(app, router, i18n));
  app.use(router);
  startWorkbenchSessionWatcher();
  installProductEmbedding(app);
  app.mount("#app");
}

/**
 * Page visits are reported after navigation with the current browser credential. The request is fire-and-forget and
 * keeps no query string, so opening a page never blocks or leaks its parameters into the audit trail.
 */
function reportPageView(pagePath: string): void {
  const token = workbenchAuth.getToken();
  const apiKey = workbenchAuth.getApiKey();
  if (!token && !apiKey) return;
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    "X-Requested-With": "XMLHttpRequest",
  };
  if (token) headers.tk = token;
  else if (apiKey) headers["x-api-key"] = apiKey;
  void fetch(`${API_BASE}/audit-trail/page-views`, {
    method: "POST",
    headers,
    body: JSON.stringify({ path: pagePath }),
    credentials: "same-origin",
    keepalive: true,
  }).catch(() => undefined);
}
