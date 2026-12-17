import type { Component, ComputedRef, InjectionKey } from "vue";
import type { Router } from "vue-router";
import type { PageComposerRequest, ServePageComposer } from "@ontomato/agent-shell-ui";
import type {
  PanelHumanOperationDispatchResponse,
  PanelOperationConfirmationResult,
  PanelUseRef,
} from "@ontomato/contracts/panel-agent";
import type { RuntimeJsonValue } from "@ontomato/contracts/agent-runtime-values";
import type { PanelCandidateOperationSource } from "@ontomato/contracts/panel-host";
import type { PanelDeepLinkStateValue } from "@ontomato/contracts/panel-manifest";
import type { ApplicationPanelUse } from "@ontomato/contracts/product-panels";
import type { PanelObjectChange } from "./host/panel-host";

export type PanelRuntimeThemeMode = "light" | "dark";

export interface ConfirmPanelIntentOptions {
  onConfirmed?: () => void;
  skipDialog?: boolean;
  appendTo?: HTMLElement;
  beforeDispatch?: () => Promise<void> | void;
  onDispatched?: (response: PanelHumanOperationDispatchResponse) => void;
}

export type ConfirmPanelIntentFn = (
  scope: PanelUseRef | PanelCandidateOperationSource,
  intentId: string,
  changed?: (change: PanelObjectChange) => void,
  admit?: (operationId: string) => void,
  options?: ConfirmPanelIntentOptions,
) => Promise<PanelOperationConfirmationResult>;

export type PanelNavigatorFactory = (
  router: Router,
  beside?: (address: string) => void,
) => (path: string) => Promise<void>;

export interface ApplicationPreviewFrameHostPort {
  readonly component: Component;
  readonly hostKey: InjectionKey<{ readonly frameState: ComputedRef<Record<string, PanelDeepLinkStateValue>> }>;
  readonly loadingPlaceholder: Component;
  entryInputs(
    use: ApplicationPanelUse,
    frameState?: Record<string, PanelDeepLinkStateValue>,
  ): Readonly<Record<string, RuntimeJsonValue>>;
}

/**
 * Upper-layer (Layer 3 `platform-web`) ports injected into `@ontomato/panel-runtime` (Layer 2A):
 * routing, navigation, conversation-beside presentation, theme mode, operation confirmation,
 * page composer expansion, and application preview frame rendering.
 */
export interface PanelRuntimeHostPorts {
  router(): Router;
  themeMode(): PanelRuntimeThemeMode;
  confirmPanelIntent: ConfirmPanelIntentFn;
  expandDeclaredComposer(entry: PageComposerRequest): void | Promise<void>;
  servePageComposer: ServePageComposer;
  createNavigator: PanelNavigatorFactory;
  /**
   * Synchronous, reactive check of whether the current reader can open a platform entry address
   * (backed by the loaded navigation catalogue's `entryPaths` on Web).
   */
  canOpenEntry?(address: string): boolean;
  /** Optional authorization scope key override for client caches (used by guest share hosts). */
  authScopeKey?(): string;
  applicationPreviewFrame?: ApplicationPreviewFrameHostPort;
}

const EXTERNAL_LINK_PROTOCOL = /^(?:https?:|mailto:|tel:)/i;

let registeredHostPorts: PanelRuntimeHostPorts | null = null;

export function configurePanelRuntimeHost(ports: PanelRuntimeHostPorts): void {
  registeredHostPorts = ports;
}

export function getPanelRuntimeHost(): PanelRuntimeHostPorts {
  if (!registeredHostPorts) {
    throw new Error("Panel runtime host ports are not configured (call configurePanelRuntimeHost during platform startup)");
  }
  return registeredHostPorts;
}

export function optionalPanelRuntimeHost(): PanelRuntimeHostPorts | null {
  return registeredHostPorts;
}

/**
 * Checks whether a target address can be opened by the current reader using the configured platform host port.
 * External links (`http:`, `https:`, `mailto:`, `tel:`) remain openable; blank or protocol-relative paths do not.
 * Defaults to `true` when no platform host port is configured (e.g. isolated component tests).
 */
export function canOpenEntryAddress(address: string | null | undefined): boolean {
  const trimmed = typeof address === "string" ? address.trim() : "";
  if (!trimmed) return false;
  if (EXTERNAL_LINK_PROTOCOL.test(trimmed)) return true;
  if (!trimmed.startsWith("/") || trimmed.startsWith("//")) return false;
  return registeredHostPorts?.canOpenEntry ? registeredHostPorts.canOpenEntry(trimmed) : true;
}
