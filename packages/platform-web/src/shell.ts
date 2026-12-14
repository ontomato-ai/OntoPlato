import "element-plus/dist/index.css";
import "element-plus/theme-chalk/dark/css-vars.css";
// Design foundation shared with the workbench (type, spacing, shape, density, elevation, motion, component variables).
import "@ontomato/design-tokens/foundation.css";
import { computed, type App } from "vue";
import { brandProperties, ontomatoBrand } from "@ontomato/design-tokens";
import { useTheme } from "@ontomato/platform-core/composables/useTheme";
import { workbenchI18n, workbenchLanguage, type SupportedLocale } from "@ontomato/platform-core/i18n";
import { managerDestination } from "@ontomato/platform-shell/legacy-manager";
import { createManager, type Manager } from "./manager-context";
import { managerNavigation } from "./manager-navigation";
import type { ManagerAuthFailureStatus, ManagerCredential, ManagerDataFallbacks } from "./manager-api";
import { managerMessages, managerMessageTree } from "@ontomato/platform-core/ontology-i18n";
import {
  type PlatformPreferences,
  mergeMessages,
  type PlatformGroup,
  type PlatformLocale,
  type PlatformNavigation,
  type PlatformPage,
} from "@ontomato/platform-admin";
import { readRuntimeConfig } from "./config";
export { readRuntimeConfig } from "./config";
export { reloadOnStaleBuild } from "./stale-build";
import { serviceHome } from "./view";
import "./style.css";

/** The page's theme and language, shared by the layout, the Manager pages and the platform pages. */
type ManagerShellPreferences = PlatformPreferences;

const MANAGER_DATA_FALLBACKS: ManagerDataFallbacks = {
  noBusinessDescription: "No business description provided",
  unnamedAsset: "Unnamed asset",
};

/** Brand custom properties per theme, bound by the page on the document root. */
export const platformThemeProperties = {
  light: brandProperties(ontomatoBrand, "light"),
  dark: brandProperties(ontomatoBrand, "dark"),
} as const;

const LEGACY_SESSION_KEYS = ["ontology_manager_token", "ontology_manager_api_key"];

/**
 * The page no longer takes credentials from its URL or keeps a tab session. Old launch links lose only their tk/apiKey
 * (the rest of the query and the hash stay) and a credential left in this tab's session by the old launch is dropped,
 * never migrated.
 */
export function discardLegacyLaunchCredential() {
  for (const key of LEGACY_SESSION_KEYS) {
    try {
      window.sessionStorage.removeItem(key);
    } catch {
      // Storage unavailable: nothing was kept.
    }
  }
  const url = new URL(window.location.href);
  if (!url.searchParams.has("tk") && !url.searchParams.has("apiKey")) return;
  url.searchParams.delete("tk");
  url.searchParams.delete("apiKey");
  window.history.replaceState(window.history.state, "", `${url.pathname}${url.search}${url.hash}`);
}

/** Starts the page's theme and language once; call it before mounting anything that reads them. */
export function startShellPreferences(): ManagerShellPreferences {
  const { isDark, setTheme } = useTheme();
  const locale = workbenchI18n().global.locale;
  const language = workbenchLanguage();
  const locales = Object.keys(managerMessages);
  return {
    locales, locale,
    setLocale(value) {
      if (!locales.includes(value)) return;
      const next = value as SupportedLocale;
      locale.value = next;
      language.save?.(next);
    },
    theme: computed(() => isDark.value ? "dark" : "light"),
    setTheme,
  };
}

/**
 * The page's locales: per supported locale, the platform pages' messages and Element Plus locale plus the Manager's
 * messages, in one vue-i18n tree. Both sides must cover the same locales.
 */
export function serviceLocales(
  platformLocales: Readonly<Record<string, PlatformLocale>>
): Record<string, PlatformLocale> {
  return Object.fromEntries(
    Object.keys(managerMessages).map((locale) => {
      const platform = platformLocales[locale];
      if (!platform) throw new Error(`No platform messages for locale ${locale}`);
      return [
        locale,
        { messages: mergeMessages(platform.messages, managerMessageTree(managerMessages[locale])), element: platform.element },
      ];
    })
  );
}

export function installServiceMessages(platformLocales: Readonly<Record<string, PlatformLocale>>) {
  const i18n = workbenchI18n();
  for (const [locale, { messages }] of Object.entries(serviceLocales(platformLocales))) {
    i18n.global.mergeLocaleMessage(locale, messages);
  }
  return i18n;
}

let activeServiceManager: Manager | null = null;

/** Installs the active service manager providers onto a secondary Vue app (e.g., App Builder preview frame). */
export function installActiveServiceManager(app: App): void {
  activeServiceManager?.install(app);
}

/** The Manager pages' state for this page load, following the page's preferences and text. */
export function createServiceManager(options: {
  preferences: ManagerShellPreferences;
  i18n: { global: { t(key: string, params?: Record<string, unknown>): string } };
  credential: ManagerCredential;
  onAuthFailure: (status: ManagerAuthFailureStatus) => void;
}) {
  const { preferences, i18n } = options;
  const manager = createManager({
    apiBase: readRuntimeConfig().apiBase,
    credential: options.credential,
    theme: preferences.theme,
    locale: preferences.locale,
    translate: (key, params) => i18n.global.t(key, params ?? {}),
    dataFallbacks: MANAGER_DATA_FALLBACKS,
    onAuthFailure: options.onAuthFailure,
  });
  activeServiceManager = manager;
  return manager;
}

/** All operations and settings entries are now catalog-driven (built-in panels or E0 `kind: "native"` entries). */
export const applicationPages: readonly PlatformPage[] = [];

/**
 * The Ontology Service navigation: the Manager's groups (ontology, assets, knowledge) followed by the
 * platform administration group, in display order, and the applications' pages beside them.
 */
export function serviceNavigation(
  platformGroup: PlatformGroup,
  platformPages: readonly PlatformPage[]
): PlatformNavigation {
  const ontology = managerNavigation();
  return {
    groups: [...ontology.groups, platformGroup],
    pages: [...ontology.pages, ...platformPages, ...applicationPages],
    entries: [...ontology.entries],
  };
}

/** The root address's landing page for this deployment (see `serviceHome`). */
export function startPage() {
  return managerDestination(serviceHome(readRuntimeConfig().initialRoute));
}

/** The gateway sends old Manager documents to the root with a source marker and their original fragment. */
export function normalizeManagerEntry() {
  const url = new URL(window.location.href);
  if (!url.searchParams.has("__manager")) return;
  discardLegacyLaunchCredential();
  // The old document put its page in the hash too (`<root>/#/objects`); that address is the page, not a suffix.
  const path = window.location.hash.replace(/^#/, "");
  const target = path && path !== "/" ? managerDestination(path) : startPage();
  window.history.replaceState(window.history.state, "", url.pathname + "#" + target);
}
