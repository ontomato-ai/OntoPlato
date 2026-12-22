import type { AttachmentTray } from "./composer-attachments";
import type { ShellContext } from "./context";
import type { ConversationDisplay } from "./conversation-display";
import { inject, type Component, type InjectionKey } from "vue";
import type { DefaultAgent } from "@ontomato/contracts/default-agent";
import type { ArtifactActionsSlotScope, ArtifactRendererOverride, ConversationArtifacts, ShellFeedbackPort, ShellPanelOperationsPort } from "./types";

export interface PanelChatSendErrorOwner {
  clear(): void;
  fail(reason: unknown, fallbackCode?: string): void;
}

/** Authenticated artifact access and page services for mounted conversation components. */
export interface PanelChatHost {
  artifacts: ConversationArtifacts;
  /** Available on authenticated hosts that support message feedback. */
  feedback?: ShellFeedbackPort;
  panelOperations?: ShellPanelOperationsPort;
  /** The native host's links to pages outside the paired conversation display. */
  pageLinks?: ShellContext["pageLink"];
  /** Native artifact renderers used when a member supplies no override of its own. */
  artifactRenderers?: readonly ArtifactRendererOverride[];
  /** Business actions the host shows with every artifact when the conversation member does not fill its own slot. */
  artifactActions?: Component<ArtifactActionsSlotScope>;
  display?: () => ConversationDisplay | null;
  shown?: () => boolean;
  /** Optional application entry default agent used when a projection declares `agent: "page-default"`. */
  defaultAgent?: DefaultAgent;
  /** Returns true only while hosted in a full-page conversation (not beside a paired page, embedded, or in a drawer). */
  showStarterPrompts?: () => boolean;
  /**
   * Claim the page's composer surface while an embedded `AgentChat` is mounted so the host hides its bottom
   * `PageComposer` and never shows two places to ask on the same page. Returns a release function called on unmount.
   */
  claimComposer?: () => () => void;
  /**
   * Registers the mounted `AgentChat` as the single owner of this conversation's send error state so host-side
   * pre-send failures (such as attachment upload or preview entry dispatch) write through the same owner.
   */
  registerSendErrorOwner?: (owner: PanelChatSendErrorOwner) => () => void;
  /**
   * Optional host hook that intercepts a composer submission when the draft still carries a failed preview entry,
   * ensuring the retry goes through the preview counter instead of sending into the live session.
   */
  interceptSend?: (text: string, attachments?: AttachmentTray) => Promise<"handled" | "pass">;
}

export const panelChatHostKey: InjectionKey<PanelChatHost> = Symbol("panel-chat-host");

/** The platform chat host provided to a panel instance, or null outside a platform panel host. */
export function usePanelChatHost(): PanelChatHost | null {
  return inject(panelChatHostKey, null);
}
