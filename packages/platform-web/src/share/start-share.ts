import "@ontomato/apps-sdk/direct";
import { createApp, h, nextTick, ref, type App as VueApp } from "vue";
import { createMemoryHistory, createRouter, type Router } from "vue-router";
import ElementPlus from "element-plus";
import { panelUsePath } from "@ontomato/contracts/panel-host";
import { applicationRootPath } from "@ontomato/contracts/platform-identity";
import { installOntomatoTheme } from "@ontomato/design-tokens";
import {
  configurePanelRuntimeHost,
  installPanelBackPopStateListener,
} from "@ontomato/panel-runtime";
import { PanelNavigationRefused } from "@ontomato/panel-runtime/direct";
import { followThemeChanges, initializePlatformTheme, useTheme } from "@ontomato/platform-core/composables/useTheme";
import { installWorkbenchI18n, workbenchLanguage } from "@ontomato/platform-core/i18n";
import PlatformTooltips from "../PlatformTooltips.vue";
import ShareApp from "./ShareApp.vue";
import { createShareTransport, readShareToken, type ShareFatalKind } from "./share-api";

let shareSessionSeq = 0;

export interface ShareWebOptions {
  /** Override mount target (defaults to `#app`). */
  mountTarget?: string | Element;
  /** Override location hash (defaults to `window.location.hash`). */
  hash?: string;
  /** Override API base prefix (defaults to runtime `API_BASE`). */
  apiBase?: string;
}

/**
 * Standalone guest startup entrypoint for `/share#<token>`: installs theme, i18n, and an isolated in-memory router
 * without platform route guards, session watchers, login redirects, or ambient credentials.
 */
export function startShareWeb(options: ShareWebOptions = {}): { app: VueApp; router: Router } {
  initializePlatformTheme();
  installOntomatoTheme();
  const i18n = installWorkbenchI18n();
  installPanelBackPopStateListener();

  const router = createRouter({
    history: createMemoryHistory(),
    routes: [{ path: "/:pathMatch(.*)*", component: { render: () => null } }],
  });

  const scopeKey = `share:${++shareSessionSeq}`;
  const fatalState = ref<ShareFatalKind | null>(null);
  const token = readShareToken(options.hash ?? window.location.hash);

  let sharedScope: { applicationId: string; entryPaths: Set<string> } | null = null;

  function isAddressInSharedApp(address: string): boolean {
    if (!sharedScope) return false;
    const trimmed = address.trim();
    if (!trimmed.startsWith("/") || trimmed.startsWith("//")) return false;
    const path = panelUsePath(trimmed.split(/[?#]/u, 1)[0]!);
    if (sharedScope.entryPaths.has(path)) return true;
    const root = applicationRootPath(sharedScope.applicationId);
    return path === root || path.startsWith(`${root}/`);
  }

  const { isDark } = useTheme();
  configurePanelRuntimeHost({
    router: () => router,
    themeMode: () => (isDark.value ? "dark" : "light"),
    confirmPanelIntent: () => Promise.reject(new Error("Operations are unavailable on shared links")),
    expandDeclaredComposer: () => Promise.reject(new Error("Conversations are unavailable on shared links")),
    servePageComposer: () => () => {},
    createNavigator: (navRouter) => async (address: string) => {
      if (!isAddressInSharedApp(address)) {
        throw new PanelNavigationRefused("Navigation outside the shared application is not allowed");
      }
      await nextTick();
      await navRouter.push(address);
    },
    canOpenEntry: (address: string) => isAddressInSharedApp(address),
    authScopeKey: () => scopeKey,
  });

  const transport = createShareTransport({
    token,
    locale: () => i18n.global.locale.value,
    ...(options.apiBase ? { apiBase: options.apiBase } : {}),
    onFatal: (kind) => {
      fatalState.value = kind;
    },
  });

  const app = createApp({
    render: () => [
      h(ShareApp, {
        transport,
        hasToken: token.length > 0,
        fatalState: fatalState.value,
        "onUpdate:fatalState": (next: ShareFatalKind | null) => {
          fatalState.value = next;
        },
        onApplicationOpened: (scope: { applicationId: string; entryPaths: readonly string[] }) => {
          sharedScope = {
            applicationId: scope.applicationId,
            entryPaths: new Set(scope.entryPaths),
          };
        },
      }),
      h(PlatformTooltips),
    ],
  });

  const followPreferences = (event: StorageEvent) => {
    followThemeChanges(event);
    const locale = workbenchLanguage().storedChange?.(event);
    if (locale) i18n.global.locale.value = locale;
  };
  window.addEventListener("storage", followPreferences);
  app.onUnmount(() => window.removeEventListener("storage", followPreferences));

  app.use(i18n);
  app.use(ElementPlus);
  app.use(router);
  app.mount(options.mountTarget ?? "#app");

  return { app, router };
}
