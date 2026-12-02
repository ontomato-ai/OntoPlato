import { computed, createApp, ref, type Component } from "vue";
import ElementPlus from "element-plus";
import type { PlatformAuth } from "@ontomato/platform-auth";
import { createPlatformI18n } from "../i18n";
import { providePlatformHost, providePlatformAdminContext, type PlatformPageHost } from "../context";
import type { PlatformAccess } from "../navigation";
import { platformLocales } from "../messages";
import { platformGroups, platformNativePages } from "../pages";
import type { PlatformApi } from "../api";

/** Platform administration i18n for component tests (zh-CN by default). */
export function platformAdminI18n(locale = "zh-CN") {
  return createPlatformI18n(platformLocales, locale);
}

/** Access projection admitting exactly the given paths. */
export function grantedAccess(paths: readonly string[]): PlatformAccess {
  const canEnter = (path: string) => paths.includes(path);
  return { ready: true, error: null, canEnter, verifyEntry: async path => canEnter(path) ? "allowed" : "denied", load: async () => {} };
}

export interface HarnessOptions {
  i18n?: ReturnType<typeof platformAdminI18n>;
  auth?: Partial<PlatformAuth>;
  host?: Partial<PlatformPageHost>;
}

/**
 * Mounting options of a platform administration page outside the platform app. `api` only needs the endpoints the page
 * under test calls.
 */
export function platformAdminGlobal(api: Partial<PlatformApi>, options: HarnessOptions = {}) {
  const i18n = options.i18n ?? platformAdminI18n();
  const access = grantedAccess(platformNativePages.map(page => page.path));
  const host: PlatformPageHost = {
    access,
    api: api as PlatformApi,
    preferences: {
      locales: Object.keys(platformLocales),
      locale: ref(String(i18n.global.locale.value)),
      setLocale: () => {},
      theme: ref("light"),
      setTheme: () => {},
    },
    navigation: computed(() => ({ groups: [platformGroups.platform], pages: platformNativePages })),
    account: null,
    links: [],
    separators: { detail: "：" },
    ...options.host,
  };
  return {
    plugins: [i18n, ElementPlus],
    provide: {
      ...providePlatformHost(host),
      ...providePlatformAdminContext({ auth: (options.auth ?? {}) as PlatformAuth }),
    },
  };
}

/** Mount a page at #app with the same plugins and provides as the platform app. */
export function mountInApp(page: Component, api: Partial<PlatformApi>, options: HarnessOptions = {}) {
  const global = platformAdminGlobal(api, options);
  const app = createApp(page);
  for (const plugin of global.plugins) app.use(plugin);
  for (const key of Reflect.ownKeys(global.provide)) {
    app.provide(key as symbol, (global.provide as Record<symbol, unknown>)[key as symbol]);
  }
  app.mount("#app");
  return app;
}
