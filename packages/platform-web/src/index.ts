import "./panel-runtime-setup";

export { default as PlatformShellLayout } from "./PlatformShellLayout.vue";
export { default as PlatformLayout } from "./PlatformLayout.vue";
export type { PlatformShownPage } from "./PlatformLayout.vue";
export { appAt, railApp, type PlatformAppDeclaration } from "./apps";
export { appDeclarations, type AppPartition } from "./partition";
export { startWorkbenchWeb, type WorkbenchWebOptions } from "./start";
export { startShareWeb, type ShareWebOptions } from "./share/start-share";
export { default as CreateShareLinkDialog } from "./share/CreateShareLinkDialog.vue";
export {
  createShareLink,
  createShareTransport,
  fetchShareLinkOptions,
  isShareDocumentPath,
  readShareToken,
  shareLinkUrl,
  type ShareClientTransport,
  type ShareFatalKind,
  type ShareLinkCreateInput,
  type ShareLinkCreated,
  type ShareLinkOptions,
} from "./share/share-api";
export { unknownAddressRoute } from "./panel-entries";
export { platformLayoutRoute } from "./layout-route";
export {
  discardLegacyLaunchCredential,
  installServiceMessages,
  createServiceManager,
  normalizeManagerEntry,
  platformThemeProperties,
  reloadOnStaleBuild,
  serviceLocales,
  serviceNavigation,
  applicationPages,
  startPage,
  startShellPreferences,
} from "./shell";
export { readRuntimeConfig } from "./config";
export { installAppHost } from "./app-host";
export { serviceHome } from "./view";
export { legacyAdminRoutes, managerLocation, managerViewQuery, workbenchAdminRedirects } from "./admin-routes";
export { observeRoutes } from "./observe-routes";
export { appBuilderPages, personalWorkspacePages, retiredDashboardPages, schedulePages, workbenchPages } from "./workbench-routes";
export { LEGACY_NOTICE_QUERY, legacyDashboardNotice, type LegacyDashboardNotice } from "./legacy-dashboards";

export type { NativeLayout } from "./native-layouts";
export { useApplicationCatalog } from "./catalog";
export { resolveApplicationEntry } from "@ontomato/panel-runtime";
export { installKeptPageAddressGuard } from "./kept-page-address";
export { catalogueEntryAccess, installCatalogueEntryGuard } from "./entry-access";
export {
  createBrowserLocalDraftStore,
  draftUserScope,
  platformLocalDraftStore,
  type BrowserLocalDraftStoreOptions,
} from "@ontomato/panel-runtime";
export { configurePlatformPanelRuntime } from "./panel-runtime-setup";

export { installWorkbenchContent, workbenchContent, type WorkbenchContent, type WorkbenchFixedText } from "./content";
export { installWorkbenchGuards } from "./workbench-guard";
export {
  BusinessWorkbench,
  UnifiedLayout,
  PANEL_APPLICATION_PAGE_ID,
  panelApplicationPageFeature,
  workbenchFeatures,
  readRememberedAgent,
  readRememberedSession,
} from "./features/workbench";
export {
  createManager,
  provideManager,
  useManagerClient,
  useManagerContext,
  type Manager,
  type ManagerContext,
  type ManagerOptions,
  type ManagerTheme,
} from "./manager-context";
export type { ManagerAuthFailureStatus, ManagerCredential, ManagerDataFallbacks } from "./manager-api";
export { managerRoutes, managerStandaloneRoutes } from "./manager-routes";
export {
  managerGroups,
  managerNavigation,
  managerPaths,
  type ManagerEntryRow,
  type ManagerNavigationGroup,
  type ManagerNavigationPage,
} from "./manager-navigation";
