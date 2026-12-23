import { inject, type ComputedRef, type InjectionKey, type Ref } from "vue";
import type { PlatformAuth } from "@ontomato/platform-auth";
import type { PlatformAccess, PlatformLink, PlatformNavigation } from "./navigation";
import type { PlatformApi } from "./api";

export type PlatformTheme = "light" | "dark";

/** The page's theme and language, owned by the Ontology Service page; the layout's controls change them. */
export interface PlatformPreferences {
  /** Supported locales; a single entry means no language control. */
  readonly locales: readonly string[];
  readonly locale: Ref<string>;
  setLocale(locale: string): void;
  readonly theme: Ref<PlatformTheme>;
  setTheme(theme: PlatformTheme): void;
}

/** What the service layout and the platform pages read from the host for one page load. */
export interface PlatformPageHost<Api extends PlatformApi = PlatformApi> {
  access: PlatformAccess;
  api: Api;
  preferences: PlatformPreferences;
  /** Navigation as displayed: the same pages and permissions the router guards. */
  navigation: ComputedRef<PlatformNavigation>;
  /**
   * Signed-in account display name and sign-out, and the account's own API keys when it belongs to a domain (a
   * domain-less super admin holds none).
   */
  account: { readonly userName: string; signOut(): void; openApiKeys?(): void; openShareLinks?(): void } | null;
  /** Links to the other applications at the top of the sidebar, in display order. */
  links: readonly PlatformLink[];
  /**
   * Why the platform shows no application at all (the account holds no page).
   * The host decides, because it owns permissions; a shell only renders the answer.
   */
  blocked?: ComputedRef<{ reason: "no-pages"; messageKey: string } | null>;
  /** Punctuation between a message and its detail (`：` for Chinese-style text, `:` otherwise). */
  separators: { detail: string };
}

export const platformHostKey: InjectionKey<PlatformPageHost> = Symbol("platform-page-host");

/** Provide map for mounting a platform page outside the platform app (component tests). */
export function providePlatformHost(host: PlatformPageHost) {
  return { [platformHostKey as symbol]: host };
}

export function usePlatformHost<Api extends PlatformApi = PlatformApi>(): PlatformPageHost<Api> {
  const host = inject(platformHostKey);
  if (!host) throw new Error("Platform pages must be mounted inside the platform app");
  return host as PlatformPageHost<Api>;
}

/** Authentication instance of the platform administration pages. */
export interface PlatformAdminContext {
  auth: PlatformAuth;
}

export const platformAdminContextKey: InjectionKey<PlatformAdminContext> = Symbol("platform-admin");

/** Provide map for mounting a platform administration page outside the platform app (component tests). */
export function providePlatformAdminContext(context: PlatformAdminContext) {
  return { [platformAdminContextKey as symbol]: context };
}

export function usePlatformAdminContext(): PlatformAdminContext {
  const context = inject(platformAdminContextKey);
  if (!context) throw new Error("Platform administration pages must be mounted inside the platform app");
  return context;
}

export function usePlatformAdminApi(): PlatformApi {
  return usePlatformHost<PlatformApi>().api;
}
