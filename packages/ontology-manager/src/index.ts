export type { ManagerAuthFailureStatus, ManagerCredential, ManagerDataFallbacks } from "./api";
export {
  createManager,
  provideManager,
  type Manager,
  type ManagerContext,
  type ManagerOptions,
  type ManagerTheme,
} from "./context";
export { managerRoutes, managerStandaloneRoutes } from "./routes";
export {
  managerGroups,
  managerNavigation,
  managerPaths,
  type ManagerEntryRow,
  type ManagerNavigationGroup,
  type ManagerNavigationPage,
} from "./navigation";
