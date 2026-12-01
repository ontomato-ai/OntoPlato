import { platformRoutes as routes } from "@ontomato/platform-shell/routes";
import { ElMessageBox } from "element-plus";
import { computed, type App } from "vue";
import type { RouteRecordRaw, Router } from "vue-router";
import {
  createPlatformClient,
  sharedPageRoutes,
  installPlatformPages,
  type BusinessConfigProps,
  type PlatformCredential,
  type PlatformEntryRow,
  type PlatformGroup,
  type PlatformPage,
  type PlatformAccess,
  type PlatformPreferences,
  type PlatformTheme,
} from "@ontomato/platform-admin";
import { getUserInfo, type PlatformAuth } from "@enterprise/platform-auth-enterprise";
import { enterprisePlatformApi } from "./api";
import { enterpriseContextKey } from "./context";
import {
  enterprisePages,
  enterprisePlatformGroup,
  enterprisePlatformPages,
  permissionTabPages,
} from "./navigation";

/**
 * 企业平台页的路由：系统设置原生页与权限管理旧页签地址的重定向。权限管理面板路由由应用目录装配。
 */
export const enterprisePlatformRoutes = (): RouteRecordRaw[] => [
  {
    ...routes.permissions,
    redirect: (to) => ({ path: permissionTabPages[String(to.query.tab)] ?? enterprisePages.members.path, query: {} }),
  },
  ...sharedPageRoutes(enterprisePlatformPages),
];

/** 不进平台导航的页面：登录、SSO 回调与超管控制台。 */
export const standaloneRoutes: RouteRecordRaw[] = [
  { ...routes.login, meta: { service: true }, component: () => import("./sign-in/LoginPage.vue") },
  { ...routes.callback, meta: { service: true }, component: () => import("./sign-in/AuthCallbackPage.vue") },
  { ...routes.superAdmin, meta: { service: true }, component: () => import("./pages/SuperAdminConsole.vue") },
];

/**
 * 管理器内请求的 401：只在仍是本页凭据时走平台失效出口。
 */
export function handleAuthFailure(auth: PlatformAuth, credential: string, status: 401) {
  if (status === 401) {
    auth.expire(credential);
  }
}

/** 一次页面加载的平台请求实例与权限状态；侧栏、路由守卫与平台页面共用同一套。 */
export function createEnterpriseSession(options: {
  auth: PlatformAuth;
  apiBase: string;
  credential: PlatformCredential | null;
  /** 本页加载时的凭据原值（token 或 API Key），401 时据此判断是否仍是当前凭据。 */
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
  const api = enterprisePlatformApi(client);
  return { api, t };
}

export type EnterpriseSession = ReturnType<typeof createEnterpriseSession>;

/** 本体、资产、知识三组：Manager 的导航与路由，由应用装配后交进来。 */
export interface EnterpriseOntologyArea {
  groups: readonly PlatformGroup[];
  pages: readonly PlatformPage[];
  /** 本体管理器菜单里面板入口那几行的图标和计数（入口本身由应用目录给出）。 */
  entries?: readonly PlatformEntryRow[];
  routes: readonly RouteRecordRaw[];
  /** 本体区占满窗口、不带侧栏的页面（知识治理）。 */
  standalone: readonly RouteRecordRaw[];
}

export interface EnterprisePlatformOptions {
  auth: PlatformAuth;
  session: EnterpriseSession;
  preferences: PlatformPreferences;
  themeProperties: Readonly<Record<PlatformTheme, Readonly<Record<string, string>>>>;
  systemConfig: BusinessConfigProps;
  entryAccess: PlatformAccess;
  ontology: EnterpriseOntologyArea;
  /** 根地址的落点（部署的起始页）。 */
  home: string;

}

/**
 * 企业本体服务页：公共的布局与路由，本体、资产、知识三组（Manager）加平台管理组（公共平台页与权限管理四页），
 * 外加登录、回调与超管控制台三个独立页。导航按应用目录入口过滤；页名是各页自己声明的。
 */
export function installEnterprisePlatform(app: App, router: Router, options: EnterprisePlatformOptions) {
  const { auth, session, preferences, ontology } = options;
  const { api, t } = session;
  const userInfo = getUserInfo();
  const navigation = {
    groups: [...ontology.groups, enterprisePlatformGroup],
    pages: [...ontology.pages, ...enterprisePlatformPages],
    entries: [...(ontology.entries ?? [])],
  };
  app.provide(enterpriseContextKey, { auth });
  const service = installPlatformPages(app, router, {
    navigation,
    routes: [...ontology.routes, ...enterprisePlatformRoutes()],
    home: options.home,
    themeProperties: options.themeProperties,
    host: {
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
      },
      links: [],
      systemConfig: options.systemConfig,
      separators: { detail: "：" },
    },
  });
  // The pages come back as routes under the caller's layout; the standalone conversation pages join them there.
  return [...service, ...ontology.standalone];
}
