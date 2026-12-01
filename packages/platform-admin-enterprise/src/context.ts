import { inject, type InjectionKey } from "vue";
import type { PlatformAuth } from "@enterprise/platform-auth-enterprise";
import { usePlatformHost } from "@ontomato/platform-admin";
import type { EnterprisePlatformApi } from "./api";

/** 平台词包的取词函数（vue-i18n 实例的 global.t），给不在平台应用内的组件用。 */
export type Translate = (key: string) => string;

/** 企业平台页面的认证实例。 */
export interface EnterprisePlatformContext {
  auth: PlatformAuth;
}

export const enterpriseContextKey: InjectionKey<EnterprisePlatformContext> = Symbol("enterprise-platform");

/** 组件测试在平台应用之外挂载企业页面时用的 provide 表。 */
export function provideEnterpriseContext(context: EnterprisePlatformContext) {
  return { [enterpriseContextKey as symbol]: context };
}

export function useEnterprisePlatform(): EnterprisePlatformContext {
  const context = inject(enterpriseContextKey);
  if (!context) throw new Error("Enterprise platform pages must be mounted inside the enterprise platform app");
  return context;
}

export function useEnterpriseApi(): EnterprisePlatformApi {
  return usePlatformHost<EnterprisePlatformApi>().api;
}
