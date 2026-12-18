import { platformRoutes } from "@ontomato/platform-shell/routes";
import { ElMessageBox } from "element-plus";
import { computed, watchEffect, type App } from "vue";
import type { RouteRecordRaw, Router } from "vue-router";
import { getUserInfo, type PlatformAuth } from "@ontomato/platform-auth";
import { createPlatformClient, platformApi } from "./api";
import type { PlatformCredential } from "./api";
import { platformAdminContextKey, platformHostKey, type PlatformPreferences, type PlatformTheme } from "./context";
import { installPageGuard } from "./router";
import { platformAdminPageRoutes, platformGroups, platformNativePages } from "./pages";
import { openApiKeysDialog } from "./components/open-api-keys-dialog";
import type { PlatformAccess, PlatformEntryRow, PlatformGroup, PlatformPage } from "./navigation";
import "./styles/platform.css";
import "./styles/admin-common.css";

/** Platform administration pages outside the platform layout: sign-in, SSO callback and the super admin console. */
export const platformStandaloneRoutes: RouteRecordRaw[] = [
  { ...platformRoutes.login, meta: { service: true }, component: () => import("./sign-in/LoginPage.vue") },
  { ...platformRoutes.callback, meta: { service: true }, component: () => import("./sign-in/AuthCallbackPage.vue") },
  { ...platformRoutes.superAdmin, meta: { service: true }, component: () => import("./pages/SuperAdminConsole.vue") },
];

/** A platform request's 401: expire the credential only when it is still the credential of this page load. */
export function handleAuthFailure(auth: PlatformAuth, credential: string, status: 401) {
  if (status === 401) {
    auth.expire(credential);
  }
}

/** One page load's platform request instance and translation helper; the shell, guard and pages share both. */
export function createPlatformSession(options: {
  auth: PlatformAuth;
  apiBase: string;
  credential: PlatformCredential | null;
  /** The credential value of this page load (token or API key), used to recognize its own 401. */
  credentialValue: string | null;
  i18n: { global: { t(key: string, params?: Record<string, unknown>): string } };
  locale: () => string;
}) {
  const { auth, i18n } = options;
  const t = (key: string) => i18n.global.t(key);
  const client = createPlatformClient({
    apiBase: options.apiBase,
    credential: options.credential,
    locale: options.locale,
    onAuthFailure: (status) => {
      if (options.credentialValue) handleAuthFailure(auth, options.credentialValue, status);
    },
  });
  const api = platformApi(client);
  return { api, t };
}

export type PlatformSession = ReturnType<typeof createPlatformSession>;

/** Ontology, asset and knowledge groups: the Manager's navigation and routes, supplied by their owner. */
export interface PlatformOntologyArea {
  groups: readonly PlatformGroup[];
  pages: readonly PlatformPage[];
  /** Icons and counts of panel entries inside the Manager menu; the entries themselves come from the application catalog. */
  entries?: readonly PlatformEntryRow[];
  routes: readonly RouteRecordRaw[];
  /** Ontology pages that fill the window without the service sidebar (knowledge governance). */
  standalone: readonly RouteRecordRaw[];
}

export interface PlatformAdminOptions {
  auth: PlatformAuth;
  session: PlatformSession;
  preferences: PlatformPreferences;
  themeProperties: Readonly<Record<PlatformTheme, Readonly<Record<string, string>>>>;
  entryAccess: PlatformAccess;
  ontology: PlatformOntologyArea;
  /** Where the root address lands (the deployment's start page). */
  home: string;
}

/**
 * The platform administration area: the ontology service's own groups plus platform administration. The caller owns the
 * outer frame; this installer provides the platform host, installs the page guard and returns the routes to place in it.
 */
export function installPlatformAdmin(app: App, router: Router, options: PlatformAdminOptions) {
  const { auth, session, preferences, ontology } = options;
  const { api, t } = session;
  const userInfo = getUserInfo();
  const navigation = {
    groups: [...ontology.groups, platformGroups.platform],
    pages: [...ontology.pages, ...platformNativePages],
    entries: [...(ontology.entries ?? [])],
  };
  const host = {
    access: options.entryAccess,
    api,
    preferences,
    navigation: computed(() => navigation),
    account: {
      userName: userInfo?.userName || userInfo?.loginCode || userInfo?.userId || "",
      signOut: async () => {
        try {
          await ElMessageBox.confirm(t("user.logoutConfirm"), t("user.logout"), {
            confirmButtonText: t("user.logout"),
            cancelButtonText: t("common.cancel"),
            closeOnClickModal: false,
          });
        } catch {
          return;
        }
        await auth.signOut();
      },
      // Keys and share links belong to a member of a domain; a domain-less super admin holds none.
      ...(userInfo?.domainId
        ? {
            openApiKeys: () => openApiKeysDialog(app),
            openShareLinks: () => {
              void router.push("/home/share-links");
            },
          }
        : {}),
    },
    links: [],
    separators: { detail: "：" },
  };
  app.provide(platformAdminContextKey, { auth });
  app.provide(platformHostKey, host);
  installPageGuard(router, navigation, options.entryAccess, options.home);

  // Apply the service's document tokens only while displaying its pages, including teleported dialogs.
  watchEffect((cleanup) => {
    if (!router.currentRoute.value.meta.service) return;
    const root = document.documentElement;
    root.classList.add("platform-document");
    const properties = options.themeProperties[preferences.theme.value];
    const previous = Object.entries(properties).map(([key, value]) => {
      const saved = root.style.getPropertyValue(key);
      root.style.setProperty(key, value);
      return [key, saved] as const;
    });
    cleanup(() => {
      root.classList.remove("platform-document");
      for (const [key, value] of previous) root.style.setProperty(key, value);
    });
  });

  const routes = [...ontology.routes, ...platformAdminPageRoutes()].map((route) => ({
    ...route,
    meta: { ...route.meta, service: true },
  }));
  return [
    { ...platformRoutes.ontology, component: { render: () => null }, meta: { service: true } },
    ...routes,
    ...ontology.standalone,
  ];
}
