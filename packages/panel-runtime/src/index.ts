export { default as PanelHost } from "./host/PanelHost.vue";

export {
  codedPanelTarget,
  createPanelOverlayRoot,
  isPanelMountCancelledError,
  isTransientTransportFailure,
  newPanelInstanceName,
  panelHostKey,
  PanelMountCancelledError,
  panelUnavailable,
  PanelPersonalStateReadError,
  panelOverlayContainerKey,
  platformCurrentUserKey,
  usePanelHostPort,
  usePanelInstance,
  type DefinitionChanged,
  type CodedPanelTarget,
  type DirectPanelMount,
  type DirectPanelRun,
  type HostedPanelSource,
  type PanelHostState,
  type PanelHostLabels,
  type PanelHostPort,
  type PanelInstanceOptions,
  type PanelInstanceView,
} from "./host/panel-instance";

export {
  adoptPanelStyle,
  PanelStyleOutsideError,
  scopedPanelStyle,
  splitCodedPanelHtml,
} from "./host/panel-content";

export {
  createPanelBackController,
  hasOpenOverlay,
  hasPlatformPreviousPage,
  installPanelBackPopStateListener,
  type PanelBackController,
  type PanelBackControllerOptions,
  type PanelBackHandlerRegistration,
  type PlatformBackHistoryContext,
} from "./host/panel-back";

export * from "./host/panel-host";
export * from "./host/shared-panel-host";
export * from "./host/panel-module";
export * from "./host/panel-definition-cache";
export * from "./host/panel-live-reads";
export * from "./host/panel-preview";
export * from "./host/panel-preview-frame";
export * from "./host/domain-component";
export * from "./host/application-assets";
export * from "./host/local-draft-store";
export * from "./host/panel-session-runs";

export {
  canOpenEntryAddress,
  configurePanelRuntimeHost,
  getPanelRuntimeHost,
  type ApplicationPreviewFrameHostPort,
  type ConfirmPanelIntentFn,
  type ConfirmPanelIntentOptions,
  type PanelNavigatorFactory,
  type PanelRuntimeHostPorts,
  type PanelRuntimeThemeMode,
} from "./host-ports";

export {
  getPanelSdkCatalog,
  hasPanelSdkCatalog,
  registerPanelSdkCatalog,
  type OfficialSdkModuleLoaders,
  type OfficialSdkModuleSpecifier,
  type PanelSdkCatalogPort,
} from "./sdk-catalog";

export { useDataStateLabels } from "./core/data-state-labels";
export {
  provideUnsavedChanges,
  useLeaveConfirmation,
  useOptionalLeaveConfirmation,
  useUnsavedChanges,
  type LeaveConfirmation,
  type UnsavedChanges,
  type UnsavedChangesCheck,
} from "@ontomato/foundation-ui/unsaved-changes";
