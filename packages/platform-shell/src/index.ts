// The page gutter every frame and page references (DESIGN.md "Page applications"): loaded with the shell, so the
// class is there wherever a page shows.
import "./page.css";

export { default as PlatformShell } from "./PlatformShell.vue";
export { default as PlatformRail } from "./PlatformRail.vue";
export { default as PlatformAccountMenu } from "./PlatformAccountMenu.vue";
export { AppMenu, AppPanelPages } from "@ontomato/foundation-ui/navigation";
export { default as PageLoadingPlaceholder } from "./PageLoadingPlaceholder.vue";
export { default as PlatformPageHeader } from "./PlatformPageHeader.vue";
export { default as PlatformTabs } from "./PlatformTabs.vue";
export { default as PlatformBrandMark } from "./PlatformBrandMark.vue";
export { appIcon, ApplicationIconPicker, curatedIcon, hasAppIcon, resolveIcon } from "@ontomato/foundation-ui/icons";
export { platformPath, platformRoutes } from "./routes";
export { openApplicationKey } from './application-opening';
export {
  hasPageActions,
  providePageActions,
  usePageActions,
  type PlatformPageAction,
  type PlatformPageActions,
  type PlatformPageDraft,
} from "./page-actions";
export { provideApplicationFrame, useApplicationFrame } from "./app-frame";
export {
  applyTheme, composeThemes, provideApplicationTheme, themeProperties, useApplicationTheme, useAppTheme, type ThemeMode,
} from "@ontomato/foundation-ui/theme";
export { platformApplicationNameKey, platformPageAccessKey, useApplicationName, usePageAccess } from "./page-access";
export {
  pageAdmissionKey,
  pilotPageKey,
  usePageAdmission,
  usePilotPage,
  type PageAdmissionChecker,
  type PageAdmissionResult,
  type PilotPage,
  type PilotPageRegistry,
  type PilotPageResolver,
} from "./pilot-pages";
export { confirmDanger, confirmUnsavedSwitch, type UnsavedSwitchDecision } from "@ontomato/foundation-ui/overlay";
export {
  provideUnsavedChanges,
  useLeaveConfirmation,
  useOptionalLeaveConfirmation,
  useUnsavedChanges,
  type LeaveConfirmation,
  type UnsavedChanges,
  type UnsavedChangesCheck,
} from "@ontomato/foundation-ui/unsaved-changes";
export type {
  AppMenuGroup,
  AppMenuIcon,
  AppMenuItem,
  PlatformAccount,
  PlatformApp,
  PlatformBrand,
  PlatformIcon,
  PlatformPanelGroup,
  PlatformPanelPage,
  PlatformPreferences,
  PlatformRailSection,
  PlatformShellLabels,
  PlatformShortcutReadFailure,
} from "./types";
