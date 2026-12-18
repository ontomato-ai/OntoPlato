/*
 * The panel runtime's direct-execution surface: the platform runs a panel's module through `panelModuleFor`,
 * whose `mountPanel` mounts the panel's component with an instance that reads each member's data through the
 * platform's read port.
 */
export type { DirectPanelMount, DirectPanelMountOptions } from "./core/direct-mount";
export {
  createDirectPanelInstance, type DirectPanelInstance, type DirectPanelInstanceOptions, type DirectProjectionReadOptions,
  type MemberDataState, type MemberReadyData, type PanelOperationAffected,
  type PanelMemberReadRequest, PanelMemberUnavailable, PanelNavigationRefused, type MemberPlacing, type NestedPanelMount,
} from "./core/direct";
export {
  isPanelMountCancelledError,
  PanelMountCancelledError,
  panelModuleFor,
  type DirectPanelComponentPort,
  type DirectPanelModuleExports,
} from "./core/direct-run";
export { memberComponentId } from "./core/projection-element";
export { panelHumanOperations, type ConfirmPanelOperation, type PanelHumanOperations } from "./core/human-operations";
export type { PlatformRequests } from "./core/platform-objects";
export { useApplicationFiles } from "./core/application-files";
export type { ApplicationFilesClient, ApplicationFileMetadata, ApplicationFileSource, ApplicationFileWriteOptions, ApplicationResourceAccess } from "@ontomato/contracts/application-files";
export { useAgentSessionState } from "./core/agent-session-state";
export type { AgentSessionState, AgentSessionStateClient } from "@ontomato/contracts/agent-session-state";
export { readProjectionForRender } from "./core/platform-requests";

export * from "./core/member-api";
export * as memberSdk from "./core/member-api";
export {
  computeDraftBaselineHash,
  createMemoryLocalDraftStore,
  localDraftStoreKey,
  objectDraftKey,
  objectDraftPrefix,
  stripSecretDraftValues,
  typeDraftKey,
  useLocalDraftStore,
  type PanelLocalDraftRecord,
  type PanelLocalDraftStore,
} from "./core/local-drafts";
export {
  usePanelOperation,
  type PanelOperationAvailability,
  type PanelOperationContext,
  type PanelOperationHandle,
  type UsePanelOperationOptions,
} from "./core/panel-operation";
export {
  panelPreviewHostKey,
  usePanelPreviewHost,
  type AppPreviewContext,
  type AppPreviewSelectionItem,
  type AppPreviewStatus,
  type AppPreviewStatusPayload,
  type PanelPreviewHost,
  type PanelPreviewMountHandle,
  type PanelPreviewOutcome,
  type PanelPreviewRequest,
} from "./core/panel-preview";
export { getPanelSdkCatalog } from "./sdk-catalog";
export function preloadCatalogueComponents(ids: readonly string[]): Promise<void> {
  return getPanelSdkCatalog().preloadCatalogueComponents(ids);
}
import { getPanelSdkCatalog } from "./sdk-catalog";
