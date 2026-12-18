// The panel a module of this SDK version mounts through (overall design 3.3, 3.4): its declaration, its own context,
// the projections it composes, and the operations it offers. A panel's `panel.mjs` imports
// `definePanel` and `mountPanel` from here and writes nothing about page context, deep links, or buttons.
export { panelManifestSchema, definePanel, panelOperationId } from "@ontomato/contracts/panel-manifest";
/** Build a panel address with flat named query parameters (e.g. `panelAddress("/ontology/objects", { selected: id })`). */
export { panelAddress } from "@ontomato/contracts/panel-host";
export { copyText } from "@ontomato/foundation-ui/clipboard";
export type {
  PanelManifest,
  PanelOperation,
  PanelOperationKind,
  PanelState,
  PanelStateField,
  PanelStateOperation,
  PanelStateValue,
} from "@ontomato/contracts/panel-manifest";
export type { PageContext, PageSelection } from "@ontomato/contracts/page-context";
export type { PanelDefinitionContent } from "@ontomato/contracts/product-panels";
export type { PanelComponent, PanelMount } from "./core/panel-api";
export { mountPanel, Projection } from "./core/panel-api";
export { useProjectionSlot, useProjectionForm } from "./core/context";
export { registerHandler, handlerFor, registeredHandlers, type RegisteredHandler } from "./core/handlers";
export {
  provideEntryTargets,
  useCanOpenEntry,
  usePanelContext,
  type EntryTargetMap,
  type PanelBackHandlerRegistration,
  type PanelContext,
  type PanelCurrentUser,
  type ProjectionSlot,
} from "./core/context";
export {
  usePanelBack,
  type PanelBackHandle,
  type UsePanelBackOptions,
} from "./core/back";
export {
  usePanelFormDraft,
  type PanelFormDraftControls,
  type UsePanelFormDraftOptions,
} from "./core/form-draft";
export type { PageHeaderDraft, PageHeaderLabels } from "./core/page-header-types";
export type { AppMenuGroup, AppMenuIcon, AppMenuItem } from "./core/app-menu-types";
export type { PanelInstance } from "./core/instance";
export { applyPanelRequest } from "./core/instance";
export { defineComponentMeta } from "./core/components";
export type { ComponentCatalogue, ComponentMetadata, ComponentPort, ComponentPorts, ComponentRole } from "./core/components";
export type { PanelFormAdapter, PanelFormHandle } from "./core/forms";
/** Read a form value at a field's JSON Pointer path, and compare form values as JSON (key order ignored). */
export { valueAt, jsonValuesEqual } from "./core/form-values";
export type { PanelOperationBinding } from "./core/types";
export type { PanelProjectionRegistration, ProjectionPorts } from "./core/ports";
export type { MemberOperations, MemberOperationsState } from "./core/member-operations";
export {
  useMember, observeMemberData, useMemberOperations, useMemberOutput, useMemberParam,
  usePanelOutput, usePanelOutputs, useFormFieldSlot, useListRowSlot,
  type FormFieldSlotContext, type ListRowSlotContext, type ListRowSlotOperation,
} from "./core/member-api";
export {
  usePanelOperation,
  type PanelOperationAvailability,
  type PanelOperationContext,
  type PanelOperationHandle,
  type UsePanelOperationOptions,
} from "./core/panel-operation";
export { ElMessageBox as SdkMessageBox } from "element-plus/es/components/message-box/index";
export { savePanelFile, type PanelDownloadReceipt } from "./core/save-file";
export { usePanelNarrow, type UsePanelNarrowOptions } from "./core/panel-narrow";
export type { PanelStateStore } from "./core/state";
/**
 * The platform's icon for an application's icon key, as its navigation draws it (an unknown key draws the platform's
 * fallback): a panel shows an application by `<component :is="appIcon(key)">`, never by the key's text.
 */
export { appIcon } from "@ontomato/foundation-ui/icons";
/**
 * How an editor chooses an agent's avatar (an agent definition's `icon`, drawn by `<agent-avatar>`): it offers
 * `avatarIconOptions` on the light and dark swatches, reads a stored value with `agentAvatar` and writes one with
 * `storedAgentAvatar`.
 */
export {
  agentAvatar,
  avatarIconOptions,
  darkAvatarColorOptions,
  lightAvatarColorOptions,
  storedAgentAvatar,
} from "@ontomato/agent-shell-ui/avatar";
export { useApplicationFiles } from "./core/application-files";
export { useAgentSessionState } from "./core/agent-session-state";
