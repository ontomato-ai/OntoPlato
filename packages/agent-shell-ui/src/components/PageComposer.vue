<script setup lang="ts">
import { computed, inject, nextTick, onBeforeUnmount, ref, shallowRef, watch } from "vue";
import type { AgentHostAgent } from "@ontomato/contracts/agent-host";
import { platformErrorBodyFromCaught, type PlatformErrorBody } from "@ontomato/contracts/error-body";
import type { PageSkillContext } from "@ontomato/contracts/page-context";
import { ErrorDisplay } from "@ontomato/foundation-ui/data-state";
import type { ShellLabels } from "../types";
import { usePageCounter } from "../page-counter";
import { entryAgent, servePageComposerKey, type ComposerEntry, type PageComposerExpand, type PageComposerRequest } from "../page-composer-entry";
import { composerCandidatesForbidden, composerInitialAgent, readPageComposerCandidates } from "../page-composer-candidates";
import AgentPicker from "./AgentPicker.vue";
import ShellComposer from "./ShellComposer.vue";
import { createAttachmentTray } from "../composer-attachments";
import { conversationSendErrorDisplayLabels } from "../conversation-send-error";

/**
 * The composer at the foot of a page at its own address: the conversation's own composer, with the agent the counter
 * last used, and what the page is written on carried with the message. Sending hands the message to the platform
 * assembly, which opens the counter with this page beside it; nothing is sent from here.
 *
 * A page that declares its own skill (`pageSkill`, the same declaration the conversation beside it reads) narrows the
 * agents offered to the ones that carry it, and starts from the page's registered default: the alternative — every
 * agent, with the remembered one selected — would offer an agent that cannot work on this page at all.
 */
const props = defineProps<{
  /** The page's address, as the counter opens it beside the message. */
  page: string;
  labels: Pick<ShellLabels, "placeholder" | "send" | "stop" | "agent" | "pageAgentUnavailable" | "collapseComposer" | "expandComposer" | "attachments" | "sendFailed" | "sendOutcomeUnknown" | "sendNetworkUnreachable" | "errorDetails">;
  /** The page's own skill declaration, when it has one; it is the one the page hands its conversation too. */
  pageSkill?: PageSkillContext;
}>();
const emit = defineEmits<{ error: [message: string] }>();
const counter = usePageCounter()!;
/**
 * The agents are read when the page draws its composer, not when the platform starts: the counter answers, and the page
 * only shows what it may talk to. A page with a skill is answered by that page's directory, and its refusal is shown as
 * the configuration error it is rather than being covered by another agent.
 *
 * The page's own default wins over the agent this tab last used: DESIGN "Applications and shells" — a page that
 * registered a default starts from it while it is available, and the remembered agent is the choice of pages without a
 * declaration. Someone who has just talked to another agent still opens a report on the agent the report is mapped to.
 */
const agents = ref<readonly AgentHostAgent[]>([]);
const chosen = ref<string | null>(null);
/** The page's registered default among its candidates, and which candidate is which preset: what an entry may name. */
const pageDefault = ref<string | null>(null);
const presets = shallowRef<Readonly<Record<string, string>> | undefined>(undefined);
/** Candidate read lifecycle: loading, settled (possibly empty when no agent is permitted), or failed with a reason. */
const candidatesState = ref<"loading" | "ready" | "error">("loading");
const candidatesError = ref<string | null>(null);
let waiting: PageComposerRequest | null = null;
let load = 0;
/**
 * The entry this composer is answering, with the send parameters it declared. They belong to its text and its
 * target alone: a send carries them only while the draft still holds that text and the same agent is aimed at —
 * a reader who replaces the draft or picks another agent sends an ordinary message, never one dragged into the
 * entry's execution context.
 */
let entryParams: { text: string | null; agentId: string; newSession: boolean; preview: boolean; submit: boolean } | null = null;

watch(
  () => (props.pageSkill ? JSON.stringify(props.pageSkill) : null),
  () => {
    const skill = props.pageSkill;
    const seq = ++load;
    agents.value = [];
    chosen.value = null;
    pageDefault.value = null;
    presets.value = undefined;
    waiting = null;
    entryParams = null;
    candidatesError.value = null;
    candidatesState.value = "loading";
    void readPageComposerCandidates(counter, skill)
      .then((candidates) => {
        if (seq !== load) return;
        agents.value = candidates.agents;
        // The page's registered default (the platform's own agent when it registered none), else the remembered one, else the first.
        chosen.value = composerInitialAgent(candidates, counter.preferredAgentId.value);
        pageDefault.value = candidates.defaultAgentId;
        presets.value = candidates.presetAgentIds;
        candidatesState.value = "ready";
        const asked = waiting;
        waiting = null;
        // Applied once the composer is drawn, so it opens with the entry's sentence or reports an unavailable target.
        if (asked) void nextTick(() => expand(asked));
      })
      // Permission refusal hides the composer like empty candidates; configuration and service errors stay visible in place.
      .catch((reason: unknown) => {
        if (seq !== load) return;
        waiting = null;
        if (composerCandidatesForbidden(reason)) {
          candidatesState.value = "ready";
          return;
        }
        // No candidates to open on: an entry that waited ends here, the page showing why.
        candidatesError.value = candidatesFailureReason(reason, props.labels.pageAgentUnavailable);
        candidatesState.value = "error";
      });
  },
  { immediate: true },
);
/** The agent the message goes to: the one chosen here, else the one selected when the page opened. */
const agentId = computed(() => chosen.value ?? agents.value[0]?.id ?? null);
const selectedAgent = computed(() => agents.value.find((agent) => agent.id === agentId.value) ?? null);
/** The files the message carries, as that agent can use them; another agent starts without them. */
const tray = createAttachmentTray(() => selectedAgent.value?.attachments ?? null);
watch(agentId, () => tray.clear());
/** A message carrying files is on its way while they upload; the box holds the next one back. */
const asking = ref(false);
const draft = ref("");
const sendError = ref<PlatformErrorBody | null>(null);
const sendErrorLabels = computed(() => sendError.value
  ? conversationSendErrorDisplayLabels(sendError.value, props.labels)
  : props.labels.errorDetails ?? {});

function sendFailure(reason: unknown): PlatformErrorBody {
  return platformErrorBodyFromCaught(reason, "SEND_FAILED");
}

/**
 * Why the page offered no agent. A page whose mapping or registered default is gone is the page's configuration — the
 * page's own sentence, with the service's reason for it; a network failure or a service error is shown word for word,
 * so the reader can tell a broken page from a broken connection.
 */
function candidatesFailureReason(reason: unknown, own: string): string {
  const code = (reason as { code?: unknown } | null)?.code;
  const detail = reason instanceof Error ? reason.message : String(reason);
  return code === "PAGE_DEFAULT_AGENT_UNAVAILABLE" ? `${own} ${detail}` : detail;
}

async function submit(text: string, includeTray: boolean, entryAutoSubmit = false) {
  if (!agentId.value) return;
  if (!draft.value) draft.value = text;
  const attachments = includeTray && tray.items.length ? tray : undefined;
  sendError.value = null;
  asking.value = true;
  try {
    // The entry's parameters apply to its own send and to a retry of the same text at the same target — nothing
    // else. The auto-submit itself always binds: its text never sat in the box for the draft to prove it.
    const entry = entryParams && entryParams.agentId === agentId.value
      && (entryAutoSubmit || entryParams.text === null || draft.value.includes(entryParams.text))
      ? entryParams
      : null;
    const entryOptions = entryAutoSubmit || entry?.submit || entry?.newSession || entry?.preview
      ? {
        submit: true as const,
        newSession: entry?.newSession === true || entry?.preview === true,
        pageSkill: props.pageSkill,
        ...(entry?.preview ? { preview: true as const } : {}),
      }
      : undefined;
    const accepted = attachments
      ? await counter.ask(agentId.value, text, props.page, entryOptions, attachments)
      : await counter.ask(agentId.value, text, props.page, entryOptions);
    if (accepted !== false && draft.value === text) draft.value = "";
    if (accepted !== false) entryParams = null;
  } catch (reason) {
    sendError.value = sendFailure(reason);
    // An entry's own text never sat in the box: on failure it joins the draft as the draft stands now,
    // so a handwritten draft stays and the failed text remains retryable from the same composer.
    if (entryAutoSubmit && draft.value !== text && !draft.value.endsWith(`\n\n${text}`)) {
      draft.value = draft.value ? `${draft.value}\n\n${text}` : text;
    }
  } finally {
    asking.value = false;
  }
}

async function ask(text: string) {
  await submit(text, true);
}

/**
 * A panel's conversation entry on this page (design U18): the composer takes the agent the entry names when it is one
 * of this page's candidates and applies the click's declared behavior. When the named target is unavailable, it refuses
 * without switching agents, prefilling, or submitting, and reports the refusal through `error`.
 */
const entry = shallowRef<ComposerEntry | null>(null);
const expand: PageComposerExpand = async (request) => {
  if (candidatesState.value === "loading") {
    waiting = request;
    return;
  }
  const resolved = entryAgent(request.target, agents.value, pageDefault.value, presets.value);
  if (!resolved.ok) {
    emit("error", props.labels.pageAgentUnavailable);
    return;
  }
  const named = resolved.agentId;
  entryParams = {
    text: request.prefill?.trim() || null,
    agentId: named,
    newSession: request.newSession === true,
    preview: request.preview === true,
    submit: request.submit === true,
  };
  chosen.value = named;
  const text = request.prefill?.trim();
  if (request.submit && text) {
    await submit(text, false, true);
    return;
  }
  entry.value = { text: request.prefill ?? null, seq: (entry.value?.seq ?? 0) + 1 };
};
/** The composer serves the page's entries while it is drawn or about to be: the page offers it an agent, or is being asked. */
const serve = inject(servePageComposerKey, null);
let withdraw: (() => void) | null = null;
watch(
  () => candidatesState.value === "loading" || agents.value.length > 0,
  (drawn) => {
    withdraw?.();
    withdraw = drawn && serve ? serve(expand) : null;
  },
  { immediate: true },
);
onBeforeUnmount(() => withdraw?.());
</script>

<template>
  <div v-if="agents.length || candidatesError !== null" class="page-ask">
    <p v-if="candidatesError" class="page-ask-error" role="alert">{{ candidatesError }}</p>
    <ShellComposer v-model:draft="draft" floating :busy="false" :sending="asking" :disabled="!agentId" :labels="labels" :tray="tray" :entry="entry" @send="ask">
      <template v-if="agents.length" #agent>
        <AgentPicker variant="pill" :agents="agents" :agent-id="agentId" :label="labels.agent" @select="chosen = $event" />
      </template>
    </ShellComposer>
    <ErrorDisplay v-if="sendError" class="page-ask-send-error" :error="sendError" :labels="sendErrorLabels" />
  </div>
</template>

<style scoped>
/*
 * Floating at the foot of the page, the platform's one composer: what a message asks about is the page behind it. It
 * stays one row high until the message needs more, and stands as far above the page's bottom edge as the conversation's
 * composer does above its own — one value for both. It floats over the page, folded or not, and the page keeps no room
 * for it.
 */
.page-ask {
  display: flex;
  flex-direction: column;
  width: 100%;
  padding: 0 0 var(--shell-composer-foot);
  background: none;
  box-sizing: border-box;
  pointer-events: none;
}
.page-ask-error,
.page-ask-send-error {
  pointer-events: auto;
  width: min(760px, 100%);
  margin: 0 auto var(--spacing-xs);
}
.page-ask-send-error {
  margin-top: var(--spacing-xs);
  margin-bottom: 0;
}
.page-ask-error {
  padding: var(--spacing-xs) var(--spacing-md);
  box-sizing: border-box;
  border: 1px solid var(--el-color-danger-light-5, var(--el-color-danger));
  border-radius: var(--radius-lg, 12px);
  background: var(--el-color-danger-light-9, var(--el-bg-color));
  color: var(--el-color-danger);
  font-size: var(--text-sm);
}
</style>
