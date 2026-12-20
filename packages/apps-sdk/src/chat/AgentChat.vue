<script setup lang="ts">
import { computed, inject, onBeforeUnmount, ref, shallowRef, watch } from "vue";
import { useI18n } from "vue-i18n";
import {
  AgentChat as ShellAgentChat,
  mergeUnsentDraft,
  displayRuntimeSkillRefs,
  referencedSkillsFromUnknown,
  sameReferencedSkills,
  serializeReferencedSkills,
  titleReferencedSkills,
  servePageComposerKey,
  usePanelChatHost,
  writtenText,
  type AgentArtifactTarget,
  type AgentHostAgent,
  type AgentRunComplete,
  type ArtifactActionsSlotScope,
  type ArtifactLinkSlotScope,
  type ArtifactRendererOverride,
  type ArtifactSlotScope,
  type AttachmentTray,
  type ComposerEntry,
  type ConversationInputRun,
  type MessageActionContext,
  type PageComposerExpand,
  type ShellFeedbackPort,
  type ShellLabels,
  type AvailableSkillsState,
  type AgentReferencedSkills,
  type RuntimeSkillRef,
} from "@ontomato/agent-shell-ui";
import { agentHostAgentSchema, type AgentHostSession } from "@ontomato/contracts/agent-host";
import { agentAttachmentSupportSchema } from "@ontomato/contracts/user-attachments";
import { panelOperationConfirmationResultSchema } from "@ontomato/contracts/panel-agent";
import type { RuntimeJsonValue } from "@ontomato/contracts/agent-runtime-values";
import type { DefaultAgent } from "@ontomato/contracts/default-agent";
import { CLOSED_TARGET, carriedTargetIn, fileContextLine, pageContextLine, samePageAddress } from "@ontomato/contracts/page-context";
import { panelRecordListSchema } from "@ontomato/contracts/panel-read-values";
import { useShellLabels } from "@ontomato/platform-core/composables/useShellLabels";
import { createAssistantClient } from "@ontomato/platform-core/assistant-host";
import { runtimeSkillRefSchema } from "@ontomato/contracts/agent-runtime-skills";
import { panelContextKey } from "@ontomato/panel-runtime/core/context";
import { observePanelInvocation, type PanelWriteResult } from "@ontomato/panel-runtime/core/instance";
import { panelOperationNotDispatchedError, panelOperationOutcomeError } from "@ontomato/panel-runtime/core/panel-operation-outcome";
import { panelMemberKey, useMemberData, useMemberOutput, useMemberParam } from "@ontomato/panel-runtime/core/member";
import { memberReadError, usePanelAgentConversation } from "./usePanelAgentConversation";

const props = withDefaults(
  defineProps<{
    /** Show the built-in header bar (session/agent title, header actions and New chat action). */
    showHeader?: boolean;
    /** Optional panel message key (`content.messages`) overriding the input placeholder. */
    placeholderKey?: string;
    /** Direct input placeholder; takes precedence over `placeholderKey`. */
    placeholder?: string;
    /** Active conversation session ID; bind via `state: { sessionId: "..." }` to persist or deep-link a session. */
    sessionId?: string | null;
    /** When supplied, the session address must belong to this application before opening. */
    sessionApplicationId?: string;
    /** Active agent ID override; overrides the declared target and follows cross-agent sessions. */
    agentId?: string | null;
    /** Request an agent by kind from the registered candidates when no agentId is supplied. */
    agentKind?: string | null;
    /** Active artifact target selected from conversation cards; bind with `AgentArtifactPreview`. */
    artifact?: AgentArtifactTarget | null;
    sessionContext?: Record<string, RuntimeJsonValue>;
    /** The unsent text, when the member binds it to panel state. */
    draft?: string;
    collapsed?: boolean;
    greeting?: string;
    greetingKey?: string;
    description?: string;
    descriptionKey?: string;
    /** Predicate selecting user messages rendered through the `#input` slot instead of the default bubble. */
    customInput?: (text: string) => boolean;
    /** Custom artifact renderers overriding shell defaults inside inline conversation artifacts. */
    artifactRenderers?: readonly ArtifactRendererOverride[];
    /** Predicate suppressing Markdown artifact cards already rendered inline by the host (e.g. custom input cards). */
    inlineArtifactAlreadyShown?: (runId: string, path: string) => boolean;
    /** Localized shell labels override. */
    labels?: ShellLabels;
    /** Optional message feedback port. */
    feedback?: ShellFeedbackPort;
  }>(),
  {
    showHeader: true,
    collapsed: false,
    placeholderKey: undefined,
    sessionId: null,
    agentId: null,
    agentKind: null,
    artifact: null,
    customInput: undefined,
    artifactRenderers: undefined,
    inlineArtifactAlreadyShown: undefined,
    labels: undefined,
    feedback: undefined,
  },
);

const emit = defineEmits<{
  /** Emitted when a session is created, opened, or reset to `null`. */
  "update:sessionId": [id: string | null];
  /** Emitted when opening a historical session reveals it belongs to another agent. */
  "update:agentId": [id: string];
  /** Emitted when the reader opens an artifact card or an open artifact receives its title. */
  "update:artifact": [target: AgentArtifactTarget | null];
  "update:draft": [value: string];
  /** Emitted when a run settles, carrying persisted run artifacts when available. */
  runComplete: [payload: AgentRunComplete];
  /** Emitted when loading the agent, reading run artifacts, or running a turn fails. */
  error: [message: string];
  /** Emitted when the reader expands a collapsed conversation surface. */
  expand: [];
  /** Emitted after a sibling `ConversationEntry` activates this chat. */
  entryTriggered: [payload: { slot?: string; submit?: boolean; newSession?: boolean; sessionId?: string | null }];
}>();

defineSlots<{
  /** Actions rendered beside the built-in header title with current session metadata and initial instruction reader. */
  "header-actions"?(scope: {
    sessionId: string | null;
    agentId: string | null;
    title: string | undefined;
    origin: AgentHostSession["origin"];
    hasInitialInstruction: boolean;
    initialInstruction: () => Promise<string>;
  }): unknown;
  /** Custom welcome block above the composer when no session has started yet (keeps the composer). */
  welcome?(scope: { agent: AgentHostAgent | null }): unknown;
  /** Full empty-state replacement when no session has started yet (omits the composer). */
  "conversation-empty"?(): unknown;
  /** Custom rendering for user messages matched by `customInput`. */
  input?(scope: {
    inputId: string | null;
    text: string;
    queued: boolean;
    run: ConversationInputRun | null;
    preparationFailed: boolean;
  }): unknown;
  /** Context strip rendered directly above the composer. */
  "composer-context"?(): unknown;
  /** Custom actions rendered in the reply footer alongside copy and feedback actions. */
  "message-actions"?(scope: MessageActionContext): unknown;
  /** Custom Markdown artifact card renderer with fallback component and props. */
  "artifact-link"?(scope: ArtifactLinkSlotScope): unknown;
  /** Custom inline artifact body renderer with fallback component and props. */
  artifact?(scope: ArtifactSlotScope): unknown;
  /** Custom actions rendered in inline artifact headers. */
  "artifact-actions"?(scope: ArtifactActionsSlotScope): unknown;
}>();


const { t, locale } = useI18n();
const panel = inject(panelContextKey, null);
const member = inject(panelMemberKey, null)?.();
const chatHost = usePanelChatHost();
const defaultLabels = useShellLabels();
const hostArtifactActions = computed(() => chatHost?.artifactActions ?? null);
const serve = inject(servePageComposerKey, null);
const currentArtifact = shallowRef<AgentArtifactTarget | null>(props.artifact);
const artifactPort = chatHost?.artifacts;
const activeFeedback = computed(() => props.feedback ?? chatHost?.feedback);

const hasReads = member && ["candidates", "history", "reply", "taskSnapshot", "taskProcess", "runArtifacts"]
  .every(name => Object.hasOwn(member.projection.data, name));
const candidateData = hasReads ? useMemberData("candidates") : null;

const draftBinding = member && (Object.hasOwn(member.projection.inputs, "draft") || Object.hasOwn(member.projection.outputs, "draft"))
  ? useMemberParam("draft")
  : null;
const incomingDraft = computed(() => {
  const value = draftBinding?.value.value;
  return typeof value === "string" ? value : props.draft ?? "";
});
const referencedSkillsBinding = member && (Object.hasOwn(member.projection.inputs, "referencedSkills") || Object.hasOwn(member.projection.outputs, "referencedSkills"))
  ? useMemberParam("referencedSkills")
  : null;
const incomingReferencedSkills = computed(() => referencedSkillsFromUnknown(referencedSkillsBinding?.value.value));
const draftText = ref(incomingDraft.value);
const composerReferencedSkills = ref<AgentReferencedSkills>(incomingReferencedSkills.value);
let draftRevision = 0;
let referencedSkillsRevision = 0;
const draftScopeRevision = ref(0);
const draftScope = computed(() => String(draftScopeRevision.value));
let createdSessionForDraft: string | null = null;

function setDraft(value: string, publish = true) {
  if (value === draftText.value) return;
  draftText.value = value;
  draftRevision++;
  if (!publish) return;
  if (draftBinding && draftBinding.value.value !== value) void draftBinding.set(value);
  emit("update:draft", value);
}

const composerDraft = computed({ get: () => draftText.value, set: value => setDraft(value) });

function setReferencedSkills(value: AgentReferencedSkills, publish = true) {
  const next = value.map(({ skill, title }) => ({ skill, ...(title === undefined ? {} : { title }) }));
  if (sameReferencedSkills(composerReferencedSkills.value, next)) return;
  composerReferencedSkills.value = next;
  referencedSkillsRevision++;
  if (!publish || !referencedSkillsBinding) return;
  if (!sameReferencedSkills(incomingReferencedSkills.value, next)) {
    void referencedSkillsBinding.set(serializeReferencedSkills(next));
  }
}

const composerSkillReferences = computed({
  get: () => composerReferencedSkills.value,
  set: value => setReferencedSkills(value),
});

/**
 * Takes one submission's text and skill references out of the composer and returns how to give them back if it fails.
 * They come back together, and only while the reader has touched neither since: a new draft begun while the message
 * was on its way (typed text, picked or removed chips) is never overwritten by the failed one. Success writes nothing,
 * since the submission already left the box; what the reader wrote meanwhile stays.
 */
function takeSubmission(message: string | undefined, messageSkills: AgentReferencedSkills | undefined) {
  const previousText = message === undefined ? undefined : draftText.value || message;
  const previousSkills = messageSkills === undefined
    ? undefined
    : composerReferencedSkills.value.length ? composerReferencedSkills.value : messageSkills;
  if (previousText !== undefined) setDraft("");
  if (previousSkills !== undefined) setReferencedSkills([]);
  const textRevision = draftRevision;
  const skillsRevision = referencedSkillsRevision;
  return () => {
    if (textRevision !== draftRevision || skillsRevision !== referencedSkillsRevision) return;
    if (previousText !== undefined) setDraft(previousText);
    if (previousSkills !== undefined) setReferencedSkills(previousSkills);
  };
}
/** Text a programmatic send never put in the box joins the draft as it stands now; what the reader typed meanwhile stays ahead of it. */
function mergeUnsentIntoDraft(text: string) {
  setDraft(mergeUnsentDraft(draftText.value, text));
}
const candidates = computed(() => {
  const answer = candidateData?.value;
  return answer?.status === "ready" ? panelRecordListSchema.safeParse(answer.value) : null;
});
const agents = computed<AgentHostAgent[]>(() => (candidates.value?.data ?? []).map(row => {
  const starterPrompts = row.fields.starterPrompts !== undefined
    ? agentHostAgentSchema.shape.starterPrompts.parse(row.fields.starterPrompts)
    : undefined;
  return {
    id: row.primaryKey,
    name: row.label,
    description: row.subtitle ?? "",
    icon: typeof row.fields.icon === "string" ? row.fields.icon || null : null,
    enabled: true,
    applicationId: typeof row.outputs?.applicationId === "string" ? row.outputs.applicationId : null,
    // What the agent can use a message's files and images for: the composer offers only that. A row's outputs are scalars.
    attachments: agentAttachmentSupportSchema.parse({ files: row.outputs?.attachmentFiles, images: row.outputs?.attachmentImages }),
    ...(row.outputs?.reportSkill === true ? { reportSkill: true } : {}),
    ...(starterPrompts?.length ? { starterPrompts } : {}),
    ...(typeof row.outputs?.kind === "string" ? { kind: row.outputs.kind } : {}),
  };
}));
const agentRequest = computed<DefaultAgent | null>(() => {
  if (props.agentId) return { kind: "id", id: props.agentId };
  return props.agentKind ? { kind: "preset", agentKind: props.agentKind } : null;
});
function matchingAgent(target: DefaultAgent) {
  return agents.value.find(agent => target.kind === "id" ? agent.id === target.id : agent.kind === target.agentKind) ?? null;
}

function writeOutput(name: string, value: RuntimeJsonValue) {
  if (panel && member && !member.scoped) void panel.instance.output(member.key, name, value);
}

// Declare which panel state fields bind this conversation's active session so agent navigation never alters them.
if (panel && member && !member.scoped) {
  const declaration = panel.manifest.members[member.key];
  if (declaration) {
    const keys = new Set<string>();
    for (const param of ["sessionId", "sessionTarget"] as const) {
      const input = declaration.inputs?.[param];
      if (input && "state" in input) {
        keys.add(input.state);
      } else if (input && "output" in input) {
        const sourceOutput = panel.manifest.members[input.output.member]?.outputs?.[input.output.name];
        if (sourceOutput) keys.add(sourceOutput.state);
      }
      const output = declaration.outputs?.[param];
      if (output?.state) keys.add(output.state);
    }
    if (keys.size > 0) {
      const releaseSessionBinding = panel.instance.registerSessionStateKeys?.([...keys]);
      if (releaseSessionBinding) onBeforeUnmount(releaseSessionBinding);
    }
  }
}

const chat: ReturnType<typeof usePanelAgentConversation> | null = hasReads ? usePanelAgentConversation({
  agentId: () => activeAgent.value?.id ?? null,
  createInput: () => props.sessionContext ? { context: props.sessionContext } : {},
  display: () => chatHost?.display?.() ?? null,
  sessionApplicationId: () => props.sessionApplicationId,
  otherApplication: () => t("assistant.sessionOtherApplication"),
  loadFailed: () => t("assistant.loadFailed"),
  sendFailed: () => props.labels?.sendFailed ?? t("assistant.sendFailed"),
  sendOutcomeUnknown: () => props.labels?.sendOutcomeUnknown ?? t("assistant.sendOutcomeUnknown"),
  cancelOutcomeUnknown: () => t("platform.operationUnknown", { message: "" }).trim(),
  error: message => emit("error", message),
  complete: payload => emit("runComplete", payload),
  sessionChanged(id) {
    writeOutput("sessionId", id);
    emit("update:sessionId", id);
  },
  sessionRevoked(id) {
    if (currentArtifact.value?.sessionId === id) handleArtifactUpdate(null);
  },
}) : null;
type ShellProps = InstanceType<typeof ShellAgentChat>["$props"];
type ConversationModel = NonNullable<ShellProps["conversation"]>;
const interceptingSend = ref(false);
const model = computed((): ConversationModel | null => {
  const base: ConversationModel | null = chat?.conversation.value ?? null;
  return base && interceptingSend.value ? { ...base, sending: true } : base;
});
const currentSessionId = computed(() => chat?.sessionId.value ?? null);
const currentSession = computed(() => model.value?.session ?? null);
const entry = shallowRef<ComposerEntry | null>(null);
const historyAgentId = computed(() => currentSession.value?.agentId ?? null);
const requestedAgentId = computed(() => {
  const request = agentRequest.value;
  if (props.sessionApplicationId === undefined && request) {
    return request.kind === "id" ? request.id : matchingAgent(request)?.id ?? null;
  }
  return chat?.agentTargetId.value ?? null;
});
const draftAgentId = computed(() => historyAgentId.value ?? requestedAgentId.value);
watch([draftAgentId, currentSessionId, incomingDraft, incomingReferencedSkills],
  ([agent, session, text, skills], [previousAgent, previousSession, previousText, previousSkills]) => {
    // The first accepted creation rebinds this same submission. A reader-opened session starts with its own draft.
    const firstCreation = previousSession === null && session !== null
      && (model.value?.sending || session === createdSessionForDraft);
    const agentChanged = previousAgent !== null && agent !== previousAgent;
    const sessionChangedScope = session !== previousSession && !firstCreation;
    const changedScope = agentChanged || sessionChangedScope;
    if (changedScope || session !== previousSession) createdSessionForDraft = null;
    if (changedScope) {
      draftScopeRevision.value++;
      draftRevision++;
      referencedSkillsRevision++;
      if (text === previousText) setDraft("");
      // Another agent may still offer some of the same skills: keep the draft chips until that agent's answered
      // available list prunes the ones it does not have. Another conversation starts with no chips.
      if (sessionChangedScope && sameReferencedSkills(skills, previousSkills)) setReferencedSkills([]);
    }
    if (!(changedScope && text === previousText)) setDraft(text, false);
    if (!(changedScope && sameReferencedSkills(skills, previousSkills))) setReferencedSkills(skills, false);
  });
const activeAgent = computed(() => {
  const id = historyAgentId.value ?? requestedAgentId.value;
  const target = member?.projection.conversationEntry?.target;
  const openingSession = Boolean(currentSessionId.value ?? props.sessionId);
  const rememberedMissing = Boolean(id && !historyAgentId.value && !agentRequest.value && !openingSession);
  if (id) {
    const selected = agents.value.find(agent => agent.id === id) ?? null;
    if (selected) return selected;
    if (!rememberedMissing) return null;
  } else if (agentRequest.value) return null;
  const pageDefault = target?.kind === "page-default";
  const defaultAgent = pageDefault
    ? (chatHost?.defaultAgent ?? { kind: "preset" as const, agentKind: "regular" })
    : target;
  if (!defaultAgent) return null;
  const selectedDefault = matchingAgent(defaultAgent);
  if (!rememberedMissing) return selectedDefault;
  if (!pageDefault) return null;
  return selectedDefault ?? agents.value[0] ?? null;
});

/**
 * The current agent's mounted skills, localized for the interface language. A failed read is `null`, never an empty
 * list: the menu stays closed and the reader's chips stay as they are.
 */
const availableSkills = shallowRef<AvailableSkillsState>(undefined);
const skillsClient = createAssistantClient();
let skillsLoad = 0;
watch([() => activeAgent.value?.id, locale], ([id]) => {
  const seq = ++skillsLoad;
  availableSkills.value = undefined;
  if (!id) return;
  void Promise.resolve().then(() => skillsClient.listAvailableSkills(id)).then((skills) => {
    if (seq === skillsLoad && activeAgent.value?.id === id) availableSkills.value = skills;
  }).catch(() => {
    if (seq === skillsLoad && activeAgent.value?.id === id) availableSkills.value = null;
  });
}, { immediate: true });

const status = computed(() => {
  if (!chat || !artifactPort || chat.accessDenied.value) return "error";
  if (currentSessionId.value) return "ready";
  const data = candidateData?.value;
  if (data?.status === "error" || candidates.value?.success === false) return "error";
  if (data?.status === "loading" || data?.status === "awaiting") return "loading";
  return activeAgent.value ? "ready" : "forbidden";
});
const loadFailure = computed(() => {
  if (!chat) return "AgentChat requires a registered conversation member";
  if (!artifactPort) return "The panel has no conversation artifact service";
  if (chat.accessDenied.value) return model.value?.loadError || t("assistant.loadFailed");
  const parseError = candidates.value?.error;
  if (parseError) return parseError.message;
  return candidateData ? memberReadError(candidateData.value, t("assistant.loadFailed")) : "";
});

watch(() => props.artifact, next => { currentArtifact.value = next; });
const admission = ref<"loading" | "ready" | "forbidden" | "other-application" | "error" | null>(null);
const agentAdmission = ref<"loading" | "ready" | "forbidden" | "error" | null>(null);
watch([agentRequest, () => candidateData?.value], ([request, data], _old, onCleanup) => {
  if (!chat || props.sessionApplicationId === undefined || !request) { agentAdmission.value = null; return; }
  if (!data || data.status === "loading" || data.status === "awaiting") { agentAdmission.value = "loading"; return; }
  if (data.status === "error") { agentAdmission.value = "error"; return; }
  const selected = matchingAgent(request);
  if (!selected) {
    agentAdmission.value = "forbidden";
    report(t("assistant.agentUnavailable"));
    return;
  }
  const { id } = selected;
  if (chat.agentTargetId.value === id) { agentAdmission.value = "ready"; return; }
  agentAdmission.value = "loading";
  let requested = true;
  onCleanup(() => { requested = false; });
  // Move the existing target only after this placement's authorized candidate read includes it.
  void chat.bindAgent(id).then(bound => {
    if (requested) agentAdmission.value = bound ? "ready" : "error";
  }).catch(reason => {
    if (!requested) return;
    agentAdmission.value = "error";
    report(reason);
  });
}, { immediate: true });
watch(() => [props.sessionId, props.sessionApplicationId] as const, ([next, application], old, onCleanup) => {
  if (!chat) return;
  if (application !== undefined) {
    admission.value = null;
    if (!next || next === currentSessionId.value) return;
    let requested = true;
    onCleanup(() => { requested = false; });
    admission.value = "loading";
    void chat.openSession(next, application, () => requested).then(result => {
      if (!requested || !result) return;
      admission.value = result.status;
      if ("message" in result) report(result.message);
    }).catch(reason => {
      if (!requested) return;
      admission.value = "error";
      report(reason);
    });
    return;
  }
  const previous = old?.[0];
  if (previous === undefined && (next === null || currentSessionId.value)) return;
  if (chat && next !== currentSessionId.value) void chat.bindSession(next).catch(report);
}, { immediate: true });
watch(() => activeAgent.value?.id, id => {
  if (id && chat && !historyAgentId.value && chat.agentTargetId.value !== id) void chat.bindAgent(id).catch(report);
}, { immediate: true });
watch(historyAgentId, id => {
  if (!id || !chat || id === requestedAgentId.value) return;
  void chat.bindAgent(id).catch(report);
  writeOutput("agentId", id);
  emit("update:agentId", id);
});
watch(status, value => {
  if (value === "error" && !chat?.accessDenied.value) emit("error", loadFailure.value);
}, { immediate: true });

let preserveObservedDraftDepth = 0;
const releaseComposerClaim = chat ? chatHost?.claimComposer?.() : undefined;
const sendStateOwner = chat ? {
    clear: () => chat.clearSendError(),
    fail: (reason: unknown, fallbackCode?: string) => chat.recordSendFailure(reason, fallbackCode),
    beginSend: (text: string, skills?: AgentReferencedSkills) => chat.noteObservedSend(writtenText(text, contextPrompts()), skills),
    settleSend: () => chat.settleObservedSend(),
    preserveDraftOnNextSend: () => {
      preserveObservedDraftDepth++;
      let released = false;
      return () => {
        if (released) return;
        released = true;
        preserveObservedDraftDepth = Math.max(0, preserveObservedDraftDepth - 1);
      };
    },
  } : null;
const releaseSendErrorOwner = sendStateOwner
  ? chatHost?.registerSendErrorOwner?.(sendStateOwner)
  : undefined;
onBeforeUnmount(() => {
  releaseComposerClaim?.();
  releaseSendErrorOwner?.();
});

function report(reason: unknown) {
  emit("error", reason instanceof Error ? reason.message : String(reason));
}

function translated(key: string | undefined) {
  if (!key || !panel) return undefined;
  const value = panel.t(key);
  return value === key ? undefined : value;
}

const effectiveLabels = computed<ShellLabels>(() => {
  const base = props.labels ?? defaultLabels.value;
  return { ...base, placeholder: props.placeholder ?? translated(props.placeholderKey) ?? base.placeholder };
});
const greeting = computed(() => translated(props.greetingKey) ?? props.greeting);
const description = computed(() => translated(props.descriptionKey) ?? props.description);
const innerBusy = computed(() => model.value?.busy ?? false);
const hasInitialInstruction = computed(() => chat?.hasInitialInstruction.value ?? false);
const headerTitle = computed(() => currentSession.value?.title || activeAgent.value?.name || "");
const headerAgentId = computed(() => historyAgentId.value ?? activeAgent.value?.id ?? null);

function contextPrompts() {
  const labels = effectiveLabels.value;
  return {
    page: labels.pageContext,
    pageAddress: labels.pageContextAddress,
    selection: labels.selectionContext,
    highlight: labels.highlightContext,
    state: labels.stateContext,
    forms: labels.formsContext,
    file: labels.fileContext,
    closed: labels.pageContextClosed,
  };
}

async function readInitialInstruction() {
  const prompts = contextPrompts();
  return await chat?.initialInstruction(text => writtenText(text, prompts).trim()) ?? "";
}

if (chat) {
  useMemberOutput("status", () => admission.value ?? agentAdmission.value ?? status.value);
  useMemberOutput("sessionId", () => currentSessionId.value);
  useMemberOutput("busy", () => innerBusy.value);
  useMemberOutput("cancelRunId", () => chat.cancelRun.value);
  // The one send error this conversation holds: the host's own composer surfaces read it from the reported
  // state instead of keeping a second copy that could go stale beside it.
  useMemberOutput("sendError", () => model.value?.sendError ?? null);
  useMemberOutput("reportSkill", () => activeAgent.value?.reportSkill === true);
}

function handleArtifactUpdate(target: AgentArtifactTarget | null) {
  currentArtifact.value = target;
  writeOutput("artifact", target);
  emit("update:artifact", target);
}

function prefill(text: string) {
  setDraft(text);
  entry.value = { text: null, seq: (entry.value?.seq ?? 0) + 1 };
}

async function reset() {
  if (!chat) return false;
  try {
    if (!await chat.bindSession(null, true)) return false;
    draftScopeRevision.value++;
    draftRevision++;
    createdSessionForDraft = null;
    if (currentArtifact.value !== null) handleArtifactUpdate(null);
    setReferencedSkills([]);
    prefill("");
    return true;
  } catch (reason) {
    report(reason);
    return false;
  }
}

// Retain the last accepted context only until its message reaches the registered history.
const acceptedContext = shallowRef<{ messageId: string; target: string } | null>(null);
watch(currentSessionId, () => { acceptedContext.value = null; }, { flush: "sync" });

const lastCarriedTarget = computed(() => {
  const records = model.value?.messages ?? [];
  const observed = acceptedContext.value;
  if (observed && !records.some(record => record.id === observed.messageId)) return observed.target;
  return carriedTargetIn(
    records.flatMap(({ message }) => message.role === "user" && typeof message.content === "string" ? [message.content] : []),
    contextPrompts(),
  );
});

const messageContext = computed(() => {
  const display = chatHost?.display?.();
  if (!display) return null;
  const prompts = contextPrompts();
  const previous = lastCarriedTarget.value;
  const page = display.feature.value?.withConversation ? display.pageContext.value : null;
  if (page) {
    const target = samePageAddress(page.url);
    return { target, line: pageContextLine(page, prompts, previous !== target) };
  }
  const shown = display.target.value;
  if (shown?.kind === "artifact") {
    const { title, artifact: { path } } = shown.open;
    const label = title || (path.split("/").at(-1) ?? path);
    return { target: path, line: previous === path ? "" : fileContextLine({ label, path }, prompts.file) };
  }
  if (previous !== null && previous !== CLOSED_TARGET) return { target: CLOSED_TARGET, line: prompts.closed };
  return null;
});

if (chat) useMemberOutput("contextSuffix", () => chat.accessDenied.value ? null : {
  sessionId: currentSessionId.value, suffix: messageContext.value?.line ?? "",
});

async function send(text: string, attachments?: AttachmentTray, skills?: RuntimeSkillRef[], programmatic = false) {
  entry.value = null;
  if (!text.trim()) return currentSessionId.value;
  let takeOverObservedSend = false;
  const sentSkills = programmatic ? undefined : skills?.length
    ? displayRuntimeSkillRefs(skills, availableSkills.value, composerReferencedSkills.value)
    : undefined;
  if (!programmatic && chatHost?.interceptSend) {
    sendStateOwner?.beginSend?.(text, sentSkills);
    interceptingSend.value = true;
    try {
      if ((await chatHost.interceptSend(text, attachments, skills)) === "handled") return currentSessionId.value;
      takeOverObservedSend = true;
    } catch (reason) {
      sendStateOwner?.settleSend?.();
      throw reason;
    } finally {
      interceptingSend.value = false;
    }
  }
  const ownsDraft = !draftText.value || draftText.value === text;
  const ownsSkills = Boolean(!programmatic && sentSkills?.length
    && (!composerReferencedSkills.value.length || sameReferencedSkills(composerReferencedSkills.value, sentSkills)));
  const restore = ownsDraft || ownsSkills
    ? takeSubmission(ownsDraft ? text : undefined, ownsSkills ? sentSkills : undefined)
    : undefined;
  const context = messageContext.value;
  const submittedIds = attachments?.items.length ? new Set(attachments.items.map((item) => item.id)) : null;
  const attach = submittedIds
    ? (sessionId: string) => attachments!.upload((file, name) => artifactPort!.uploadInput(sessionId, file, name), sessionId, submittedIds)
    : undefined;
  const delivery = await chat?.deliver(context?.line ? `${text}\n\n${context.line}` : text, undefined, attach, sentSkills, takeOverObservedSend);
  if (!delivery) {
    restore?.();
    // A programmatic send's text never was the reader's edit: a recorded failure means the composer still shows
    // the conversation it targeted, so the text joins the draft as it stands now instead of vanishing. A null
    // delivery without a recorded failure is a context the reader left, where nothing should be written.
    if (programmatic && chat?.conversation.value?.sendError) mergeUnsentIntoDraft(text);
  } else {
    if (submittedIds) attachments!.clear(submittedIds);
    if (context?.line) acceptedContext.value = { messageId: delivery.messageId, target: context.target };
  }
  return currentSessionId.value;
}

function successfulInvocation(value: unknown) {
  if (!value || typeof value !== "object" || !("decision" in value)) return null;
  const result = panelOperationConfirmationResultSchema.safeParse({
    decision: value.decision,
    ...("response" in value ? { response: value.response } : {}),
  });
  if (!result.success || result.data.decision !== "confirm" || result.data.response.kind !== "dispatched") return null;
  return result.data.response.outcome?.kind === "success" ? result.data.response.outcome.data : null;
}

function failedInvocation(value: unknown, kind: "send" | "cancel" = "send"): Error | null {
  if (!value || typeof value !== "object" || !("decision" in value)) return null;
  const result = panelOperationConfirmationResultSchema.safeParse({
    decision: value.decision,
    ...("response" in value ? { response: value.response } : {}),
  });
  if (!result.success || result.data.decision !== "confirm") return null;
  if (result.data.response.kind === "not-dispatched") return panelOperationNotDispatchedError(result.data.response);
  const outcome = result.data.response.outcome;
  if (outcome?.kind === "success") return null;
  const fallback = kind === "cancel" ? t("assistant.loadFailed") : (effectiveLabels.value.sendFailed ?? t("assistant.sendFailed"));
  const unknownMessage = kind === "cancel"
    ? t("platform.operationUnknown", { message: "" }).trim()
    : (effectiveLabels.value.sendOutcomeUnknown ?? t("assistant.sendOutcomeUnknown"));
  return panelOperationOutcomeError(outcome, fallback, unknownMessage);
}

function skillsInInvocation(input: Readonly<Record<string, unknown>>): AgentReferencedSkills {
  if (!Array.isArray(input.referencedSkills)) return [];
  const refs = input.referencedSkills.flatMap((value) => {
    const parsed = runtimeSkillRefSchema.safeParse(value);
    return parsed.success ? [parsed.data] : [];
  });
  return titleReferencedSkills(refs, availableSkills.value);
}

if (hasReads && panel && member && !member.scoped) {
  const instance = panel.instance;
  const removeCreateObserver = observePanelInvocation(instance, instance.operationIdOf(member.key, "createSession"), () => {
    const scope = draftScopeRevision.value;
    chat?.clearSendError();
    if (preserveObservedDraftDepth === 0 && draftText.value.trim()) {
      chat?.noteObservedSend(draftText.value, composerReferencedSkills.value);
    }
    return result => {
      if (scope !== draftScopeRevision.value || currentSessionId.value !== null) return;
      if (result.kind === "threw") {
        chat?.settleObservedSend();
        chat?.recordSendFailure(result.reason);
        return;
      }
      const failure = failedInvocation(result.value);
      if (failure) {
        chat?.settleObservedSend();
        chat?.recordSendFailure(failure);
        return;
      }
      const id = successfulInvocation(result.value)?.sessionId;
      if (typeof id === "string") createdSessionForDraft = id;
      else chat?.settleObservedSend();
    };
  });
  const removeSendObserver = observePanelInvocation(instance, instance.operationIdOf(member.key, "send"), input => {
    if (typeof input.message !== "string") return;
    const scope = draftScopeRevision.value;
    chat?.clearSendError();
    const sessionId = currentSessionId.value;
    const prompts = contextPrompts();
    const message = input.message;
    const written = writtenText(message, prompts) || message;
    const sentSkills = skillsInInvocation(input);
    chat?.noteObservedSend(written, sentSkills);
    // A page handoff or independent operation can send its own instruction while the composer holds a reader draft,
    // even with matching text or skills; only submissions originating from this composer (or mirrored into an empty
    // composer) claim and clear its draft and skill chips.
    const preserveDraft = preserveObservedDraftDepth > 0;
    const text = draftText.value;
    const skillsMatchComposer = composerReferencedSkills.value.length === 0
      ? sentSkills.length === 0
      : sameReferencedSkills(composerReferencedSkills.value, sentSkills);
    const ownsDraft = !preserveDraft
      && Boolean(text && (message === text || written === text))
      && (composerReferencedSkills.value.length === 0 || skillsMatchComposer);
    const ownsSkills = ownsDraft
      && composerReferencedSkills.value.length > 0
      && skillsMatchComposer;
    const restore = ownsDraft || ownsSkills
      ? takeSubmission(ownsDraft ? text : undefined, ownsSkills ? sentSkills : undefined)
      : undefined;
    return result => {
      if (scope !== draftScopeRevision.value || sessionId !== currentSessionId.value) return;
      if (result.kind === "threw") chat?.recordSendFailure(result.reason);
      else {
        const failure = failedInvocation(result.value);
        if (failure) chat?.recordSendFailure(failure);
      }
      const accepted = result.kind === "returned" ? successfulInvocation(result.value) : null;
      if (!accepted) {
        chat?.settleObservedSend();
        restore?.();
      } else if (accepted.sessionId === sessionId) {
        const delivery = accepted.delivery;
        const target = carriedTargetIn([message], prompts);
        if (target !== null && delivery && typeof delivery === "object" && "messageId" in delivery && typeof delivery.messageId === "string") {
          acceptedContext.value = { messageId: delivery.messageId, target };
        }
        if (result.kind === "returned") {
          // Keep the optimistic user turn visible until the authoritative history includes it. Clearing it first
          // leaves a blank frame between the operation receipt and the history refresh.
          void chat?.refreshTail(result.value as PanelWriteResult).finally(() => chat?.settleObservedSend());
        } else {
          chat?.settleObservedSend();
        }
      } else {
        chat?.settleObservedSend();
      }
    };
  });
  const removeAnswerObserver = observePanelInvocation(instance, instance.operationIdOf(member.key, "answer"), () => {
    const scope = draftScopeRevision.value;
    const sessionId = currentSessionId.value;
    chat?.clearSendError();
    return result => {
      if (scope !== draftScopeRevision.value || !sessionId || sessionId !== currentSessionId.value) return;
      if (result.kind === "threw") chat?.recordSendFailure(result.reason);
      else {
        const failure = failedInvocation(result.value);
        if (failure) chat?.recordSendFailure(failure);
      }
      if (result.kind === "returned" && successfulInvocation(result.value)?.sessionId === sessionId) {
        void chat?.refreshTail(result.value as PanelWriteResult);
      }
    };
  });
  const removeCancelObserver = observePanelInvocation(instance, instance.operationIdOf(member.key, "cancel"), () => {
    const scope = draftScopeRevision.value;
    const sessionId = currentSessionId.value;
    chat?.clearSendError();
    return result => {
      if (scope !== draftScopeRevision.value || !sessionId || sessionId !== currentSessionId.value) return;
      if (result.kind === "threw") chat?.recordSendFailure(result.reason, "CANCEL_FAILED");
      else {
        const failure = failedInvocation(result.value, "cancel");
        if (failure) chat?.recordSendFailure(failure, "CANCEL_FAILED");
      }
    };
  });
  onBeforeUnmount(() => {
    draftScopeRevision.value++;
    draftRevision++;
    referencedSkillsRevision++;
    removeCreateObserver();
    removeSendObserver();
    removeAnswerObserver();
    removeCancelObserver();
  });
}

function retry() {
  if (currentSessionId.value) void chat?.retry();
  else if (candidateData?.value.status === "error") candidateData.value.retry?.();
}

const actions: NonNullable<ShellProps["actions"]> | null = chat ? {
  send,
  cancel: chat.cancel,
  loadOlder: chat.loadOlder,
  retry: chat.retry,
  answerQuestion: async (replyTo, text, selectedOption) =>
    Boolean(await chat.deliver(text, { replyTo, ...(selectedOption === undefined ? {} : { selectedOption }) })),
  observeTaskProcess: chat.observeTaskProcess,
} : null;

async function requestArtifactAction(message: string) {
  const sessionId = currentSessionId.value;
  if (!chat || !sessionId || innerBusy.value) throw new Error(effectiveLabels.value.working);
  const delivery = await chat.deliver(message);
  if (delivery?.delivery !== "run") {
    const failure = chat.conversation.value?.sendError;
    if (!delivery && failure) mergeUnsentIntoDraft(message);
    throw new Error(failure?.message ?? effectiveLabels.value.sendFailed ?? effectiveLabels.value.working);
  }
}

const expandEntry: PageComposerExpand = async request => {
  const target = request.target;
  if ((target.kind === "id" && target.id !== headerAgentId.value)
      || (target.kind === "preset" && target.agentKind !== activeAgent.value?.kind)) {
    if (props.collapsed) emit("expand");
    return;
  }
  if (request.newSession && !await reset()) return;
  if (props.collapsed) emit("expand");
  const text = request.prefill?.trim();
  if (request.submit && text) await send(text, undefined, undefined, true);
  else if (request.prefill !== undefined) prefill(request.prefill);
  emit("entryTriggered", {
    slot: request.slot,
    submit: request.submit,
    newSession: request.newSession,
    sessionId: currentSessionId.value,
  });
};
watch(
  () => Boolean(chat && status.value === "ready" && (chatHost?.shown?.() ?? true)),
  (serving, _, onCleanup) => {
    if (serving && serve) onCleanup(serve(expandEntry));
  },
  { immediate: true },
);

defineExpose({
  reset,
  send,
  cancel: () => chat?.cancel(),
  requestArtifactAction,
  busy: innerBusy,
  sendError: computed(() => model.value?.sendError ?? null),
  session: currentSession,
  hasInitialInstruction,
  initialInstruction: readInitialInstruction,
});
</script>

<template>
  <div class="sdk-agent-chat" :class="{ collapsed }">
    <div v-if="status === 'loading'" class="sdk-agent-chat-state" role="status" aria-busy="true">
      {{ t("common.loading") }}
    </div>
    <div v-else-if="status === 'forbidden'" class="sdk-agent-chat-state" role="status">
      <p class="sdk-agent-chat-message">{{ t("assistant.agentUnavailable") }}</p>
    </div>
    <div v-else-if="status === 'error'" class="sdk-agent-chat-state" role="alert">
      <p class="sdk-agent-chat-message">{{ loadFailure || t("assistant.loadFailed") }}</p>
      <button type="button" class="sdk-agent-chat-btn" @click="retry">
        {{ t("assistant.retry") }}
      </button>
    </div>
    <template v-else-if="model && actions && artifactPort">
      <header v-if="showHeader && !collapsed" class="sdk-agent-chat-header">
        <span class="sdk-agent-chat-title">{{ headerTitle }}</span>
        <div class="sdk-agent-chat-header-actions">
          <slot
            name="header-actions"
            :session-id="currentSessionId"
            :agent-id="headerAgentId"
            :title="currentSession?.title"
            :origin="currentSession?.origin"
            :has-initial-instruction="hasInitialInstruction"
            :initial-instruction="readInitialInstruction"
          />
          <button
            type="button"
            class="sdk-agent-chat-btn"
            :disabled="!currentSessionId || innerBusy"
            @click="reset"
          >
            {{ t("assistant.newConversation") }}
          </button>
        </div>
      </header>
      <div class="sdk-agent-chat-body">
        <ShellAgentChat
          v-model:draft="composerDraft"
          v-model:referenced-skills="composerSkillReferences"
          :conversation="model"
          :actions="actions"
          :artifacts="artifactPort"
          :agent="activeAgent"
          :available-skills="availableSkills"
          :labels="effectiveLabels"
          :artifact="currentArtifact"
          :display="chatHost?.display"
          :page-links="chatHost?.pageLinks"
          :collapsed="collapsed"
          :show-starter-prompts="Boolean(chatHost?.showStarterPrompts?.())"
          :greeting="greeting"
          :description="description"
          :entry="entry"
          :overlay-root="panel?.overlayRoot ?? null"
          :overlay-open="panel?.overlayShown?.value ?? true"
          :draft-scope="draftScope"
          :feedback="activeFeedback"
          :panel-operations="chatHost?.panelOperations"
          :custom-input="customInput"
          :artifact-renderers="artifactRenderers ?? chatHost?.artifactRenderers"
          :inline-artifact-already-shown="inlineArtifactAlreadyShown"
          @expand="emit('expand')"
          @update:artifact="handleArtifactUpdate"
        >
          <template v-if="$slots.welcome" #welcome="scope"><slot name="welcome" v-bind="scope" /></template>
          <template v-if="$slots['conversation-empty']" #conversation-empty><slot name="conversation-empty" /></template>
          <template v-if="$slots.input" #input="scope"><slot name="input" v-bind="scope" /></template>
          <template v-if="$slots['composer-context']" #composer-context><slot name="composer-context" /></template>
          <template v-if="$slots['message-actions']" #message-actions="scope">
            <slot name="message-actions" v-bind="scope" />
          </template>
          <template v-if="$slots['artifact-link']" #artifact-link="scope"><slot name="artifact-link" v-bind="scope" /></template>
          <template v-if="$slots.artifact" #artifact="scope"><slot name="artifact" v-bind="scope" /></template>
          <template v-if="$slots['artifact-actions'] || hostArtifactActions" #artifact-actions="scope">
            <slot v-if="$slots['artifact-actions']" name="artifact-actions" v-bind="scope" />
            <component :is="hostArtifactActions" v-else v-bind="scope" />
          </template>
        </ShellAgentChat>
      </div>
    </template>
  </div>
</template>

<style scoped>
.sdk-agent-chat {
  display: flex;
  flex-direction: column;
  height: 100%;
  min-height: 360px;
  min-width: 0;
  background: var(--sdk-bg-color, var(--el-bg-color, #ffffff));
  border: 1px solid var(--sdk-border-color, var(--el-border-color-lighter, #e4e7ed));
  border-radius: var(--el-border-radius-base, 6px);
  overflow: hidden;
}

.sdk-agent-chat.collapsed {
  min-height: 0;
  height: auto;
}
.sdk-agent-chat-header {
  flex: none;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 10px 14px;
  border-bottom: 1px solid var(--sdk-border-color, var(--el-border-color-lighter, #e4e7ed));
}

.sdk-agent-chat-header-actions {
  display: flex;
  align-items: center;
  gap: 8px;
  flex: none;
}

.sdk-agent-chat-title {
  font-size: 14px;
  font-weight: 600;
  color: var(--sdk-text-primary, var(--el-text-color-primary, #1f2329));
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.sdk-agent-chat-body {
  flex: 1;
  min-height: 0;
  display: flex;
  flex-direction: column;
}

.sdk-agent-chat-state {
  flex: 1;
  min-height: 0;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 10px;
  padding: 24px 16px;
  text-align: center;
  color: var(--sdk-text-secondary, var(--el-text-color-secondary, #646a73));
  font-size: 13px;
}

.sdk-agent-chat-message {
  margin: 0;
  max-width: 420px;
  line-height: 1.5;
}

.sdk-agent-chat-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  padding: 4px 10px;
  border-radius: var(--el-border-radius-base, 6px);
  border: 1px solid var(--sdk-border-color, var(--el-border-color, #d4d7de));
  background: var(--sdk-bg-color, var(--el-fill-color-blank, #ffffff));
  color: var(--sdk-text-primary, var(--el-text-color-primary, #1f2329));
  font: inherit;
  font-size: 12px;
  cursor: pointer;
}

.sdk-agent-chat-btn:disabled {
  opacity: 0.45;
  cursor: not-allowed;
}
</style>
