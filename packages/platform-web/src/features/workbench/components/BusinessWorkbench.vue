<script setup lang="ts">
import { computed, defineComponent, h, inject, nextTick, onBeforeUnmount, onMounted, ref, shallowRef, watch, type Component, type FunctionalComponent, type PropType, type VNode } from "vue";
import { platformRoutes as routes } from "@ontomato/platform-shell/routes";
import { ElMessage } from "element-plus";
import { useI18n } from "vue-i18n";
import { isNavigationFailure, NavigationFailureType, useRoute, useRouter, type RouteLocationRaw } from "vue-router";
import {
  AgentShell, useAgentNav, useConversationDisplay, useSessionRunFeed,
  type DisplayHistory, type DisplayPage, type DisplayPageController, type DisplayView, type PageContext, type PageSelection,
  type AttachmentTray, type PanelChatHost, type PanelChatSendErrorOwner, type ShellBottomEntry, type ShellFeatureDeclaration, type ShellWorkbenchDeclaration,
  mergeUnsentDraft,
  displayRuntimeSkillRefs,
  referencedSkillsFromUnknown,
  serializeReferencedSkills,
  sameReferencedSkills,
  type AgentReferencedSkills,
  type AvailableSkillsState,
  type RuntimeSkillRef,
  openArtifactForReference,
} from "@ontomato/agent-shell-ui";
import { useLeaveConfirmation, usePageAccess, usePageAdmission, usePilotPage, useUnsavedChanges } from "@ontomato/platform-shell";
import { type PanelInstanceView } from "@ontomato/panel-runtime";
import { panelOperationNotDispatchedError, panelOperationOutcomeError } from "@ontomato/panel-runtime/core/panel-operation-outcome";
import "@ontomato/agent-shell-ui/style.css";
import type { DisplayPageAddressInput } from "@ontomato/contracts/agent-presentation";
import type { WorkbenchAppearance } from "@ontomato/contracts/workbench-appearance";
import { getWorkbenchAppearance } from "../api";
import { createAssistantClient, createAssistantFeedback, createPanelOperationSettings } from "@ontomato/platform-core/assistant-host";
import { readRememberedAgent, readRememberedSession, rememberAgent, rememberSession } from "../remembered-agent";
import { decodeHandoffSkills } from "../handoff-skills";
import { conversationAgentKey } from "../../../conversation-agent";
import { useShellLabels } from "@ontomato/platform-core/composables/useShellLabels";
import { LayoutTemplate, X } from "lucide-vue-next";
import { agentArtifactTargetSchema, agentHostRunSnapshotSchema, type AgentArtifactTarget } from "@ontomato/contracts/agent-host";
import { panelOperationConfirmationResultSchema } from "@ontomato/contracts/panel-agent";
import type { DefaultAgent } from "@ontomato/contracts/default-agent";
import { AGENT_DEFINITION, AGENT_SESSION } from "@ontomato/contracts/platform-object-identifiers";
import type { RuntimeJsonValue } from "@ontomato/contracts/agent-runtime-values";
import type { RuntimeArtifact } from "@ontomato/contracts/agent-runtime-artifacts";
import type { PlatformErrorBody } from "@ontomato/contracts/error-body";
import ReportEditorDialog from "./ReportEditorDialog.vue";
import ReportArtifactActions from "@ontomato/apps-sdk/report-actions";
import { isReportArtifactPath } from "@ontomato/contracts/agent-artifact-markdown";
import {
  personalBoardPath,
  personalBoardPinResultSchema,
  personalBoardSavePanelResultSchema,
  type PersonalBoardPinInput,
  type PersonalBoardSavePanelInput,
} from "@ontomato/contracts/platform-home";
import {
  BOARD_EDIT_PREFILL_QUERY, BOARD_EDIT_QUERY, BoardCandidateActions, boardEditTargetOf, createBoardEditTargets,
  readPersonalBoardSource, readPersonalBoards, runBoardEditTarget, type BoardEditTarget,
} from "../../personal-board";
import { ApiRequestError, nodeApiGet, nodeApiRequest } from "@ontomato/platform-core";
import DatasetActions from "./DatasetActions.vue";
import ChartFileActions from "./ChartFileActions.vue";
import WorkbenchAppearanceDialog from "./WorkbenchAppearanceDialog.vue";
import {
  PANEL_APPLICATION_PAGE_ID,
  panelApplicationPageFeature,
  workbenchFeatures,
} from "../features";
import ClarificationRenderer from "./ClarificationRenderer.vue";

defineOptions({ inheritAttrs: false });
const artifactRenderers = [
  { path: /\.clarification\.json$/i, component: ClarificationRenderer },
];

/** The workbench host's artifact business actions, shared by the native shell and panel-mounted conversations. */
const WorkbenchArtifactActions = defineComponent({
  name: "WorkbenchArtifactActions",
  props: {
    artifact: { type: Object as PropType<RuntimeArtifact>, required: true },
    title: { type: String, required: true },
    caption: { type: String, default: undefined },
    reload: { type: Function as PropType<() => void>, default: undefined },
  },
  setup(props) {
    const { locale } = useI18n();
    const edit = shallowRef<{ artifact: RuntimeArtifact; reload: () => void }>();
    const available = ref(false);
    watch(() => [props.artifact.sessionId, props.artifact.id, props.reload] as const, (_, __, onCleanup) => {
      available.value = false;
      if (!props.reload || !isReportArtifactPath(props.artifact.path)) return;
      const controller = new AbortController();
      onCleanup(() => controller.abort());
      void nodeApiGet("/assistant/report-editor", { signal: controller.signal }).then(result => {
        if (!controller.signal.aborted) available.value = result?.available === true;
      }).catch(() => {});
    }, { immediate: true });
    return () => {
      const sameSession = conversationPanelMounted.value
        && Boolean(conversationPanelHost.value)
        && conversationId.value === props.artifact.sessionId;
      const operations = sameSession ? conversationPanelHost.value?.operations ?? [] : [];
      const hasPdf = operations.some((operation) => operation.id === "chat.downloadReportPdf");
      const hasPin = operations.some((operation) => operation.id === "chat.pinToBoard");
      const hasBoardSave = operations.some((operation) => operation.id === "chat.saveBoardPanel");
      // A report pins in one step to the selected board; a chart or dataset opens the pin dialog to choose the board.
      const quickPin = hasPin && isReportArtifactPath(props.artifact.path);
      const hasSend = operations.some((operation) => operation.id === "chat.send");
      const canCreatePpt = sameSession && hasSend && conversationPanelState.value.reportSkill === true;
      return [
        h(ReportArtifactActions, {
          artifact: props.artifact,
          title: props.title,
          downloadPdf: hasPdf ? downloadReportPdf : undefined,
          pinToBoard: quickPin ? pinToBoard : undefined,
          createPpt: canCreatePpt ? createReportPpt : undefined,
          editReport: available.value && props.reload ? () => {
            edit.value = { artifact: props.artifact, reload: props.reload! };
          } : undefined,
          editLabel: locale.value.startsWith("zh") ? "编辑报告" : "Edit report",
          onOpenBoard: openBoardPage,
        }),
        ...(edit.value ? [h(ReportEditorDialog, {
          artifact: edit.value.artifact,
          onClose: () => { edit.value = undefined; },
          onSaved: () => { edit.value?.reload(); edit.value = undefined; },
        })] : []),
        h(DatasetActions, { artifact: props.artifact, title: props.title, pinToBoard: hasPin ? pinToBoard : undefined, onOpenBoard: openBoardPage }),
        h(ChartFileActions, {
          artifact: props.artifact, title: props.title, caption: props.caption, pinToBoard: hasPin ? pinToBoard : undefined, onOpenBoard: openBoardPage,
        }),
        ...(hasBoardSave ? [h(BoardCandidateActions, {
          artifact: props.artifact,
          readArtifact: (artifact: RuntimeArtifact) => client.readArtifact(artifact),
          resolveTarget: (artifact: RuntimeArtifact, candidate: PersonalBoardSavePanelInput) => boardEditTargets.resolve(artifact, candidate),
          save: saveBoardPanel,
          onOpenBoard: openBoardPage,
        })] : []),
      ];
    };
  },
});

/**
 * The agent platform's conversation and the pages it opens beside a conversation. Both editions mount it; each
 * edition may supply entries and render their pages through the `feature` slot.
 */
const props = withDefaults(
  defineProps<{
    /** Edition-specific entries of this application's column. */
    features?: ShellFeatureDeclaration[];
    defaultLogo: string;
    defaultBrandName: string;
    conversationPanel?: Component;
    /** Additional static placement props of the conversation panel implementation. */
    conversationPanelProps?: Record<string, unknown>;
    /** The application whose agents this conversation host serves; the agent platform is the default. */
    applicationId?: string;
    /** Stable shell identifier; the agent platform keeps the existing "business" value. */
    workbenchId?: string;
    /**
     * The path of this application's pure conversation entry. When set, feature-page paths stay inside this host:
     * a full feature serializes to its own path, and a side conversation serializes to this path with `?page=`.
     */
    conversationPath?: string;
    /** The application conversation entry's registered default agent. */
    defaultAgent?: DefaultAgent;
    /** Whether to read and apply the agent platform's editable appearance; application conversation hosts do not. */
    usePlatformAppearance?: boolean;
    /** Whether the column foot offers the agent platform's settings entry. */
    showAgentSettings?: boolean;
    /** Explicitly override whether the column heads with an agent picker; null keeps the host's usual rule. */
    agentPicker?: boolean | null;
    /**
     * What a composer of this host asks about, when the host's conversation entry says it in its own descriptions;
     * the agent platform keeps the generic line.
     */
    composerPlaceholder?: string;
  }>(),
  {
    features: () => [],
    applicationId: "agents",
    workbenchId: "business",
    usePlatformAppearance: true,
    showAgentSettings: true,
    agentPicker: null,
  },
);

const emit = defineEmits<{ featureAction: [id: string] }>();

const { t, locale } = useI18n();
const route = useRoute();
const router = useRouter();
const client = createAssistantClient(undefined, {
  applicationId: props.applicationId,
});
const feedback = createAssistantFeedback();
const panelOperations = createPanelOperationSettings();
const appearance = ref<WorkbenchAppearance | null>(null);
const editingBrand = ref(false);
/**
 * `?agentId=` or `?agentKind=` names the agent a link from elsewhere asks for: alone it opens a new conversation with
 * it, with `&prompt=` that conversation starts with the text, with `&prefill=` the text is placed in the composer for
 * human review without auto-sending, and with `&sessionId=` it reopens that conversation. `&skills=` beside `&prompt=`
 * carries the skill references the page's composer sent with the text; they go with it in the same handoff.
 */
const queryText = (value: unknown) => (typeof value === "string" ? value : null);
const requestedAgent = () => queryText(route.query.agentId);
const requestedAgentKind = () => queryText(route.query.agentKind);
const agentId = ref<string | null>(props.applicationId === "agents" ? readRememberedAgent() : null);

/**
 * What sits beside the conversation is this application's display (`useConversationDisplay`): the one controller its
 * pages are mounted from. The platform assembly resolves each page address, and the page's own navigation to such a
 * page is handed back to the display rather than to the browser's address. Any other address of the platform, such as
 * a conversation with the page beside it, opens at its own address, as a link in an answer does.
 */
const resolvePilot = usePilotPage()((address) => {
  if (display.resolves(address)) void display.navigate(address, { history: "push" });
  else void router.push(address);
});
const pilot = (address: string) => resolvePilot(address);

/** An in-app address that names a page this assembly mounts beside a conversation; a host elsewhere is never one. */
function featureForAddress(address: string): ShellFeatureDeclaration | null {
  const path = address.split("?", 1)[0];
  return props.features.find((feature) => feature.address && feature.address.split("?", 1)[0] === path) ?? null;
}

function resolvePage(href: string): DisplayPage | null {
  const address = href.replace(/^#/, "");
  if (!address.startsWith("/") || address.startsWith("//")) return null;
  const page = pilot(address);
  if (!page) return null;
  const feature = featureForAddress(address);
  return { featureId: feature?.id ?? page.id, address, instance: page.instance ?? address };
}

let displayNavigation: string | null = null;

/**
 * Enlarging a page opens its own address. A page beside the conversation rides as `?page=`; a move within the same
 * route replaces the address unless it follows a link.
 */
async function serialize(page: DisplayPage | null, view: DisplayView, history: DisplayHistory): Promise<boolean> {
  const { page: _page, pageView: _pageView, ...rest } = route.query;
  const preserveConversation = page && router.resolve(page.address).meta.preserveConversation === true;
  const pageQuery = page ? { page: page.address, ...(preserveConversation && view === "full" ? { pageView: "full" } : {}) } : {};
  const to: RouteLocationRaw = props.conversationPath
    ? page && view === "full" && !preserveConversation
      ? page.address
      : { path: props.conversationPath, query: pageQuery, hash: route.hash }
    : page && view === "full" && display.view.value === "side" && !preserveConversation
      ? page.address
      : { query: { ...rest, ...pageQuery }, hash: route.hash };
  const destination = router.resolve(to);
  const target = destination.fullPath;
  displayNavigation = target;
  try {
    const failure = await (history === "push" || destination.path !== route.path ? router.push(to) : router.replace(to));
    return !failure || isNavigationFailure(failure, NavigationFailureType.duplicated);
  } finally {
    if (displayNavigation === target) displayNavigation = null;
  }
}

/** Leaving a native page's draft asks first, by the platform's own question; a panel answers for itself. */
const leave = useLeaveConfirmation();
const admitPage = usePageAdmission();
const display = useConversationDisplay({
  features: () => workbench.value.features,
  resolve: resolvePage,
  feature: (id) => {
    const feature = workbench.value.features.find((entry) => entry.id === id && entry.address);
    return feature?.address ? resolvePage(feature.address) : null;
  },
  ...(admitPage ? { admit: (address: string) => admitPage(address) } : {}),
  serialize,
  context: (page, reported) => ({
    url: page.address,
    label: pageLabel(page.featureId, reported),
    selection: selectionIn(page, reported),
    ...(reported?.highlights?.length ? { highlights: reported.highlights } : {}),
    ...(reported?.state && Object.keys(reported.state).length ? { state: reported.state } : {}),
    ...(reported?.forms?.length ? { forms: reported.forms } : {}),
  }),
  leave: { leaves: (address) => leave.leaves(address?.split("?")[0] ?? ""), confirm: () => leave.confirm() },
});
let activePageController: DisplayPageController | null = null;
function registerActivePageController(instance: string, controller: DisplayPageController) {
  activePageController = controller;
  const unregister = display.registerPageController(instance, controller);
  return () => {
    if (activePageController === controller) activePageController = null;
    unregister();
  };
}
// Keep the platform unsaved-changes guard (route leaves, same-path side-pane history Back, and beforeunload) informed.
useUnsavedChanges({
  dirty: () => display.isDirty.value,
  paths: () => [route.path],
  guardSamePath: (fullPath) => {
    if (fullPath === displayNavigation) return Promise.resolve(true);
    const nextPage = queryText(router.resolve(fullPath).query.page);
    const currentPage = queryText(route.query.page);
    if (nextPage === currentPage) return Promise.resolve(true);
    const nextBase = nextPage?.split("?", 1)[0] ?? null;
    const currentBase = currentPage?.split("?", 1)[0] ?? null;
    if (nextBase !== currentBase) return leave.confirm();
    return activePageController?.guardNavigation?.({ address: nextPage! }) ?? Promise.resolve(true);
  },
});
// A native entry becomes resolvable beside the conversation when the reader's application catalog arrives.
watch(
  () => {
    const embedded = queryText(route.query.page);
    if (embedded && pilot(embedded)) {
      if (router.resolve(embedded).meta.preserveConversation === true) {
        return { address: embedded, view: route.query.pageView === "full" ? "full" as const : "side" as const };
      }
      return props.conversationPath
        ? { address: embedded, view: "side" as const }
        : { address: embedded, view: undefined };
    }
    if (props.conversationPath && route.path !== props.conversationPath) {
      const address = route.fullPath;
      if (pilot(address)) return { address, view: "full" as const };
    }
    return null;
  },
  (target) => display.follow(target?.address ?? null, target?.view),
  { immediate: true },
);
/** The page the display shows, mounted from its address by the assembly's registry. */
const pilotPage = computed(() => (display.page.value ? pilot(display.page.value.address) : null));
const pageAddress = computed(() => display.page.value?.address ?? null);
const inAgentSettings = computed(() => {
  const path = pageAddress.value?.split("?")[0];
  return path === routes.agents.path || path === `${routes.agents.path}/detail`;
});
const inPanelApplication = computed(() => display.page.value?.featureId === PANEL_APPLICATION_PAGE_ID);
const pageFull = computed(() => display.feature.value?.withConversation === true && display.view.value === "full");

/** The open conversation. The address carries it while a page beside it is shown. */
const conversationId = ref<string | null>(null);
const conversationPanelHost = shallowRef<(Pick<PanelInstanceView, "applyState" | "invoke"> & {
  renderAgentPicker?(): VNode | null;
  operations?: readonly { id: string }[];
}) | null>(null);
const ConversationAgentPicker: FunctionalComponent = () => conversationPanelHost.value?.renderAgentPicker?.() ?? null;
const conversationPanelState = shallowRef<Readonly<Record<string, RuntimeJsonValue>>>({});
const conversationPanelMounted = ref(false);
const panelChoosesAgents = computed(() => Boolean(props.conversationPanel));
const conversationAgentPickerShown = computed(() => panelChoosesAgents.value && props.agentPicker !== false);
let pendingPrefill: string | null = null;
/** Prevent a stale panel state emission from reopening the session the reader just left. */
let pendingNewConversation = false;
function writeConversationDraft(value: string) {
  if (!conversationPanelMounted.value || !conversationPanelHost.value) {
    pendingPrefill = value;
  } else if (value !== conversationPanelState.value.draft) {
    conversationPanelHost.value.applyState({ draft: value });
  }
}
const conversationDraft = computed({
  get: () => queryText(conversationPanelState.value.draft) ?? "",
  set: writeConversationDraft,
});
let pendingReferencedSkills: AgentReferencedSkills | null = null;
let conversationReferencedSkillsRevision = 0;
let expectedSentSkillClear: AgentReferencedSkills | null = null;
function writeConversationReferencedSkills(value: AgentReferencedSkills, readerEdit = true) {
  const next = value.map(({ skill, title }) => ({ skill, ...(title === undefined ? {} : { title }) }));
  if (readerEdit) {
    // The composer clears the just-sent chips itself. Treat only that immediate automatic emptying as neutral;
    // every later reader edit revisions the draft so a late failure cannot resurrect references the reader removed.
    if (
      expectedSentSkillClear
      && !next.length
      && sameReferencedSkills(conversationReferencedSkills.value, expectedSentSkillClear)
    ) {
      expectedSentSkillClear = null;
    } else {
      expectedSentSkillClear = null;
      conversationReferencedSkillsRevision++;
    }
  }
  if (!conversationPanelMounted.value || !conversationPanelHost.value) {
    pendingReferencedSkills = next;
    return;
  }
  pendingReferencedSkills = null;
  if (!sameReferencedSkills(referencedSkillsFromUnknown(conversationPanelState.value.referencedSkills), next)) {
    conversationPanelHost.value.applyState({ referencedSkills: serializeReferencedSkills(next) });
  }
}
const conversationReferencedSkills = computed({
  get: () => referencedSkillsFromUnknown(conversationPanelState.value.referencedSkills),
  set: (value: AgentReferencedSkills) => writeConversationReferencedSkills(value),
});

/** Restores a failed submission only while the reader has not revised the skill references since that send began. */
function restoreSkillsIfStillEmpty(
  skills: AgentReferencedSkills | undefined,
  stillCurrent: () => boolean,
  revision: number,
) {
  if (!skills?.length || !stillCurrent() || revision !== conversationReferencedSkillsRevision
    || conversationReferencedSkills.value.length) return;
  writeConversationReferencedSkills(skills, false);
}
const conversationReady = computed(() => conversationPanelMounted.value && conversationPanelState.value.status === "ready");
const sendingFromPane = ref(false);
const pageSendError = computed(() => {
  const failure = conversationPanelState.value.sendError;
  return failure && typeof failure === "object" && !Array.isArray(failure) ? failure as unknown as PlatformErrorBody : null;
});
const selectedPageAgent = computed(() => {
  if (!conversationPanelMounted.value || !conversationId.value || !display.pageSkill.value) return null;
  const { agentTarget, sessionId, selectedAgentDisplay, status } = conversationPanelState.value;
  if (status !== "ready" || sessionId !== conversationId.value) return null;
  if (!agentTarget || typeof agentTarget !== "object" || !("primaryKey" in agentTarget)) return null;
  if (!selectedAgentDisplay || typeof selectedAgentDisplay !== "object" || Array.isArray(selectedAgentDisplay)) return null;
  const { id, name, icon } = selectedAgentDisplay;
  if (typeof id !== "string" || id !== agentId.value || id !== agentTarget.primaryKey
      || typeof name !== "string" || (icon !== null && typeof icon !== "string")) return null;
  return { id, name, icon };
});
const cancelRunId = computed(() => {
  const { sessionTarget, cancelRunId } = conversationPanelState.value;
  return sessionTarget && typeof sessionTarget === "object" && "primaryKey" in sessionTarget
    && sessionTarget.primaryKey === conversationId.value ? queryText(cancelRunId) : null;
});
const shellAvailableSkills = shallowRef<AvailableSkillsState>(undefined);
let availableSkillsLoad = 0;
watch([agentId, locale], ([agent]) => {
  const seq = ++availableSkillsLoad;
  shellAvailableSkills.value = undefined;
  if (!agent) return;
  void Promise.resolve().then(() => client.listAvailableSkills(agent)).then((skills) => {
    if (seq === availableSkillsLoad && agentId.value === agent) shellAvailableSkills.value = skills;
  }).catch(() => {
    // A failed read is no answer: the reader's chips stay and ordinary chat goes on; it never stands in for an empty list.
    if (seq === availableSkillsLoad && agentId.value === agent) shellAvailableSkills.value = null;
  });
}, { immediate: true });

const shell = ref<InstanceType<typeof AgentShell> | null>(null);
/** The mounted `AgentChat` is the single owner of this conversation's send error state. */
let sendErrorOwner: PanelChatSendErrorOwner | null = null;
const conversationServices: Pick<
  PanelChatHost,
  "feedback" | "panelOperations" | "pageLinks" | "artifactRenderers" | "artifactActions" | "registerSendErrorOwner" | "interceptSend"
> = {
  feedback,
  panelOperations,
  pageLinks,
  artifactRenderers,
  artifactActions: WorkbenchArtifactActions,
  registerSendErrorOwner(owner) {
    sendErrorOwner = owner;
    return () => {
      if (sendErrorOwner === owner) sendErrorOwner = null;
    };
  },
  async interceptSend(text, attachments, referencedSkills) {
    const preview = await (shell.value?.retryPreviewSend(text, attachments, referencedSkills) ?? Promise.resolve("pass" as const));
    if (preview === "handled" || !pendingBoardEdit.value) return preview;
    // The reader's message after an explicit "Edit with an agent" carries the bound board's source, so the host sends
    // it; a failure is shown through the conversation's send error and the text stays in the composer.
    if (await sendInConversation(text, false, attachments, false, referencedSkills) && conversationDraft.value === text) {
      conversationDraft.value = "";
    }
    return "handled";
  },
};

function objectTarget(className: string, primaryKey: string | null) {
  return primaryKey ? { className, primaryKey } : null;
}

function reportConversationState(state: Readonly<Record<string, RuntimeJsonValue>>) {
  conversationPanelState.value = state;
  const id = queryText(state.sessionId);
  if (pendingNewConversation) {
    const target = state.sessionTarget;
    const targetId = target && typeof target === "object" && "primaryKey" in target
      ? queryText(target.primaryKey)
      : null;
    if (id !== null || targetId !== null) return;
    pendingNewConversation = false;
  }
  if (id && conversationId.value === null && state.sessionTarget && typeof state.sessionTarget === "object"
    && "primaryKey" in state.sessionTarget && state.sessionTarget.primaryKey === id) {
    conversationId.value = id;
    void nav.loadSessions();
  }
  const agent = queryText(state.agentId);
  const target = state.agentTarget;
  const selectedAgent = target && typeof target === "object" && "primaryKey" in target ? queryText(target.primaryKey) : null;
  if (agent && selectedAgent === agent && id === conversationId.value && agent !== agentId.value) nav.adoptAgent(agent);
  else if (panelChoosesAgents.value && selectedAgent && selectedAgent !== agentId.value) {
    if (state.requestedSessionId === id && id !== null) nav.adoptAgent(selectedAgent);
    else agentId.value = selectedAgent;
  }
}

watch(conversationPanelMounted, (mounted) => {
  if (!mounted) conversationPanelState.value = {};
});
watch([agentId, conversationId, conversationPanelMounted], ([agent, session, ready], old) => {
  if (!ready) return;
  const patch = {
    ...(old[0] !== agent || !old[2] ? { agentTarget: objectTarget(AGENT_DEFINITION, agent) } : {}),
    ...(old[1] !== session || !old[2] ? { sessionTarget: objectTarget(AGENT_SESSION, session) } : {}),
    ...(pendingPrefill !== null ? { draft: pendingPrefill } : {}),
    ...(pendingReferencedSkills !== null ? { referencedSkills: serializeReferencedSkills(pendingReferencedSkills) } : {}),
  };
  pendingPrefill = null;
  pendingReferencedSkills = null;
  conversationPanelHost.value!.applyState(patch);
}, { flush: "sync" });

async function invokeChatOperation(
  operation: "createSession" | "send" | "cancel" | "pinToBoard" | "saveBoardPanel",
  input?: Record<string, unknown>,
  preserveDraft = false,
) {
  const port = conversationPanelHost.value;
  if (!port || !conversationPanelMounted.value) throw new Error(t("assistant.loadFailed"));
  const releasePreserve = preserveDraft ? sendErrorOwner?.preserveDraftOnNextSend?.() : undefined;
  let pending: Promise<unknown>;
  try {
    pending = port.invoke(`chat.${operation}`, input);
  } finally {
    releasePreserve?.();
  }
  const value = await pending;
  if (!value || typeof value !== "object" || !("decision" in value)) throw new Error(t("assistant.loadFailed"));
  const receipt = panelOperationConfirmationResultSchema.parse({
    decision: value.decision,
    ...("response" in value ? { response: value.response } : {}),
  });
  if (receipt.decision === "cancel") return null;
  if (receipt.response.kind === "not-dispatched") throw panelOperationNotDispatchedError(receipt.response);
  const outcome = receipt.response.outcome;
  if (outcome?.kind === "success") return outcome.data;
  const sendOperation = operation === "send" || operation === "createSession";
  const unknownMessage = sendOperation
    ? labels.value.sendOutcomeUnknown ?? t("assistant.sendOutcomeUnknown")
    : t("platform.operationUnknown", { message: "" }).trim();
  const fallback = sendOperation ? labels.value.sendFailed ?? t("assistant.sendFailed") : t("assistant.loadFailed");
  throw panelOperationOutcomeError(outcome, fallback, unknownMessage);
}

async function downloadReportPdf(artifactId: string) {
  const port = conversationPanelHost.value;
  if (!port || !conversationPanelMounted.value) throw new Error(t("assistant.loadFailed"));
  await port.invoke("chat.downloadReportPdf", { artifactId });
}

/** Pins a conversation result through the conversation's registered `personalBoards.pin`; null when the reader cancelled. */
async function pinToBoard(input: PersonalBoardPinInput) {
  const data = await invokeChatOperation("pinToBoard", input);
  return data === null ? null : personalBoardPinResultSchema.parse(data);
}

/** Saves a reviewed board candidate through the conversation's registered `personalBoards.savePanel`, as the reader. */
async function saveBoardPanel(input: PersonalBoardSavePanelInput) {
  const data = await invokeChatOperation("saveBoardPanel", input);
  return data === null ? null : personalBoardSavePanelResultSchema.parse(data);
}

/**
 * The board each run was explicitly given to edit: a candidate is reviewed strictly against the target its own run
 * holds, bound when that run's edit message was sent here or, after a reload, read from the single server-verified
 * `boardEditTarget` recorded on that run's user message.
 */
const boardEditTargets = createBoardEditTargets(async (origin) => {
  try {
    const snapshot = agentHostRunSnapshotSchema.parse(
      await nodeApiGet(`/assistant/sessions/${encodeURIComponent(origin.sessionId)}/runs/${encodeURIComponent(origin.runId)}`),
    );
    return runBoardEditTarget(origin.runId, snapshot.messages);
  } catch (error) {
    if (error instanceof ApiRequestError && error.status === 404) return null;
    throw error;
  }
});
/**
 * The board the reader explicitly asked an agent to edit ("Edit with an agent" on one of their own board tabs), waiting
 * for the reader's next message: only that message carries `boardEditTarget`. An ordinary message never carries one.
 */
const pendingBoardEdit = ref<BoardEditTarget | null>(null);
let boardEditIntentEpoch = 0;
let adoptingCreatedSession = false;
function clearPendingBoardEdit() {
  boardEditIntentEpoch++;
  pendingBoardEdit.value = null;
}
watch(conversationId, (next, previous) => {
  // Moving to another conversation (anything except adopting the session created by this send) drops any pending or in-flight edit.
  if (next !== previous && !adoptingCreatedSession) clearPendingBoardEdit();
}, { flush: "sync" });
watch(agentId, (next, previous) => {
  // Switching away from an already-selected agent drops any pending or in-flight edit; initial agent resolution keeps it.
  if (previous !== null && next !== previous) clearPendingBoardEdit();
}, { flush: "sync" });

/** Why the bound board could not go with the message, as the send's own visible failure. */
function boardSourceFailure(error: unknown) {
  const reason = error instanceof Error && error.message ? error.message : String(error);
  return new Error(t("personalBoard.edit.sourceFailed", { reason }));
}

/**
 * "Edit with an agent" on a personal board tab opens the conversation at `?editBoard=<panelId>`: the board is checked
 * against the reader's own boards, shown beside the conversation, and bound to the reader's next message; the request's
 * opening sentence goes into the composer for the reader to review. Nothing is read from or uploaded for the board yet.
 */
async function beginBoardEdit(panelId: string, prefill: string | null) {
  const epoch = ++boardEditIntentEpoch;
  pendingBoardEdit.value = null;
  const startAgent = agentId.value;
  const startSession = conversationId.value;
  const stillCurrent = () =>
    !unmounted.value
    && epoch === boardEditIntentEpoch
    && (startAgent === null || agentId.value === startAgent)
    && conversationId.value === startSession;
  const { [BOARD_EDIT_QUERY]: _board, [BOARD_EDIT_PREFILL_QUERY]: _prefill, ...query } = route.query;
  await router.replace({ query, hash: route.hash });
  if (!stillCurrent()) return;
  let checked: ReturnType<typeof boardEditTargetOf>;
  try {
    checked = boardEditTargetOf((await readPersonalBoards()).boards, panelId);
  } catch (error) {
    if (stillCurrent()) ElMessage.error(boardSourceFailure(error).message);
    return;
  }
  if (!stillCurrent()) return;
  if (!checked.ok) {
    ElMessage.error(t(checked.reason === "not-editable" ? "personalBoard.edit.notEditable" : "personalBoard.edit.notYourBoard"));
    return;
  }
  await display.navigate(personalBoardPath(panelId), { view: "side", history: "replace" });
  if (!stillCurrent()) return;
  pendingBoardEdit.value = checked.target;
  if (prefill) writeConversationDraft(mergeUnsentDraft(conversationDraft.value, prefill));
  ElMessage.info(t("personalBoard.edit.started", { name: checked.target.name }));
}

let paneSubmission = 0;
function resetPaneSubmission() {
  pendingNewConversation = true;
  paneSubmission++;
  sendingFromPane.value = false;
  clearPendingBoardEdit();
}

async function sendInConversation(
  text: string,
  continuation = false,
  attachments?: AttachmentTray,
  programmaticUnsent = false,
  referencedSkills?: RuntimeSkillRef[],
  mirroredDraft = false,
) {
  const agent = agentId.value;
  if (!agent || !conversationReady.value || sendingFromPane.value) return false;
  const request = ++paneSubmission;
  // Only the reader's own message after an explicit "Edit with an agent" carries the board; a programmatic send never does.
  const boardEdit = programmaticUnsent ? null : pendingBoardEdit.value;
  let session = conversationId.value;
  if (continuation && !session) return false;
  const preserveComposerDraft = programmaticUnsent && !mirroredDraft;
  const submittedIds = attachments?.items.length ? new Set(attachments.items.map((item) => item.id)) : null;
  // A handed-over question (programmatic) carries the references its page composer sent; no composer held them here.
  const wireSkills = referencedSkills?.length ? referencedSkills : undefined;
  const sentSkills = wireSkills
    ? displayRuntimeSkillRefs(wireSkills, shellAvailableSkills.value, conversationReferencedSkills.value)
    : undefined;
  const referencedSkillsRevisionAtSend = conversationReferencedSkillsRevision;
  if (sentSkills && !programmaticUnsent) expectedSentSkillClear = sentSkills;
  sendingFromPane.value = true;
  // Clear any prior send/upload error at the single owner as soon as a new attempt starts, including before
  // attachment uploads begin.
  sendErrorOwner?.clear();
  // A programmatic send's text was never the reader's edit: a failure merges it into the draft as the draft
  // stands then, but only while the composer still shows the conversation the send targeted — the same agent
  // and session it started on. After the reader moves away the failure writes nothing anywhere.
  const stillTargeted = () => !unmounted.value && request === paneSubmission
    && agentId.value === agent && conversationId.value === session;
  const restoreReferencedSkills = () => restoreSkillsIfStillEmpty(sentSkills, stillTargeted, referencedSkillsRevisionAtSend);
  const restoreSubmittedText = () => {
    if (!stillTargeted()) return;
    // A hand-written send is restored only into a still-empty box; programmatic text joins whatever is there.
    if (programmaticUnsent) mergeUnsentIntoDraft(text);
    else if (!conversationDraft.value) conversationDraft.value = text;
  };
  try {
    const context = display.pageContext.value;
    const suffix = conversationPanelState.value.contextSuffix;
    const line = suffix && typeof suffix === "object" && "sessionId" in suffix && suffix.sessionId === session
      && "suffix" in suffix && typeof suffix.suffix === "string" ? suffix.suffix : "";
    const binding = feed.stream?.binding;
    const pageSkillContext = display.pageSkill.value;
    const initialPage = context ? display.pageSnapshot(context) : undefined;
    if (!session) {
      const created = await invokeChatOperation("createSession", undefined, preserveComposerDraft);
      if (!created || request !== paneSubmission || agentId.value !== agent || conversationId.value || unmounted.value) return false;
      const id = queryText(created.sessionId);
      if (!id) throw new Error(t("assistant.loadFailed"));
      adoptingCreatedSession = true;
      try {
        conversationId.value = id;
      } finally {
        adoptingCreatedSession = false;
      }
      session = id;
      void nav.loadSessions();
    }
    await nextTick();
    if (request !== paneSubmission || unmounted.value || agentId.value !== agent || conversationId.value !== session) return false;
    const sessionId = session;
    let files: Awaited<ReturnType<AttachmentTray["upload"]>> | undefined;
    try {
      files = submittedIds
        ? await attachments!.upload((file, name) => client.uploadInput(sessionId, file, name), sessionId, submittedIds)
        : undefined;
    } catch (error) {
      // Upload runs before the send operation starts, so report it directly through the conversation's single
      // send-error owner; both full-page and side-pane composers then reflect the exact same failure state.
      if (!unmounted.value && request === paneSubmission && agentId.value === agent && conversationId.value === session) {
        sendErrorOwner?.settleSend?.();
        sendErrorOwner?.fail(error);
      }
      restoreReferencedSkills();
      restoreSubmittedText();
      return false;
    }
    if (request !== paneSubmission || unmounted.value || agentId.value !== agent || conversationId.value !== session) return false;
    let boardTarget: BoardEditTarget | null = null;
    if (boardEdit) {
      try {
        const source = await readPersonalBoardSource(boardEdit.panelId);
        if (source.panelId !== boardEdit.panelId) {
          throw new Error(`The board source answered for '${source.panelId}', not '${boardEdit.panelId}'`);
        }
        boardTarget = { panelId: source.panelId, name: source.name, expectedRevision: source.revision };
      } catch (error) {
        // The message was meant to carry this board: it is not sent without it, and the reader sees why.
        if (!unmounted.value && request === paneSubmission && agentId.value === agent && conversationId.value === session) {
          const failure = boardSourceFailure(error);
          if (sendErrorOwner) {
            sendErrorOwner.settleSend?.();
            sendErrorOwner.fail(failure);
          } else {
            ElMessage.error(failure.message);
          }
        }
        restoreReferencedSkills();
        restoreSubmittedText();
        return false;
      }
    }
    if (request !== paneSubmission || unmounted.value || agentId.value !== agent || conversationId.value !== session) return false;
    const sendInput: Record<string, unknown> = {
      message: line ? `${text}\n\n${line}` : text,
      ...(files ? { attachments: files } : {}),
      ...(boardTarget ? { boardEditTarget: { panelId: boardTarget.panelId, expectedRevision: boardTarget.expectedRevision } } : {}),
      ...(pageSkillContext ? { pageSkillContext } : {}),
      ...(binding ? { presentationBinding: { ...binding, ...(initialPage ? { initialPage } : {}) } } : {}),
      ...(wireSkills ? { referencedSkills: [...wireSkills] } : {}),
    };
    const preserveDraftOnSend = programmaticUnsent && (
      !mirroredDraft
      || conversationReferencedSkills.value.length > 0
      || conversationReferencedSkillsRevision !== referencedSkillsRevisionAtSend
      || conversationDraft.value !== text
    );
    const receipt = await invokeChatOperation("send", sendInput, preserveDraftOnSend);
    if (receipt === null) {
      restoreReferencedSkills();
      restoreSubmittedText();
    }
    if (receipt !== null && submittedIds) {
      attachments!.clear(submittedIds);
    }
    if (receipt !== null && boardTarget) {
      // The edit message went with its board: bind strictly to the run that accepted it, and clear the one-shot intent.
      const delivery = receipt && typeof receipt === "object" && "delivery" in receipt ? receipt.delivery : null;
      const receiptRunId = delivery && typeof delivery === "object" && "runId" in delivery ? queryText(delivery.runId) : null;
      if (receiptRunId) boardEditTargets.bind(sessionId, receiptRunId, boardTarget);
      if (pendingBoardEdit.value === boardEdit) clearPendingBoardEdit();
    }
    if (receipt !== null && conversationId.value === session && display.view.value === "full") {
      await display.setView("side");
    }
    return receipt !== null;
  } catch {
    restoreReferencedSkills();
    restoreSubmittedText();
    return false;
  } finally {
    if (request === paneSubmission) sendingFromPane.value = false;
  }
}

function handleShellSend(text: string, attachments?: AttachmentTray, options?: { programmatic?: boolean; referencedSkills?: RuntimeSkillRef[] }) {
  void sendInConversation(text, false, attachments, options?.programmatic === true, options?.referencedSkills);
}

function handlePreviewSendError(error: PlatformErrorBody | null) {
  if (error) sendErrorOwner?.fail(error);
  else sendErrorOwner?.clear();
}

async function createReportPpt(message: string, artifact: RuntimeArtifact) {
  const id = conversationId.value;
  if (!id || id !== artifact.sessionId || !conversationReady.value || sendingFromPane.value) {
    throw new Error(labels.value.working);
  }
  // The current report can include user edits that live outside the agent's original workspace snapshot.
  const report = await nodeApiRequest(`/assistant/sessions/${encodeURIComponent(id)}/artifacts/${encodeURIComponent(artifact.id)}/content`);
  const etag = report.headers.get("ETag");
  if (conversationId.value !== id) throw new Error(labels.value.working);
  if (!etag || etag === `"${artifact.sha256}"`) {
    await report.body?.cancel();
    return continueInConversation(message);
  }
  const input = await client.uploadInput(id, await report.blob(), `report-for-ppt-${Date.now()}.md`);
  if (conversationId.value !== id) throw new Error(labels.value.working);
  const instruction = locale.value.startsWith("zh")
    ? `请以 ${input.path} 中的当前报告正文为准。报告引用的图表和附件仍从原报告对应的路径读取。`
    : `Use ${input.path} as the current report body. Resolve charts and attachments against the original report path.`;
  await continueInConversation(`${message}\n\n${instruction}`);
}

async function continueInConversation(text: string) {
  if (!agentId.value || !conversationReady.value || sendingFromPane.value || !conversationId.value) {
    throw new Error(labels.value.working);
  }
  // Continuation sends (report PPT, dataset scope adjustment) use the conversation's single send-error owner
  // and draft preservation so failures appear below the composer rather than in a second toolbar or dialog surface.
  await sendInConversation(text, true, undefined, true);
}

async function cancelInConversation() {
  const runId = cancelRunId.value;
  if (!runId) return;
  // The conversation's `cancel` observer records the structured error (including 504 diagnostics) below the composer.
  await invokeChatOperation("cancel", { runId }).catch(() => undefined);
}

let linkedSessionAdmission = 0;

async function waitForConversationPanel() {
  if (!props.conversationPanel) return false;
  if (!conversationPanelMounted.value && !unmounted.value) {
    await new Promise<void>(resolve => {
      const stop = watch([conversationPanelMounted, unmounted], ([mounted, disposed]) => {
        if (mounted || disposed) { stop(); resolve(); }
      });
    });
  }
  return !unmounted.value && conversationPanelMounted.value;
}

async function admitLinkedSession(id: string) {
  const admission = ++linkedSessionAdmission;
  if (conversationId.value === id) return true;
  if (!await waitForConversationPanel() || admission !== linkedSessionAdmission || !conversationPanelHost.value) return false;
  const host = conversationPanelHost.value;
  host.applyState({ requestedSessionId: id });
  // Give the member the new request before interpreting its current report. Intermediate reports may be coalesced.
  await nextTick();
  const outcome = () => {
    if (admission !== linkedSessionAdmission || unmounted.value || !conversationPanelMounted.value) return false;
    const state = conversationPanelState.value;
    if (state.requestedSessionId !== id) return null;
    if (state.status === "ready" && state.sessionId === id) return true;
    if (state.status === "forbidden" || state.status === "error" || state.status === "other-application") return false;
    return null;
  };
  const ready = outcome() ?? await new Promise<boolean>(resolve => {
    const stop = watch(outcome, result => {
      if (result !== null) { stop(); resolve(result); }
    }, { flush: "sync" });
  });
  if (admission !== linkedSessionAdmission || unmounted.value) return false;
  host.applyState({ requestedSessionId: null });
  return ready;
}

function openLinkedSession(id: string) {
  void admitLinkedSession(id).then(admitted => {
    if (admitted) conversationId.value = id;
  });
}

watch(
  () => route.query.sessionId,
  (id, previous) => {
    // Display-driven navigation (agent present / side-pane links) never alters the viewed conversation.
    if (displayNavigation !== null) return;
    if (props.conversationPath && route.path !== props.conversationPath) return;
    if (requestedAgent() || requestedAgentKind()) return;
    if (typeof id === "string" && id !== conversationId.value) openLinkedSession(id);
    else if (id == null && typeof previous === "string") {
      linkedSessionAdmission++;
      if (conversationPanelMounted.value) conversationPanelHost.value?.applyState({ requestedSessionId: null });
      conversationId.value = null;
    }
  },
  { flush: "sync" },
);

const displayedConversationArtifact = computed<AgentArtifactTarget | null>(() => {
  const target = display.target.value;
  if (target?.kind !== "artifact" || target.open.artifact.sessionId !== conversationId.value) return null;
  const { artifact: { sessionId, runId, path }, title } = target.open;
  return { sessionId, runId, path, ...(title && { title }) };
});

function sameArtifact(left: AgentArtifactTarget | null, right: AgentArtifactTarget | null) {
  return left?.sessionId === right?.sessionId && left?.runId === right?.runId && left?.path === right?.path;
}

function reportDisplayedArtifact() {
  if (!conversationPanelMounted.value) return;
  const reported = agentArtifactTargetSchema.safeParse(conversationPanelState.value.artifact).data ?? null;
  const displayed = displayedConversationArtifact.value;
  if (!sameArtifact(reported, displayed) || reported?.title !== displayed?.title) {
    conversationPanelHost.value?.applyState({ artifact: displayed });
  }
}

watch(display.target, (target, previous) => {
  if (target?.kind === "artifact" || previous?.kind === "artifact") reportDisplayedArtifact();
});

watch(() => conversationPanelState.value.artifact, async (value, _old, onCleanup) => {
  const displayed = displayedConversationArtifact.value;
  if (value === null && displayed) {
    await display.close();
    return;
  }
  const parsed = agentArtifactTargetSchema.safeParse(value);
  if (!parsed.success || parsed.data.sessionId !== conversationId.value) return;
  const target = parsed.data;
  if (sameArtifact(target, displayed)) {
    const shown = display.target.value;
    if (shown?.kind === "artifact" && target.title) display.nameArtifact(shown.open.key, target.title);
    return;
  }
  let watching = true;
  onCleanup(() => { watching = false; });
  try {
    const artifact = await client.resolveArtifact(target.sessionId, target.runId, target.path);
    if (!watching || conversationId.value !== target.sessionId) return;
    if (!artifact || !await display.openArtifact(openArtifactForReference({ artifact, referenceRunId: target.runId, title: target.title ?? artifact.path.split("/").at(-1)! }))) {
      if (watching) reportDisplayedArtifact();
    }
  } catch (error) {
    if (watching) {
      reportDisplayedArtifact();
      ElMessage.error(error instanceof Error ? error.message : String(error));
    }
  }
});

/**
 * An answer may link a page of the platform; the shell asks here rather than importing another application's routes.
 * Any other page of the platform that the router can resolve opens at its real address. A host outside the platform is
 * never one of these.
 */
function pageLinks(href: string): (() => void) | null {
  const address = href.replace(/^#/, "");
  if (!address.startsWith("/") || address.startsWith("//")) return null;
  const resolved = router.resolve(address);
  const leaf = resolved.matched.at(-1);
  if (!leaf || leaf.redirect) return null;
  return () => void router.push({ path: resolved.path, query: resolved.query, hash: resolved.hash });
}

watch(agentId, (id) => {
  if (id) rememberAgent(id);
});
/** The platform's rail marks the agent this conversation talks to while it is shown. */
const agentReport = inject(conversationAgentKey, null)?.claim(props.applicationId);
watch(agentId, (id) => agentReport?.update(id), { immediate: true });
onBeforeUnmount(() => agentReport?.release());
// The conversation this tab holds is what a page's own composer goes on in: same tab, same agent.
watch(conversationId, (id) => {
  if (id && agentId.value) rememberSession(agentId.value, id);
});

/** What the reader calls a page this application opens beside the conversation. */
function pageLabel(_id: string, reported: PageContext | null): string {
  return reported?.label ?? "";
}

/** What the reader has selected in the page. A panel reports its own selection once it has one. */
function selectionIn(page: DisplayPage, reported: PageContext | null): readonly PageSelection[] {
  if (page.featureId === PANEL_APPLICATION_PAGE_ID) return reported?.selection ?? [];
  return [];
}

const labels = useShellLabels();
/** The shell's labels, with the host conversation entry's own line for its composers when the host names one. */
const shellLabels = computed(() => props.composerPlaceholder
  ? { ...labels.value, placeholder: props.composerPlaceholder }
  : labels.value);
const workbench = computed<ShellWorkbenchDeclaration>(() => ({
  id: props.workbenchId,
  label: appearance.value?.brand?.name || props.defaultBrandName,
  features: workbenchFeatures(
    props.features,
    inPanelApplication.value
      ? panelApplicationPageFeature(display.pageContext.value?.label || pageAddress.value!, pageAddress.value!, true)
      : null,
  ),
}));


/** The platform column shares the selection with the mounted conversation and reads summaries from the directory. */
const nav = useAgentNav({
  client: () => client,
  chooseInitialAgent: (agents) => {
    const registered = props.defaultAgent;
    if (!registered) return null;
    const match = registered.kind === "id"
      ? agents.find((agent) => agent.id === registered.id)
      : agents.find((agent) => agent.kind === registered.agentKind);
    return match?.id ?? null;
  },
  agentId: () => agentId.value,
  setAgentId: (id) => (agentId.value = id),
  sessionId: () => conversationId.value,
  setSessionId: (id) => (conversationId.value = id),
  panelChoosesAgents: () => panelChoosesAgents.value,
  // Choosing a conversation closes the page open beside the one left, except the page a link is placing a message from:
  // that page is the message's, and drawing it again would only read it again.
  onLeaveConversation: () => {
    if (placingFrom === null || display.page.value?.address.split("?")[0] !== placingFrom) void display.close();
  },
});
function refreshSessionSummaries(ids: readonly string[]) {
  void nav.refreshSessionSummaries(ids).catch(error => ElMessage.error(error instanceof Error ? error.message : String(error)));
}
watch(display.objectRefresh, change => {
  const ids = change?.affected?.objects?.flatMap(object => object.objectType === AGENT_SESSION ? [object.primaryKey] : []);
  if (ids?.length) refreshSessionSummaries(ids);
}, { flush: "sync" });
watch(locale, () => {
  void nav.loadAgents().catch((error) => ElMessage.error(error instanceof Error ? error.message : String(error)));
});

/** The settings the account may open: the agents' settings, or model usage when that is all the account may open. */
const canOpen = usePageAccess();
const editsAgents = computed(() => canOpen(routes.agents.path));
const opensModels = computed(() => canOpen(routes.usage.path));

function openSettings() {
  if (!editsAgents.value) return void router.push(routes.usage.path);
  void router.push(routes.agents.path);
}

// Both sidebar views follow their runs through the same page-level stream.
const feed = useSessionRunFeed({
  port: client.sessionRuns,
  sessions: () => nav.sessions.value,
  presentation: true,
  onNotice(frame) {
    if (frame.type === "run_started" && (frame.sessionId === conversationId.value || nav.sessions.value.some(row => row.id === frame.sessionId))) {
      refreshSessionSummaries([frame.sessionId]);
    }
  },
  onError: (error) => ElMessage.error(error instanceof Error ? error.message : String(error)),
});

/** The column's own entry at the foot. */
const bottomEntry = computed<ShellBottomEntry | null>(() =>
  !props.showAgentSettings ? null
    : editsAgents.value
      ? { label: t("assistant.featureAgents"), icon: "agents", page: inAgentSettings.value ? PANEL_APPLICATION_PAGE_ID : undefined }
      : opensModels.value
        ? { label: t("assistant.featureAgents"), icon: "agents" }
        : null,
);

/** The link's own parameters, consumed once. */
let consumedLink: string | null = null;
let pendingLink: string | null = null;
let linkRequest = 0;
const unmounted = ref(false);
onBeforeUnmount(() => {
  unmounted.value = true;
});
/** The page a link's message comes from while the link chooses its conversation; that page stays open. */
let placingFrom: string | null = null;

/**
 * The unsent text of a spent link goes back into the draft the target conversation holds at that moment: a draft
 * the reader wrote meanwhile stays, and the text joins it instead of replacing it. Already mirrored text (the
 * composer's own copy of the same message) is not duplicated.
 */
function mergeUnsentIntoDraft(text: string) {
  const current = typeof conversationPanelState.value.draft === "string" ? conversationPanelState.value.draft : "";
  writeConversationDraft(mergeUnsentDraft(current, text));
}

function giveBack(prompt: string | null, skills?: readonly RuntimeSkillRef[]) {
  pendingLink = null;
  if (prompt) mergeUnsentIntoDraft(prompt);
  // The handed-over references come back with their text, unless the reader already holds chips of their own.
  if (skills?.length && !conversationReferencedSkills.value.length) {
    writeConversationReferencedSkills(displayRuntimeSkillRefs(skills, shellAvailableSkills.value), false);
  }
}
const knowsPage = () =>
  display.load.value.status !== "loading" && nav.agentsState.value === "ready"
  && (display.pageSkill.value === null || nav.pageAgents.value !== null);

async function pageKnown(): Promise<boolean> {
  const settled = () => unmounted.value || knowsPage() || nav.agentsState.value === "error";
  if (!settled()) {
    await new Promise<void>((resolve) => {
      const stop = watch(settled, (now) => {
        if (!now) return;
        stop();
        resolve();
      });
    });
  }
  return !unmounted.value && nav.agentsState.value !== "error";
}

async function agentsKnown(): Promise<boolean> {
  if (nav.agentsState.value === "error") {
    await nav.loadAgents().catch((error) => {
      if (!unmounted.value) ElMessage.error(error instanceof Error ? error.message : String(error));
    });
  }
  const settled = () => unmounted.value || nav.agentsState.value !== "loading";
  if (!settled()) {
    await new Promise<void>((resolve) => {
      const stop = watch(settled, (now) => {
        if (!now) return;
        stop();
        resolve();
      });
    });
  }
  return !unmounted.value && nav.agentsState.value === "ready";
}
const linkAddress = () =>
  JSON.stringify([
    requestedAgent(),
    requestedAgentKind(),
    queryText(route.query.sessionId),
    queryText(route.query.prompt),
    queryText(route.query.prefill),
    queryText(route.query.page),
    queryText(route.query.skills),
  ]);

function clearAgentLinkAddress() {
  const { agentId: _agent, agentKind: _kind, sessionId: _session, prompt: _prompt, prefill: _prefill, skills: _skills, ...query } = route.query;
  return router.replace({ query, hash: route.hash });
}

async function admitPanelAgent(id: string | null, kind: string | null, stale: () => boolean) {
  if (!await waitForConversationPanel() || stale() || !conversationPanelHost.value) return false;
  const host = conversationPanelHost.value;
  const requested = { requestedAgentId: id, requestedAgentKind: id ? null : kind };
  host.applyState(requested);
  await nextTick();
  const outcome = () => {
    if (stale() || !conversationPanelMounted.value) return false;
    const state = conversationPanelState.value;
    if (queryText(state.requestedAgentId) !== requested.requestedAgentId
      || queryText(state.requestedAgentKind) !== requested.requestedAgentKind) return null;
    if (state.status === "forbidden" || state.status === "error") return false;
    const target = state.agentTarget;
    const chosen = target && typeof target === "object" && "primaryKey" in target ? queryText(target.primaryKey) : null;
    return state.status === "ready" && chosen && (!id || chosen === id) ? chosen : null;
  };
  const accepted = outcome() ?? await new Promise<string | false>(resolve => {
    const stop = watch(outcome, result => {
      if (result !== null) { stop(); resolve(result); }
    });
  });
  if (stale()) return false;
  host.applyState({ requestedAgentId: null, requestedAgentKind: null });
  return accepted;
}

/**
 * Applies `?agentId=` or `?agentKind=` once the agents are known. A disabled or missing agent is reported and the page
 * keeps the agent its own rule chose. An enabled one is selected, and then the named conversation opens, or a new one
 * starts and, with `&prompt=`, sends it as its first message, or with `&prefill=`, fills the composer without sending.
 */
async function openRequestedAgent() {
  const id = requestedAgent();
  const kind = requestedAgentKind();
  if (!id && !kind) return;
  const address = linkAddress();
  if (pendingLink === address || consumedLink === address) {
    await clearAgentLinkAddress();
    return;
  }
  pendingLink = address;
  const request = ++linkRequest;
  const stale = () => unmounted.value || request !== linkRequest;
  const session = queryText(route.query.sessionId);
  const prompt = queryText(route.query.prompt);
  const prefill = queryText(route.query.prefill);
  const draft = prompt ?? prefill;
  const page = queryText(route.query.page);
  const promptSkills = prompt ? decodeHandoffSkills(queryText(route.query.skills)) : undefined;
  // The link's own parameters go before anything is awaited; the page it was written on stays, carried by the address.
  await clearAgentLinkAddress();
  if (stale()) return;
  const ready = page ? await pageKnown() : await agentsKnown();
  if (stale()) return;
  if (!ready) return giveBack(draft, promptSkills);
  const usePanelTarget = panelChoosesAgents.value && !display.pageSkill.value;
  const targetId = usePanelTarget
    ? await admitPanelAgent(id, kind, stale)
    : nav.agents.value.find(agent => agent.enabled && (id ? agent.id === id : agent.kind === kind))?.id;
  if (stale()) return;
  if (!targetId) {
    if (!usePanelTarget) ElMessage.error(t("assistant.agentUnavailable"));
    return giveBack(draft, promptSkills);
  }
  agentId.value = targetId;
  await nextTick();
  if (stale()) return;
  placingFrom = page?.split("?")[0] ?? null;
  if (session) {
    if (!await admitLinkedSession(session) || stale()) return giveBack(draft, promptSkills);
    nav.selectSession(session);
  } else if (prefill && !page) {
    nav.startNew();
  } else {
    const held = readRememberedSession(targetId);
    if (held && !nav.sessions.value.some((row) => row.id === held)) await nav.loadSessions();
    if (stale()) {
      placingFrom = null;
      return;
    }
    const continuing = held !== null && nav.sessions.value.some((row) => row.id === held);
    if (continuing) nav.selectSession(held);
    else nav.startNew();
  }
  placingFrom = null;
  if (page) {
    await display.navigate(page, { view: "side", history: "replace" });
    if (stale()) return;
    await nextTick();
    if (stale()) return;
    if (!(await pageKnown())) {
      if (stale()) return;
      return giveBack(draft, promptSkills);
    }
    if (stale()) return;
  }
  if (prompt) {
    if (linkAddress() === address) await clearAgentLinkAddress();
    await nextTick();
    const operationsReady = () => ["chat.createSession", "chat.send"]
      .every(id => conversationPanelHost.value?.operations?.some(operation => operation.id === id));
    if (usePanelTarget && await waitForConversationPanel()
        && (conversationPanelState.value.status == null || conversationPanelState.value.status === "loading" || !operationsReady())) {
      await new Promise<void>(resolve => {
        const stop = watch(() => [conversationPanelState.value, operationsReady(), unmounted.value] as const, ([state, ready, disposed]) => {
          if (disposed || stale() || ready && (state.status === "ready" || state.status === "forbidden" || state.status === "error")) {
            stop(); resolve();
          }
        });
      });
    }
    if (stale()) return;
    const existingDraft = typeof conversationPanelState.value.draft === "string" ? conversationPanelState.value.draft : "";
    const mirroredDraft = !existingDraft && !conversationReferencedSkills.value.length;
    if (mirroredDraft) writeConversationDraft(prompt);
    // The link's text is a programmatic send: whatever happens to the draft meanwhile, a failure merges it back
    // inside sendInConversation as long as the composer still shows the conversation it targeted.
    if (!await sendInConversation(prompt, false, undefined, true, promptSkills, mirroredDraft)) {
      pendingLink = null;
      return;
    }
  } else if (prefill) {
    await nextTick();
    if (stale()) return;
    writeConversationDraft(prefill);
  }
  if (stale()) return;
  if (linkAddress() === address) await clearAgentLinkAddress();
  if (stale()) return;
  // Placed: the address is spent, and the same one arriving again is the reader's next message.
  pendingLink = null;
  consumedLink = address;
}
watch(
  () => [route.query.agentId, route.query.agentKind] as const,
  ([id, kind]) => {
    if (!id && !kind) consumedLink = null;
    void openRequestedAgent();
  },
);

watch(
  () => queryText(route.query[BOARD_EDIT_QUERY]),
  (panelId) => {
    if (!panelId || (props.conversationPath && route.path !== props.conversationPath)) return;
    void beginBoardEdit(panelId, queryText(route.query[BOARD_EDIT_PREFILL_QUERY]));
  },
  { immediate: true },
);

/** Opens the personal board a pin landed on or a reviewed candidate was saved to. */
function openBoardPage(panelId: string) {
  void router.push(personalBoardPath(panelId));
}

function reportPanelContext(context: PageContext) {
  display.context(context);
}

function reportPanelAddress(input: DisplayPageAddressInput) {
  display.address(input);
}

onMounted(async () => {
  if (props.usePlatformAppearance) {
    try {
      appearance.value = await getWorkbenchAppearance();
    } catch {
      ElMessage.error(t("appearance.loadFailed"));
    }
  }
  // The column shows the list, so the agent platform loads it; the conversation only reads the state.
  const initialAgent = agentId.value;
  await nav.loadAgents().then(openRequestedAgent, (error) => ElMessage.error(error instanceof Error ? error.message : String(error)));
  const linkedSession = queryText(route.query.sessionId);
  if (!requestedAgent() && !requestedAgentKind() && linkedSession && linkedSession !== conversationId.value) openLinkedSession(linkedSession);
  if (agentId.value === initialAgent) await nav.loadSessions();
});

function appearanceSaved(value: WorkbenchAppearance) {
  appearance.value = value;
  editingBrand.value = false;
}
</script>

<template>
  <AgentShell
    ref="shell"
    v-bind="$attrs"
    v-model:agent-id="agentId"
    v-model:session-id="conversationId"
    v-model:draft="conversationDraft"
    v-model:referenced-skills="conversationReferencedSkills"
    class="business-conversation-shell"
    :display="display"
    :page-links="pageLinks"
    :workbench="workbench"
    :title="workbench.label"
    :agent-picker="props.agentPicker ?? (!panelChoosesAgents || display.pageSkill.value !== null)"
    :current-agent-display="panelChoosesAgents ? selectedPageAgent : undefined"
    :bottom="bottomEntry"
    :client="client"
    :conversation-ready="conversationReady"
    :conversation-sending="sendingFromPane"
    :page-send-error="pageSendError"
    :conversation-busy="cancelRunId !== null"
    :continue-conversation="continueInConversation"
    :labels="shellLabels"
    :available-skills="shellAvailableSkills"
    :nav="nav"
    :panel-operations="panelOperations"
    :artifact-renderers="artifactRenderers"
    @error="ElMessage.error($event)"
    @send="handleShellSend"
    @preview-send-error="handlePreviewSendError"
    @new-conversation="resetPaneSubmission"
    @stop="cancelInConversation"
    @feature-action="emit('featureAction', $event)"
    @open-bottom="openSettings"
  >
    <template v-if="conversationAgentPickerShown" #agent-picker>
      <div v-show="!display.pageSkill.value" data-agent-picker-placement><ConversationAgentPicker /></div>
    </template>
    <template v-if="conversationPanel" #conversation>
      <div class="conversation-host">
        <component
          :is="conversationPanel"
          ref="conversationPanelHost"
          :display="display"
          :feed="feed"
          :chat="conversationServices"
          v-bind="props.conversationPanelProps"
          @ready="conversationPanelMounted = $event"
          @state="reportConversationState"
        />
        <div
          v-if="pendingBoardEdit && !pageFull"
          class="pending-board-edit"
          role="status"
          data-testid="pending-board-edit"
        >
          <LayoutTemplate :size="14" class="pending-board-edit-icon" aria-hidden="true" />
          <span class="pending-board-edit-label">
            {{ t("personalBoard.edit.pendingBanner", { name: pendingBoardEdit.name }) }}
          </span>
          <button
            type="button"
            class="pending-board-edit-cancel"
            :disabled="sendingFromPane"
            :aria-label="t('personalBoard.edit.cancelPending')"
            data-testid="cancel-pending-board-edit"
            @click="clearPendingBoardEdit"
          >
            <X :size="14" aria-hidden="true" />
            <span>{{ t("personalBoard.edit.cancelPending") }}</span>
          </button>
        </div>
      </div>
    </template>
    <template v-if="pendingBoardEdit && pageFull" #composer-context>
      <div
        class="pending-board-edit inline"
        role="status"
        data-testid="pending-board-edit"
      >
        <LayoutTemplate :size="14" class="pending-board-edit-icon" aria-hidden="true" />
        <span class="pending-board-edit-label">
          {{ t("personalBoard.edit.pendingBanner", { name: pendingBoardEdit.name }) }}
        </span>
        <button
          type="button"
          class="pending-board-edit-cancel"
          :disabled="sendingFromPane"
          :aria-label="t('personalBoard.edit.cancelPending')"
          data-testid="cancel-pending-board-edit"
          @click="clearPendingBoardEdit"
        >
          <X :size="14" aria-hidden="true" />
          <span>{{ t("personalBoard.edit.cancelPending") }}</span>
        </button>
      </div>
    </template>
    <template #feature="{ featureId: page }">
      <component
        :is="pilotPage.component"
        v-if="pilotPage"
        :key="display.page.value!.instance"
        v-bind="pilotPage.props"
        :take-opened-entry="display.page.value?.takeOpenedEntry"
        :object-refresh="display.objectRefresh.value"
        :live-state="display.liveState.value"
        :register-page-controller="(controller: DisplayPageController) => registerActivePageController(display.page.value!.instance, controller)"
        @context="reportPanelContext"
        @display-address="reportPanelAddress"
        @display-loaded="display.loaded"
        @display-dirty="display.dirty"
        @display-skill="display.skill"
        @objects-changed="inAgentSettings ? nav.loadAgents() : undefined"
      />
      <slot v-else name="feature" :feature-id="page" />
    </template>
    <template #artifact-actions="scope">
      <WorkbenchArtifactActions v-bind="scope" />
    </template>
  </AgentShell>
  <WorkbenchAppearanceDialog
    v-if="editingBrand"
    :default-logo="defaultLogo"
    :default-brand-name="defaultBrandName"
    @close="editingBrand = false"
    @saved="appearanceSaved"
  />
</template>

<style scoped>
.conversation-host {
  display: flex;
  flex: 1;
  flex-direction: column;
  min-width: 0;
  min-height: 0;
}
.pending-board-edit {
  display: flex;
  align-items: center;
  gap: var(--spacing-sm, 8px);
  width: min(100% - 48px, var(--shell-content-max, 760px));
  margin: 0 auto var(--spacing-sm, 8px);
  padding: 6px 10px;
  box-sizing: border-box;
  border: 1px solid var(--el-color-primary-light-7, var(--el-border-color));
  border-radius: var(--radius-md, 8px);
  background: var(--el-color-primary-light-9, var(--el-fill-color-lighter));
  color: var(--el-text-color-primary);
  font-size: var(--text-xs, 12px);
  line-height: 1.4;
}
.pending-board-edit.inline {
  display: inline-flex;
  width: auto;
  max-width: 100%;
  margin: 0;
  padding: 2px 8px;
}
.pending-board-edit-icon {
  flex: none;
  color: var(--el-color-primary);
}
.pending-board-edit-label {
  min-width: 0;
  flex: 1 1 auto;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.pending-board-edit-cancel {
  display: inline-flex;
  align-items: center;
  gap: 3px;
  flex: none;
  padding: 2px 6px;
  border: 0;
  border-radius: var(--radius-sm, 4px);
  background: transparent;
  color: var(--el-text-color-secondary);
  font: inherit;
  cursor: pointer;
}
.pending-board-edit-cancel:hover:not(:disabled) {
  background: var(--el-fill-color);
  color: var(--el-text-color-primary);
}
.pending-board-edit-cancel:focus-visible {
  outline: 2px solid var(--el-color-primary);
  outline-offset: 1px;
}
.pending-board-edit-cancel:disabled {
  opacity: 0.5;
  cursor: not-allowed;
}
.brand {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
  border-radius: var(--radius-sm);
}
</style>
