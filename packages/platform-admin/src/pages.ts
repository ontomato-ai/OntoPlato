import { platformRoutes } from "@ontomato/platform-shell/routes";
import { Activity } from "lucide-vue-next";
import type { RouteRecordRaw } from "vue-router";
import type { PlatformGroup, PlatformPage } from "./navigation";

/** Platform administration's native pages. Permission management pages are panel entries supplied by the application catalog. */
export const platformGroups = {
  platform: { key: "platform", titleKey: "platform.title" },
} satisfies Record<string, PlatformGroup>;

export const platformPages = {
  systemMonitor: {
    path: platformRoutes.monitor.path,
    titleKey: "nav.systemMonitor",
    descriptionKey: "platform.descriptions.systemMonitor",
    icon: Activity,
    group: "platform",
  },
} satisfies Record<string, PlatformPage>;

/** Native platform administration pages in navigation order. */
export const platformNativePages: readonly PlatformPage[] = [
  platformPages.systemMonitor,
];

/** Lazily loaded components of the native pages, keyed by path. */
export const platformPageComponents: Readonly<Record<string, () => Promise<unknown>>> = {
  [platformPages.systemMonitor.path]: () => import("./pages/SystemMonitorPage.vue"),
};

/** One route per page: the page renders at its own address and names itself in `meta.page`, which the guard reads. */
function routeName(path: string) {
  return Object.values(platformRoutes).find((route) => route.path === path)!.name;
}

export function pageRoutes(
  pages: readonly PlatformPage[],
  components: Readonly<Record<string, () => Promise<unknown>>>
): RouteRecordRaw[] {
  return pages.map((page) => {
    const component = components[page.path];
    if (!component) throw new Error(`No component for platform page ${page.path}`);
    return { path: page.path, name: routeName(page.path), component, meta: { page: page.path } } as RouteRecordRaw;
  });
}

/** The addresses of the pages that used to hold these as tabs: each forwards to its first page. */
export const formerParentRoutes: RouteRecordRaw[] = [
  { ...platformRoutes.models, redirect: platformRoutes.usage.path },
  { ...platformRoutes.settings, redirect: platformRoutes.general.path },
  { ...platformRoutes.records, redirect: platformRoutes.audit.path },
];

/** The former permission tab addresses (`/permissions?tab=`) and their current panel-entry paths. */
const permissionTabPages: Readonly<Record<string, string>> = {
  members: platformRoutes.members.path,
  roles: platformRoutes.roles.path,
  policies: platformRoutes.policies.path,
  organization: platformRoutes.organization.path,
};

/** Routes of the native platform administration pages plus former parent/tab addresses. */
export function platformAdminPageRoutes(): RouteRecordRaw[] {
  return [
    {
      ...platformRoutes.permissions,
      redirect: (to) => ({
        path: permissionTabPages[String(to.query.tab)] ?? platformRoutes.members.path,
        query: {},
      }),
    },
    ...pageRoutes(platformNativePages, platformPageComponents),
    ...formerParentRoutes,
  ];
}
