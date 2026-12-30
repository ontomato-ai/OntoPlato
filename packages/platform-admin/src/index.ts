export {
  createPlatformSession,
  handleAuthFailure,
  installPlatformAdmin,
  platformStandaloneRoutes,
  type PlatformAdminOptions,
  type PlatformOntologyArea,
  type PlatformSession,
} from "./start";
export { platformLocales } from "./messages";
export {
  availableGroups,
  availablePages,
  fallbackPage,
  type PlatformAccess,
  type PlatformGroup,
  type PlatformLink,
  type PlatformEntryRow,
  type PlatformNavigation,
  type PlatformPage,
} from "./navigation";
export { installPageGuard } from "./router";
export {
  PlatformBusinessError,
  createPlatformClient,
  platformApi,
  type PlatformApi,
  type PlatformClient,
  type PlatformCredential,
  type PlatformRequestContext,
  type PlatformScope,
} from "./api";
export { createPlatformI18n, mergeMessages, type PlatformI18n, type PlatformLocale, type PlatformMessages } from "./i18n";
export {
  platformHostKey,
  providePlatformHost,
  usePlatformHost,
  type PlatformPageHost,
  type PlatformPreferences,
  type PlatformTheme,
} from "./context";
export {
  loadAndApplySiteTabAppearance,
  siteTabAppearance,
  useSiteBrand,
  type SiteBrand,
  type SiteTabAppearance,
} from "./site-appearance";
