import type { ConversationDisplay } from "./conversation-display";
import type { ShellPanelOperationsPort } from "./types";
import { inject, onBeforeUnmount, onMounted, reactive, type InjectionKey, type Ref, type Slot } from "vue";
import type { AgentPendingQuestion } from "@ontomato/contracts/agent-channel";
import { classifyPanelOperationDispatch, type PanelHumanOperationDispatchResponse, type PanelQuestionSettlement } from "@ontomato/contracts/panel-agent";
import type { PageActionConfirmedDispatchResult } from "@ontomato/contracts/agent-presentation";
import type { RuntimeArtifact } from "@ontomato/contracts/agent-runtime-artifacts";
import type {
  ArtifactRendererOverride,
  ObserveTaskProcess,
  OpenArtifact,
  ShellLabels,
  ToolRendererOverride,
} from "./types";

export interface ShellContext {
  labels: Ref<ShellLabels>;
  workspaceId?: string | null;
  /** Registered AgentChat observes each card through its own member data read. */
  observeTaskProcess?: ObserveTaskProcess;
  artifactRenderers: Ref<readonly ArtifactRendererOverride[]>;
  toolRenderers: Ref<readonly ToolRendererOverride[]>;
  /** Host slots for business actions and artifact customization. */
  slots: {
    artifactActions?: Slot;
    artifactLink?: Slot;
    artifact?: Slot;
    messageActions?: Slot;
  };
  resolveArtifact(runId: string, path: string): Promise<RuntimeArtifact | null>;
  /** A file already shown by the host next to its input can leave only its label in the reply. */
  inlineArtifactAlreadyShown?: (runId: string, path: string) => boolean;
  /** Changes whenever a run registers new artifacts, so unresolved references retry. */
  artifactRevision: Ref<number>;
  readArtifact(artifact: RuntimeArtifact): Promise<Blob>;
  openArtifact(open: OpenArtifact, parentKey?: string): void;
  openArtifactKey: Ref<string | null>;
  /** Names the shown file by a reply link's title when it is still titled by its file name. */
  nameOpenArtifact(key: string, title: string): void;
  /** Opens an in-app page link beside the conversation, or null when the host does not recognise the address. */
  pageLink(href: string): (() => void) | null;
  /** Continue the current conversation from an explicit artifact action. */
  continueConversation?: (message: string) => Promise<void>;
  /** The questions the conversation's agents asked the reader, answered from the panel over each of its composers. */
  questions: ShellQuestions;
}

export interface ShellQuestions {
  /** Every question asked of the reader that has no answer yet, as the conversation's host reports it. */
  pending: Readonly<Ref<readonly AgentPendingQuestion[]>>;
  /** A message of the conversation is on its way; an answer waits until it has arrived. */
  sending: Readonly<Ref<boolean>>;
  /**
   * Sends the reader's answer to one question; resolves to whether it was delivered. `selectedOption` is the zero-based
   * index of the option the reader picked, and absent for the reader's own words: only the pick itself says which option
   * was chosen, never the text, the default or another party's answer.
   */
  answer(requestId: string, answer: string, selectedOption?: number): Promise<boolean>;
  view: QuestionView;
}

/** The reader's unsent answer to one question: the option picked (its index, or the reader's own answer) and that text. */
export interface QuestionDraft {
  choice: number | "other" | null;
  other: string;
}

/**
 * What the reader does with the questions on this page, shared by the panels over the conversation's composers (the
 * conversation's own and a full page's): whether the panel is open and on which question, the unsent drafts, and the
 * questions skipped here. None of it is sent or kept, so a reload lists every unanswered question again.
 */
export interface QuestionView {
  open: boolean;
  current: string | null;
  drafts: Record<string, QuestionDraft>;
  skipped: string[];
}

export function shellQuestions(
  pending: ShellQuestions["pending"],
  sending: ShellQuestions["sending"],
  answer: ShellQuestions["answer"],
): ShellQuestions {
  return {
    pending,
    sending,
    answer,
    view: reactive<QuestionView>({ open: true, current: null, drafts: {}, skipped: [] }),
  };
}

/** The message whose Markdown is rendering; artifact references resolve within its run. */
export interface MessageContext {
  runId: string;
}

export const shellContextKey: InjectionKey<ShellContext> = Symbol("agent-shell");
export const promptRefillKey: InjectionKey<(text: string) => void> = Symbol("agent-shell-prompt-refill");
export const messageContextKey: InjectionKey<Ref<MessageContext>> = Symbol("agent-shell-message");
/** Markdown drawn as the artifact in a panel: nested attachment cards are not the panel chrome's download target. */
export const panelArtifactContentKey: InjectionKey<Readonly<Ref<boolean>>> = Symbol("agent-shell-panel-artifact-content");

/**
 * The persistent page-pane element (`contain: layout`) that stays mounted while the pane navigates between pages, so
 * panel overlays and cross-panel toasts belong to the pane rather than a single route instance.
 */
export const pagePaneElementKey: InjectionKey<Readonly<Ref<HTMLElement | null>>> = Symbol("page-pane-element");

/** Artifact overrides can use the conversation capability even through a renderer wrapper. */
export function useConversationContinuation() {
  return inject(shellContextKey, undefined)?.continueConversation;
}

/**
 * Where the side's outlet reports its own form (beside the conversation, or over it on a narrow screen): the outlet's
 * style decides it, and the display reads it from there instead of repeating the breakpoint.
 */
export const displayPlacementKey: InjectionKey<(probe: () => "side" | "overlay") => () => void> = Symbol("display-placement");

/** Reports the outlet's own form while `element` is mounted: fixed over the conversation is the overlay. */
export function useDisplayPlacement(element: Ref<HTMLElement | null>) {
  const place = inject(displayPlacementKey, null);
  let release: (() => void) | undefined;
  onMounted(() => {
    release = place?.(() => (getComputedStyle(element.value!).position === "fixed" ? "overlay" : "side"));
  });
  onBeforeUnmount(() => release?.());
}

const SETTLED_CONFIRMATION_CODES = new Set([
  "COMPLETED_IN_DRAWER",
  "USER_CANCELLED",
  "PAGE_VALUES_CHANGED",
  "ALREADY_DISPATCHED",
]);

/** Diagnostic only: the server owns the reader-facing text for this code and writes it in the reader's language. */
const PAGE_VALUES_CHANGED_MESSAGE = "The reader changed the values on the page before confirming.";

function formatLocalDispatchReceipt(dispatched: PageActionConfirmedDispatchResult): string {
  const codePrefix = !dispatched.ok && dispatched.code ? `${dispatched.code}: ` : "";
  const staleHint = !dispatched.ok && dispatched.reason === "stale"
    && !/observe_display|re-observe|reobserve/i.test(dispatched.message)
    ? " Page content has changed; re-observe the current page before continuing."
    : "";
  const savedSuffix = !dispatched.ok && dispatched.savedFields?.length
    ? ` (savedFields: ${dispatched.savedFields.join(", ")})`
    : "";
  return dispatched.ok
    ? `[intent=${dispatched.intentId}: executed - ${dispatched.summary}]`
    : `[intent=${dispatched.intentId}: ${dispatched.reason} - ${codePrefix}${dispatched.message}${staleHint}${savedSuffix}]`;
}

function formatServerDispatchReceipt(response: PanelHumanOperationDispatchResponse): string {
  const classified = classifyPanelOperationDispatch(response);
  if (classified.kind === "executed") {
    return `[intent=${response.intentId}: executed - ${classified.summary}]`;
  }
  if (classified.kind === "partial") {
    const savedSuffix = classified.savedFields?.length ? ` (savedFields: ${classified.savedFields.join(", ")})` : "";
    return `[intent=${response.intentId}: partial - ${classified.code}: ${classified.summary}${savedSuffix}]`;
  }
  if (classified.kind === "unknown") {
    return `[intent=${response.intentId}: unknown - ${classified.code}: ${classified.message}]`;
  }
  return `[intent=${response.intentId}: failed - ${classified.code}: ${classified.message}]`;
}

/** Use the mounted page's prepared operation or frozen server intent when the reader answers its confirmation. */
export function displayQuestions(
  base: ShellQuestions,
  display: () => ConversationDisplay | null,
  sessionId: () => string | null,
  panelOperations?: ShellPanelOperationsPort,
  hooks?: { readonly onSettled?: (message?: string, settlement?: PanelQuestionSettlement) => void },
): ShellQuestions {
  const notifySettled = (message?: string, settlement?: PanelQuestionSettlement) =>
    settlement ? hooks?.onSettled?.(message, settlement) : hooks?.onSettled?.(message);
  const fallbackSettlement = (code: string, message: string, outcome?: PanelQuestionSettlement["outcome"]): PanelQuestionSettlement => ({
    status: code === "COMPLETED_IN_DRAWER" ? "executed"
      : code === "USER_CANCELLED" ? "cancelled"
        : code === "PAGE_VALUES_CHANGED" || code === "FORM_CONFIRMATION_STALE" ? "changed"
          : code === "PANEL_CONFIRMATION_EXPIRED" ? "expired" : "unknown",
    code, message,
    ...(outcome !== undefined && { outcome }),
  });
  return {
    ...base,
    async answer(requestId, answer, selectedOption) {
      const current = display();
      const bound = await current?.waitPendingActionConfirmation(requestId);
      const sameSession = bound ? bound.sessionId === sessionId() : false;
      const samePage = Boolean(
        bound
        && current
        && sameSession
        && current.page.value?.instance === bound.pageInstance
        && current.pageInstanceId.value === bound.pageInstanceId,
      );

      if (selectedOption === 1) {
        // 1. Live entry is still open on the page and the user modified values -> execute neither version, post a
        // display-only notice, close the confirmation, and never wake the agent.
        if (bound && sameSession && bound.confirmation.hasLiveValueChanged?.()) {
          const reason = { code: "PAGE_VALUES_CHANGED", message: PAGE_VALUES_CHANGED_MESSAGE };
          let settledMessage = PAGE_VALUES_CHANGED_MESSAGE;
          if (panelOperations?.cancelPendingQuestionIntent) {
            const checked = await panelOperations.cancelPendingQuestionIntent(requestId, reason).catch(() => undefined);
            if (checked && "message" in checked && typeof checked.message === "string" && checked.message)
              settledMessage = checked.message;
          } else {
            await bound.confirmation.cancel(reason).catch(() => undefined);
          }
          bound.confirmation.release?.();
          notifySettled(settledMessage, { status: "changed", code: "PAGE_VALUES_CHANGED", message: settledMessage });
          return true;
        }

        // 2. Live mounted entry is still valid (or local-only confirmation) -> execute through component handler so
        // local component state settles cleanly.
        if (
          bound
          && samePage
          && (bound.confirmation.localOnly || (bound.confirmation.isEntryMounted?.() !== false && bound.confirmation.isStillValid().ok))
        ) {
          const dispatched = await bound.confirmation.dispatch();
          if (!dispatched.ok && dispatched.code && SETTLED_CONFIRMATION_CODES.has(dispatched.code)) {
            notifySettled(dispatched.message, fallbackSettlement(dispatched.code, dispatched.message));
            return true;
          }
          return base.answer(requestId, `${answer} ${formatLocalDispatchReceipt(dispatched)}`, selectedOption);
        }

        // 3. Entry closed, unmounted, rebuilt, or navigated away -> execute the frozen server-side intent directly.
        if (!bound?.confirmation.localOnly && panelOperations?.dispatchPendingQuestionIntent) {
          const result = await panelOperations.dispatchPendingQuestionIntent(requestId);
          if (result.kind === "not-panel-operation") {
            return base.answer(requestId, answer, selectedOption);
          }
          bound?.confirmation.release?.();
          if (result.kind === "already-settled") {
            notifySettled(result.message, {
              status: result.status, code: result.code, message: result.message,
              ...(result.outcome !== undefined && { outcome: result.outcome }),
            });
            return true;
          }
          if (
            result.response.kind === "dispatched"
            && result.response.outcome?.kind === "success"
            && result.response.outcome.affected
          ) {
            current?.refreshObjects({ target: null, affected: result.response.outcome.affected });
          }
          return base.answer(requestId, `${answer} ${formatServerDispatchReceipt(result.response)}`, selectedOption);
        }

        // 4. Fallback for local-only confirmations whose entry closed or hosts without server dispatch port.
        if (bound) {
          if (!samePage) {
            const reason = "The page or conversation changed after confirmation was requested. Page content has changed; re-observe the current page before continuing.";
            await bound.confirmation.cancel({ code: "FORM_CONFIRMATION_STALE", message: reason }).catch(() => undefined);
            return base.answer(
              requestId,
              `${answer} [intent=${bound.confirmation.intentId}: stale - ${reason}]`,
              selectedOption,
            );
          }
          const dispatched = await bound.confirmation.dispatch();
          if (!dispatched.ok && dispatched.code && SETTLED_CONFIRMATION_CODES.has(dispatched.code)) {
            notifySettled(dispatched.message, fallbackSettlement(dispatched.code, dispatched.message));
            return true;
          }
          return base.answer(requestId, `${answer} ${formatLocalDispatchReceipt(dispatched)}`, selectedOption);
        }
        return base.answer(requestId, answer, selectedOption);
      }

      // Declining or replying without approving settles the pending confirmation cleanly.
      const cancelReason = { code: "USER_CANCELLED", message: "User declined confirmation." };
      if (panelOperations?.cancelPendingQuestionIntent) {
        const checked = await panelOperations
          .cancelPendingQuestionIntent(requestId, cancelReason)
          .catch(() => ({ stale: false as const }));
        if ("kind" in checked && checked.kind === "already-settled") {
          bound?.confirmation.release?.();
          const settlement = checked.status && checked.code && checked.message
            ? { status: checked.status, code: checked.code, message: checked.message, ...(checked.outcome !== undefined && { outcome: checked.outcome }) }
            : checked.code && checked.message ? fallbackSettlement(checked.code, checked.message) : undefined;
          notifySettled(checked.message, settlement);
          return true;
        }
        if (checked.stale) {
          bound?.confirmation.release?.();
        } else if (bound) {
          await bound.confirmation.cancel(cancelReason).catch(() => undefined);
        }
        return base.answer(requestId, answer, selectedOption);
      }
      if (bound) {
        await bound.confirmation.cancel(cancelReason).catch(() => undefined);
      }
      return base.answer(requestId, answer, selectedOption);
    },
  };
}
