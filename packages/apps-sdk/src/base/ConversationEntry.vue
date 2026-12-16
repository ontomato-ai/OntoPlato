<script setup lang="ts">
import { computed, inject, nextTick, onBeforeUnmount, ref, shallowRef, watch } from "vue";
import { useI18n } from "vue-i18n";
import { ElButton } from "element-plus";
import {
  AgentPicker,
  ShellComposer,
  composerCandidatesForbidden,
  composerInitialAgent,
  entryAgent,
  readPageComposerCandidates,
  servePageComposerKey,
  usePageCounter,
  conversationSendErrorDisplayLabels,
  type AgentHostAgent,
  type ComposerEntry,
  type PageComposerExpand,
} from "@ontomato/agent-shell-ui";
import type { PanelConversationEntry } from "@ontomato/contracts/panel-conversation-entry";
import { platformErrorBodyFromCaught, type PlatformErrorBody } from "@ontomato/contracts/error-body";
import { ErrorDisplay } from "@ontomato/foundation-ui/data-state";
import { usePanelContext, useProjectionSlot } from "@ontomato/panel-runtime/core/context";

/**
 * Generic conversation entry (U18):
 * - `presentation="button"` (default): renders a button bound to the projection's `conversationEntry` that asks the
 *   host to expand the page's composer with the declared agent target and optional opening sentence, never sending.
 * - `presentation="inline"`: embeds the platform's own inline composer (`ShellComposer` + `AgentPicker`) directly inside
 *   the page (paired with `pageComposer: "none"` on the application entry to avoid a duplicate bottom composer) and
 *   registers itself via `servePageComposerKey` so sibling `ConversationEntry` triggers expand and prefill it.
 */
const props = withDefaults(
  defineProps<{
    /** Visual presentation: `"button"` opens the page composer; `"inline"` renders the composer in place. */
    presentation?: "button" | "inline";
    /** Optional panel message key for the button label (resolved via `panel.t`; falls back to projection name). */
    labelKey?: string;
    /** Optional panel message key for the inline composer placeholder. */
    placeholderKey?: string;
    /** Minimum visible text rows for the inline composer. */
    minLines?: number;
    /** When true in inline mode, passes the current page address to the counter so it stays docked beside the chat. */
    attachPage?: boolean;
    /** Button visual emphasis (used in `"button"` presentation). */
    type?: "primary" | "default";
    /** Optional leading icon on the button (`book-open` for knowledge/guide entries). */
    icon?: "book-open";
    /** Disables the entry control. */
    disabled?: boolean;
    prefill?: string;
  }>(),
  {
    presentation: "button",
    labelKey: undefined,
    placeholderKey: undefined,
    minLines: 3,
    attachPage: false,
    type: "default",
    icon: undefined,
    disabled: false,
  },
);

const emit = defineEmits<{
  /** Emitted after the host accepts the request to expand the page's composer. */
  expanded: [];
  /** Emitted after the reader submits a message from the inline composer. */
  sent: [text: string];
  /** Emitted when the projection lacks a declared conversationEntry or a host/counter operation fails. */
  error: [error: Error];
}>();

defineSlots<{
  /**
   * The inline composer's agent picker: a page whose own composer skin differs supplies its picker here, and the entry
   * draws the standard pill picker when none is given.
   */
  "agent-picker"?(props: {
    agents: readonly AgentHostAgent[];
    agentId: string | null;
    label: string;
    select: (id: string) => void;
  }): unknown;
}>();

const { t } = useI18n();
const panel = usePanelContext();
const slot = useProjectionSlot();
const counter = usePageCounter();
const serve = inject(servePageComposerKey, null);

const opening = ref(false);
const failure = shallowRef<Error | null>(null);
const sendError = shallowRef<PlatformErrorBody | null>(null);

const buttonLabel = computed(() => {
  if (props.labelKey) return panel.t(props.labelKey);
  if (slot.projection.name) return slot.projection.name;
  return t("platform.conversationEntryOpen");
});

async function openComposer(event: MouseEvent) {
  if (props.disabled || opening.value) return;
  failure.value = null;
  const entry = slot.projection.conversationEntry;
  if (!entry) {
    const err = new Error(`The projection in slot '${slot.slot}' declares no conversationEntry`);
    failure.value = err;
    emit("error", err);
    return;
  }
  opening.value = true;
  try {
    // The panel's text answers the key itself where neither the reader's language nor the default has words for it:
    // the composer then opens with no sentence, never with the key.
    const keyed = entry.prefillKey !== undefined ? panel.t(entry.prefillKey) : undefined;
    const prefill = props.prefill ?? (keyed === entry.prefillKey ? undefined : keyed) ?? entry.prefill;
    await panel.expandPageComposer({
      slot: slot.slot,
      target: entry.target,
      ...(entry.submit !== undefined ? { submit: entry.submit } : {}),
      ...(entry.newSession !== undefined ? { newSession: entry.newSession } : {}),
      ...(prefill !== undefined ? { prefill } : {}),
    }, event);
    emit("expanded");
  } catch (reason: unknown) {
    const err = reason instanceof Error ? reason : new Error(String(reason));
    failure.value = err;
    emit("error", err);
  } finally {
    opening.value = false;
  }
}

// Inline composer state (active only when `presentation === "inline"`).
const agents = ref<readonly AgentHostAgent[]>([]);
const chosen = ref<string | null>(null);
/** The page's registered default among its candidates, and which candidate is which preset: what an entry may name. */
const pageDefault = ref<string | null>(null);
const presets = shallowRef<Readonly<Record<string, string>> | undefined>(undefined);
const readingAgents = ref(false);
const inlineEntry = shallowRef<ComposerEntry | null>(null);
let pendingExpand: PanelConversationEntry | null = null;
let loadSeq = 0;
/**
 * The entry this composer is answering, with the send parameters it declared. They belong to its text and its
 * target alone: a send carries them only while the draft still holds that text and the same agent is aimed at —
 * a reader who replaces the draft or picks another agent sends an ordinary message, never one dragged into the
 * entry's execution context.
 */
let entryParams: { text: string | null; agentId: string; newSession: boolean; submit: boolean } | null = null;
const sendingInline = ref(false);
const inlineDraftText = ref("");
let inlineDraftRevision = 0;
function setInlineDraft(value: string) {
  if (inlineDraftText.value === value) return;
  inlineDraftText.value = value;
  inlineDraftRevision++;
}
const inlineDraft = computed({ get: () => inlineDraftText.value, set: setInlineDraft });

/** Text that never sat in the draft joins it as it stands now; what the reader wrote meanwhile is not replaced. */
function mergeUnsentInline(text: string) {
  const current = inlineDraftText.value;
  if (!current) return setInlineDraft(text);
  if (current === text || current.endsWith(`\n\n${text}`)) return;
  setInlineDraft(`${current}\n\n${text}`);
}

/** Only the still-unchanged draft of this submission can be restored; a newer edit stays the reader's. */
function takeInlineDraft(message: string) {
  const previous = inlineDraftText.value || message;
  setInlineDraft("");
  const revision = inlineDraftRevision;
  return () => {
    if (revision === inlineDraftRevision) setInlineDraft(previous);
  };
}

const inlinePlaceholder = computed(() => {
  if (props.placeholderKey) {
    const translated = panel.t(props.placeholderKey);
    if (translated !== props.placeholderKey) return translated;
  }
  return t("assistant.placeholder");
});

const inlineLabels = computed(() => ({
  placeholder: inlinePlaceholder.value,
  send: t("assistant.send"),
  stop: t("assistant.stop"),
  agent: t("assistant.agent"),
  sendFailed: t("assistant.sendFailed"),
  sendOutcomeUnknown: t("assistant.sendOutcomeUnknown"),
  sendNetworkUnreachable: t("assistant.sendNetworkUnreachable"),
  errorDetails: {
    genericMessage: t("platform.errorGenericFallback"),
    codeLabel: t("platform.errorCodeLabel"),
    correlationIdLabel: t("platform.errorCorrelationIdLabel"),
    showDetails: t("platform.errorShowDetails"),
    hideDetails: t("platform.errorHideDetails"),
    copyDetails: t("platform.errorCopyDetails"),
    copied: t("platform.errorDetailsCopied"),
  },
}));
const sendErrorLabels = computed(() => sendError.value
  ? conversationSendErrorDisplayLabels(sendError.value, inlineLabels.value)
  : inlineLabels.value.errorDetails);

const activeAgentId = computed(() => chosen.value ?? agents.value[0]?.id ?? null);

const expandInline: PageComposerExpand = async (request) => {
  if (readingAgents.value) {
    pendingExpand = request;
    return;
  }
  const resolved = entryAgent(request.target, agents.value, pageDefault.value, presets.value);
  if (!resolved.ok) {
    const err = new Error(t("assistant.pageAgentUnavailable"));
    failure.value = err;
    emit("error", err);
    return;
  }
  failure.value = null;
  const named = resolved.agentId;
  entryParams = { text: request.prefill?.trim() || null, agentId: named, newSession: request.newSession === true, submit: request.submit === true };
  chosen.value = named;
  const text = request.prefill?.trim();
  if (request.submit && text) {
    await sendInline(text, true);
    return;
  }
  inlineEntry.value = { text: request.prefill ?? (entryParams.newSession ? "" : null), seq: (inlineEntry.value?.seq ?? 0) + 1 };
};

watch(
  () => props.presentation,
  (mode) => {
    const seq = ++loadSeq;
    agents.value = [];
    chosen.value = null;
    pageDefault.value = null;
    presets.value = undefined;
    pendingExpand = null;
    entryParams = null;
    readingAgents.value = false;
    if (mode !== "inline" || !counter) return;
    readingAgents.value = true;
    // The page's own candidates, read the way the page's foot composer reads them: the placement this panel instance
    // is the page of answers who may take a message here, with the page's default and presets an entry may name.
    void readPageComposerCandidates(counter, panel.instance.pageSkill)
      .then((candidates) => {
        if (seq !== loadSeq) return;
        agents.value = candidates.agents;
        // The entry this composer is declared for wins when it resolves, then the page's default, else the first.
        chosen.value = composerInitialAgent(candidates, counter.preferredAgentId.value, slot.projection.conversationEntry?.target);
        pageDefault.value = candidates.defaultAgentId;
        presets.value = candidates.presetAgentIds;
        readingAgents.value = false;
        const waiting = pendingExpand;
        pendingExpand = null;
        if (waiting) void nextTick(() => expandInline(waiting));
      })
      .catch((reason: unknown) => {
        if (seq !== loadSeq) return;
        readingAgents.value = false;
        pendingExpand = null;
        // Permission refusal hides the composer like empty candidates; anything else is said where the composer is.
        if (composerCandidatesForbidden(reason)) return;
        const err = reason instanceof Error ? reason : new Error(String(reason));
        failure.value = err;
        emit("error", err);
      });
  },
  { immediate: true },
);

let withdrawComposer: (() => void) | null = null;
watch(
  () => props.presentation === "inline" && (readingAgents.value || agents.value.length > 0),
  (serving) => {
    withdrawComposer?.();
    withdrawComposer = serving && serve ? serve(expandInline) : null;
  },
  { immediate: true },
);
onBeforeUnmount(() => withdrawComposer?.());

async function sendInline(text: string, entryAutoSubmit = false) {
  if (props.disabled || !counter || !activeAgentId.value || sendingInline.value) return;
  const pageAddress = props.attachPage ? panel.instance.pageContext.value.url : undefined;
  const ownsDraft = !inlineDraftText.value || inlineDraftText.value === text;
  const restore = ownsDraft ? takeInlineDraft(text) : undefined;
  sendError.value = null;
  sendingInline.value = true;
  // The entry's parameters apply to its own send and to a retry of the same text at the same target — nothing
  // else. The auto-submit itself always binds: its text never sat in the box for the draft to prove it.
  const entry = entryParams && entryParams.agentId === activeAgentId.value
    && (entryAutoSubmit || entryParams.text === null || inlineDraftText.value.includes(entryParams.text))
    ? entryParams
    : null;
  try {
    // A sent entry carries the page's placement like the foot composer's send: the session opens with this page beside it.
    const accepted = entryAutoSubmit || entry?.submit || entry?.newSession
      ? await counter.ask(activeAgentId.value, text, pageAddress, { submit: true, newSession: entry?.newSession === true, pageSkill: panel.instance.pageSkill ?? undefined })
      : await counter.ask(activeAgentId.value, text, pageAddress);
    if (accepted === false) {
      restore?.();
      if (entryAutoSubmit) mergeUnsentInline(text);
      return;
    }
    entryParams = null;
    emit("sent", text);
  } catch (reason) {
    sendError.value = platformErrorBodyFromCaught(reason, "SEND_FAILED");
    restore?.();
    if (entryAutoSubmit) mergeUnsentInline(text);
  } finally {
    sendingInline.value = false;
  }
}
</script>

<template>
  <div v-if="presentation === 'inline'" class="sdk-conversation-entry sdk-conversation-entry-inline">
    <ShellComposer
      v-if="agents.length"
      v-model:draft="inlineDraft"
      :busy="false"
      :sending="sendingInline"
      :disabled="disabled || !activeAgentId"
      :min-lines="minLines"
      :labels="inlineLabels"
      :entry="inlineEntry"
      @send="sendInline"
    >
      <template #agent>
        <slot
          name="agent-picker"
          :agents="agents"
          :agent-id="activeAgentId"
          :label="inlineLabels.agent"
          :select="(id: string) => (chosen = id)"
        >
          <AgentPicker
            variant="pill"
            :agents="agents"
            :agent-id="activeAgentId"
            :label="inlineLabels.agent"
            @select="chosen = $event"
          />
        </slot>
      </template>
    </ShellComposer>
    <ErrorDisplay v-if="sendError" class="sdk-conversation-entry-send-error" :error="sendError" :labels="sendErrorLabels" />
    <p v-if="failure" role="alert" class="sdk-conversation-entry-error">{{ failure.message }}</p>
  </div>
  <div v-else class="sdk-conversation-entry">
    <ElButton
      class="sdk-conversation-entry-btn"
      :type="type"
      :disabled="disabled || opening"
      @click="openComposer"
    >
      <svg
        v-if="icon === 'book-open'"
        class="sdk-conversation-entry-icon"
        viewBox="0 0 24 24"
        width="15"
        height="15"
        fill="none"
        stroke="currentColor"
        stroke-width="2"
        stroke-linecap="round"
        stroke-linejoin="round"
        aria-hidden="true"
      >
        <path d="M12 7v14" />
        <path d="M3 18a1 1 0 0 1-1-1V4a1 1 0 0 1 1-1h5a4 4 0 0 1 4 4 4 4 0 0 1 4-4h5a1 1 0 0 1 1 1v13a1 1 0 0 1-1 1h-6a3 3 0 0 0-3 3 3 3 0 0 0-3-3z" />
      </svg>
      <span>{{ buttonLabel }}</span>
    </ElButton>
    <p v-if="failure" role="alert" class="sdk-conversation-entry-error">{{ failure.message }}</p>
  </div>
</template>

<style scoped>
.sdk-conversation-entry {
  align-self: flex-start;
  display: inline-flex;
  flex-direction: column;
  min-width: 0;
  gap: var(--spacing-xs, 4px);
}

.sdk-conversation-entry-inline {
  align-self: stretch;
  display: flex;
  flex-direction: column;
  width: 100%;
  gap: var(--spacing-xs, 4px);
}

.sdk-conversation-entry-btn {
  min-height: var(--control-height, 32px);
  height: auto;
  padding-block: 5px;
  line-height: var(--leading-sm, 20px);
  white-space: normal;
}

.sdk-conversation-entry-btn :deep(> span) {
  gap: var(--spacing-xs, 4px);
}

.sdk-conversation-entry-icon {
  flex: none;
}

.sdk-conversation-entry-error {
  margin: 0;
  font-size: 12px;
  color: var(--el-color-danger, #dc2626);
}
</style>
