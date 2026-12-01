import { computed, createApp, ref, type Component } from "vue";
import ElementPlus from "element-plus";
import type { PlatformAuth } from "@enterprise/platform-auth-enterprise";
import {
  createPlatformI18n,
  providePlatformHost,
  type PlatformAccess,
  type PlatformPageHost,
} from "@ontomato/platform-admin";
import { enterpriseLocales } from "../messages";
import { enterprisePlatformGroup, enterprisePlatformPages } from "../navigation";
import { provideEnterpriseContext } from "../context";
import type { EnterprisePlatformApi } from "../api";

/** 企业平台词包的 vue-i18n（默认 zh-CN，与本体服务企业版默认语言一致）。 */
export function enterpriseI18n(locale = "zh-CN") {
  return createPlatformI18n(enterpriseLocales, locale);
}

/** 模拟应用目录返回的准入路径。 */
export function grantedAccess(paths: readonly string[]): PlatformAccess {
  const canEnter = (path: string) => paths.includes(path);
  return { ready: true, error: null, canEnter, verifyEntry: async path => canEnter(path) ? "allowed" : "denied", load: async () => {} };
}

export interface HarnessOptions {
  i18n?: ReturnType<typeof enterpriseI18n>;
  auth?: Partial<PlatformAuth>;
  host?: Partial<PlatformPageHost>;
}

/**
 * 在平台应用之外挂载一个企业平台页面：公共宿主（入口检查、接口、偏好）与企业认证上下文。
 * `api` 只需包含被测页面调用的接口。
 */
export function enterpriseGlobal(api: Partial<EnterprisePlatformApi>, options: HarnessOptions = {}) {
  const i18n = options.i18n ?? enterpriseI18n();
  const access = grantedAccess(enterprisePlatformPages.map(page => page.path));
  const host: PlatformPageHost = {
    access,
    api: api as EnterprisePlatformApi,
    preferences: {
      locales: Object.keys(enterpriseLocales),
      locale: ref(String(i18n.global.locale.value)),
      setLocale: () => {},
      theme: ref("light"),
      setTheme: () => {},
    },
    navigation: computed(() => ({ groups: [enterprisePlatformGroup], pages: enterprisePlatformPages })),
    account: null,
    links: [],
    systemConfig: { defaultLanguage: "zh-CN", languageOptions: [], adapterDisplay: { labelWidth: "140px", urlSpan: 16, credentialSpan: 8 } },
    separators: { detail: "：" },
    ...options.host,
  };
  return {
    plugins: [i18n, ElementPlus],
    provide: {
      ...providePlatformHost(host),
      ...provideEnterpriseContext({ auth: (options.auth ?? {}) as PlatformAuth }),
    },
  };
}

/** 像平台应用那样把页面挂到 #app（插件与 provide 装在应用上），返回应用实例。 */
export function mountInApp(page: Component, api: Partial<EnterprisePlatformApi>, options: HarnessOptions = {}) {
  const global = enterpriseGlobal(api, options);
  const app = createApp(page);
  for (const plugin of global.plugins) app.use(plugin);
  for (const key of Reflect.ownKeys(global.provide)) {
    app.provide(key as symbol, (global.provide as Record<symbol, unknown>)[key as symbol]);
  }
  app.mount("#app");
  return app;
}
