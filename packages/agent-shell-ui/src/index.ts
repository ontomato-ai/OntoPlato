export { default as PagePane } from "./components/PagePane.vue";
export { default as AgentShell } from "./components/AgentShell.vue";
export { default as AgentChat } from "./components/AgentChat.vue";
export { default as AgentArtifactPreview } from "./components/AgentArtifactPreview.vue";
export { default as ArtifactPreviewCore } from "./components/ArtifactPreviewCore.vue";
export { default as ShellComposer } from "./components/ShellComposer.vue";
export { useComposerFab } from "./useComposerFab";
export { useExpandedComposerPlacement } from "./useExpandedComposerPlacement";
export { default as PageComposer } from "./components/PageComposer.vue";
export { default as AgentAvatar } from "./components/AgentAvatar.vue";
export { default as AgentPicker } from "./components/AgentPicker.vue";
export {
  agentAvatar,
  avatarIcon,
  avatarIconOptions,
  avatarSwatch,
  darkAvatarColorOptions,
  lightAvatarColorOptions,
  storedAgentAvatar,
} from "./avatar";
export { default as ShellNavBody } from "./components/ShellNavBody.vue";
export { default as ShellColumn } from "./components/ShellColumn.vue";
export { default as ToolStep } from "./components/ToolStep.vue";
export { pagePaneElementKey, useConversationContinuation } from "./context";
export { pageContextLine, pageLineAddress, pageMoved, samePageAddress, writtenText, type PageContext, type PageFormSnapshot, type PageHighlight, type PageLinePrompts, type PageSelection } from "./page-context";
export { pageCounterKey, usePageCounter, type PageCounter } from "./page-counter";
export { createAttachmentTray, type AttachmentRefusalReason, type AttachmentTray, type PendingAttachment } from "./composer-attachments";
export {
  conversationSendErrorDisplayLabels,
  conversationSendErrorHeadline,
} from "./conversation-send-error";
export {
  bindEntryParams,
  mergeUnsentDraft,
  resolveEntryAskOptions,
  usePageEntrySender,
  type BoundEntryParams,
  type PageCounterEntryOptions,
  type UsePageEntrySenderOptions,
} from "./page-entry-sender";
export { panelChatHostKey, usePanelChatHost, type PanelChatHost, type PanelChatSendErrorOwner } from "./panel-chat";
export {
  referencedSkillsFromUnknown,
  displayRuntimeSkillRefs,
  runtimeSkillRefs,
  sameReferencedSkills,
  serializeReferencedSkills,
  titleReferencedSkills,
  type AvailableSkillsState,
} from "./referenced-skills";
export type { AgentAvailableSkill, AgentReferencedSkills, RuntimeSkillRef } from "@ontomato/contracts/agent-runtime-skills";
export { entryAgent, servePageComposerKey, type ComposerEntry, type EntryAgentResolution, type PageComposerExpand, type PageComposerRequest, type ServePageComposer } from "./page-composer-entry";
export { composerCandidatesForbidden, composerInitialAgent, readPageComposerCandidates, type PageComposerCandidates } from "./page-composer-candidates";
export {
  displayLink,
  useConversationDisplay,
  type ConversationDisplay,
  type ConversationDisplayHost,
  type DisplayHistory,
  type DisplayObjectChange,
  type DisplayObjectRefresh,
  type DisplayPage,
  type DisplayPageAdmissionResult,
  type DisplayPageController,
  type DisplayStateUpdate,
  type DisplayTarget,
  type DisplayView,
} from "./conversation-display";
export { artifactReferenceKey, openArtifactForReference } from "./artifact-trail";
export { useAgentNav, type AgentNav, type AgentNavOptions } from "./useAgentNav";
export { useSessionRunFeed, type SessionRunFeedOptions } from "./useSessionRunFeed";
export {
  createAgentHostClient,
  type AgentHostClient,
  type AgentHostClientOptions,
  type AgentHostWorkspaceScope,
  type SessionRunHandlers,
  type SessionRunPort,
} from "./host";
export type { PageSkillContext } from "@ontomato/contracts/page-context";
export type { AgentArtifactTarget, AgentHostAgent, AgentRunComplete } from "@ontomato/contracts/agent-host";
export type {
  ArtifactActionsSlotScope,
  ArtifactLinkSlotScope,
  ArtifactPresentation,
  ArtifactRendererOverride,
  ArtifactRendererProps,
  ArtifactSlotScope,
  ConversationInputRun,
  MessageActionContext,
  ProcessStepView,
  ShellBottomEntry,
  ShellFeatureDeclaration,
  ShellFeedbackPort,
  ShellFeedbackTarget,
  ShellFeedbackValue,
  ShellLabels,
  AttachmentLabels,
  ShellPanelOperationsPort,
  ShellRunChange,
  ShellWorkbenchDeclaration,
  ToolRendererOverride,
  ToolStepProps,
} from "./types";

export { pageSessionStream, sessionRunNotices } from "./session-run-notices";
