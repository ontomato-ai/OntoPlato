import type { Ref } from "vue";
import type { RuntimeJsonValue } from "@ontomato/contracts/agent-runtime-values";
import type {
  BlockedUnsavedForm,
  FormFillOutcome,
  FormFillRequestInput,
  PageActionOutcome,
  PageActionRequestInput,
} from "@ontomato/contracts/agent-presentation";
import type { PageContext } from "@ontomato/contracts/page-context";
import type { PanelCurrentUser } from "@ontomato/contracts/panel-host";
import type { PanelObjectIdentity, PanelOperation, PanelThemeOverrides } from "@ontomato/contracts/panel-manifest";
import type { PanelCompletedOperation, PanelOperationAffected } from "@ontomato/contracts/panel-operations";
import type { ApplicationEntryMenu, CurrentApplicationEntry } from "@ontomato/contracts/product-panels";
import type { AppMenuGroup } from "@ontomato/foundation-ui/navigation";

/** An instance's deep-linkable state as the host carries it. */
export type PanelHostState = Record<string, RuntimeJsonValue>;

/**
 * Registration for a panel-local back/close step (such as a `TwoPaneLayout` entering detail in switch or narrow mode).
 * The host owns browser history, Escape handling, and the unified unsaved-changes guard so layouts never compete with
 * dialogs, router history, or each other.
 */
export interface PanelBackHandlerRegistration {
  /** Whether closing this overlay/detail should push a browser history entry so browser Back invokes `onBack`. */
  readonly pushHistory?: boolean;
  /**
   * Optional layer-specific dirty check (for example a scoped sub-editor that only discards specific forms on close).
   * When omitted, the host falls back to the whole panel's `isDirty()`.
   */
  readonly isDirty?: () => boolean;
  /** Invoked by the host on browser Back or Escape (only after the host's unified unsaved-changes guard passes). */
  readonly onBack: () => void;
}

/**
 * Raised when a panel's host or overlay root is detached while its component is still preparing to mount.
 * This is a normal lifecycle cancellation (tab switch, dialog close, route change), never a runtime or asset failure.
 */
export class PanelMountCancelledError extends Error {
  readonly cancelled = true;
  constructor(message = "The panel was removed before its component mounted") {
    super(message);
    this.name = "PanelMountCancelledError";
  }
}

export function isPanelMountCancelledError(failure: unknown): failure is PanelMountCancelledError {
  return failure instanceof PanelMountCancelledError
    || (failure instanceof Error && failure.name === "PanelMountCancelledError");
}

/** What the host hands a panel's instance: where it is, what its address asks for, and where it reports. */
export interface DirectPanelRun {
  overlayRoot?: HTMLElement;
  windowOverlayRoot?: HTMLElement;
  overlayContainer?: () => HTMLElement | null | undefined;
  shown?: () => boolean;
  /** Output names wired by the parent of a placed panel. */
  readonly boundOutputs?: ReadonlySet<string>;
  /** The page's registration key. */
  pageKey: string;
  /** The instance's address, with its state, as the reader and a message see it. */
  url: () => string;
  label: () => string;
  /** The initial state supplied by the address, the entry and live state. */
  initial: PanelHostState;
  /**
   * Its deep-linkable state, as it holds it at the address it was told last: the host carries it into the address, and
   * ignores a report for an address it has since replaced. The first report says the instance runs.
   */
  state(state: PanelHostState, fromAddress: string): void;
  context(context: PageContext): void;
  operations(operations: readonly PanelOperation[]): void;
  dirty(dirty: boolean): void;
  /** The panel cannot run, and why. */
  failed(reason: unknown): void;
  /**
   * The placement's theme, for a panel another panel places: the host lays it over the placed panel's own theme on the
   * placed panel's element, so this placement's values win over the panel's.
   */
  theme?: PanelThemeOverrides;
  /**
   * Only for an application's frame panel: the entry the platform resolved for this address, the menu the same answer
   * gave, and where the entry's content goes. Absent, the panel is not running as a frame.
   */
  currentEntry?: {
    /** The entry shown now; it changes when the reader opens another entry of the application, the frame staying. */
    readonly entry: Readonly<Ref<CurrentApplicationEntry>>;
    /** The resolution's menu (its groups and the reader's visible entries), the same answer that admitted the entry. */
    readonly menu: Readonly<Ref<ApplicationEntryMenu>>;
    /**
     * Optional host-supplied menu groups for hybrid built-in applications that still mix panel entries and native pages
     * inside one menu; absent for pure panel applications, which read `menu` directly.
     */
    readonly hostMenu?: Readonly<Ref<readonly AppMenuGroup[] | null>>;
    /** Puts the content instance the host admitted and runs into `element`; never a new one. */
    place(element: HTMLElement): { dispose(): void };
  };
  /**
   * Current application frame state for content panels rendered inside a framed application (or beside a conversation
   * with a `frame` segment in the address).
   */
  frameState?: () => Readonly<Record<string, RuntimeJsonValue>> | undefined;
  /** Registers a panel-local back/close step (LIFO) with the host's history and Escape coordinator. */
  registerBackHandler?: (registration: PanelBackHandlerRegistration) => () => void;
  /** Leaves the current detail page via browser history when an in-platform previous page exists, else falls back to `fallback`. */
  navigateBack?: (fallback: string, navigate: (address: string) => Promise<void>) => Promise<void>;
  /** Unified host confirmation for leaving unsaved edits (danger confirm button, Cancel focused by default). */
  confirmLeaveUnsaved?: () => Promise<boolean>;
  /** Current signed-in user's public display info; null in editions without sign-in. */
  currentUser?: () => PanelCurrentUser | null;
}

/** A started panel instance, as its host drives it. */
export interface DirectPanelMount {
  /** The address changed outside the instance (the reader went back, a link was followed): its state follows. */
  address(url: string): void;
  /** Reads the instance's live public state, including fields that are absent from the address. */
  publicState(): Readonly<Record<string, RuntimeJsonValue>>;
  /** Synchronously returns dirty forms (mounted or stashed, local or nested) affected by a proposed state patch. */
  findBlockedForms?(patch: Readonly<Record<string, RuntimeJsonValue>>): readonly BlockedUnsavedForm[];
  /** Checks whether an agent state patch would affect any dirty form (waiting for in-flight auto-saves first). */
  checkAgentStateChange?(
    patch: Readonly<Record<string, RuntimeJsonValue>>,
  ): Promise<{ readonly ok: true } | { readonly ok: false; readonly blockedForms: readonly BlockedUnsavedForm[] }>;
  /** Guards and commits a panel state change before mutating state. */
  requestStateChange?(
    patch: Readonly<Record<string, RuntimeJsonValue>>,
    options?: { readonly source?: "human" | "agent" | "auto" },
  ): Promise<
    | { readonly ok: true; readonly changed: boolean }
    | { readonly ok: false; readonly reason: "cancelled" | "blocked_unsaved" | "skipped_auto"; readonly blockedForms: readonly BlockedUnsavedForm[] }
  >;
  /** State field names bound to an embedded AgentChat's viewed session (including nested panels). */
  sessionStateKeys?(): ReadonlySet<string>;
  /** Updates any declared public state fields in place (including non-deepLink fields), without reload or writes. */
  setState?(
    patch: Readonly<Record<string, RuntimeJsonValue>>,
    options?: { readonly preserveSessionBinding?: boolean },
  ): void;
  /** Objects it may show changed: it reads again what it shows of them. */
  refresh(target: PanelObjectIdentity | null, affected?: PanelOperationAffected, operation?: PanelCompletedOperation): void;
  /** Projections it places have newer definitions or changed access: it reads them again. */
  projectionsChanged(projections: readonly { id: string; revision?: number }[]): void;
  /** Whether its reads may run: not while its page is out of the reader's view. */
  activate(active: boolean): void;
  invoke(id: string, input?: Readonly<Record<string, unknown>>): Promise<unknown>;
  fillForm?(request: FormFillRequestInput): Promise<FormFillOutcome>;
  executeAction?(request: PageActionRequestInput): Promise<PageActionOutcome>;
  snapshotMeta?(): {
    readonly panelInstanceId?: string;
    readonly memberInstances?: Readonly<Record<string, string>>;
    readonly entryInstances?: Readonly<Record<string, string>>;
    readonly formRevisions?: Readonly<Record<string, string>>;
    readonly checkedKeys?: Readonly<Record<string, readonly string[]>>;
  };
  isLoading?(): boolean;
  dispose(): void;
}
