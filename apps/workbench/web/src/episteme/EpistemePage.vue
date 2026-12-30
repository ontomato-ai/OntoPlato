<script setup lang="ts">
import { KnowledgeEmptyState } from "./knowledge";
import { PagePane } from "@ontomato/agent-shell-ui";
import { computed, nextTick, onBeforeUnmount, onMounted, ref, shallowRef, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import { useI18n } from "vue-i18n";
import { getToken, getApiKey, getUserInfo } from "@ontomato/platform-auth";
import { PlatformPageHeader, PlatformTabs, confirmDanger, useUnsavedChanges, type PlatformPageAction } from "@ontomato/platform-shell";
import { randomId } from "@ontomato/contracts/random-id";
import { readRuntimeConfig } from "@ontomato/platform-web";
import { ElMessage, ElMessageBox } from "element-plus";
import { Search, Upload, RefreshCw, Download, Pencil, FilePenLine, Plus, X, FileText, ArrowUpRight, ChevronRight, PanelLeft, ListChecks, Trash2, RotateCcw, Database, Network, FolderInput, Scissors, Sparkles, FilePlus2, CircleMinus } from "lucide-vue-next";
import { ObjectKnowledge, ObjectBacklinks, KnowledgeEvidence } from "./knowledge";
import type { BusinessDefinition } from "@ontomato/contracts/business-definitions";
import { KNOWLEDGE_FILE_ACCEPT, KNOWLEDGE_FILE_MAX_BYTES, KNOWLEDGE_UPLOAD_MAX_BYTES, isKnowledgeFile, knowledgeAnswerSchema, knowledgeChunkingSchema, knowledgeMediaFormat, knowledgeMediaLocationSchema, knowledgeRetrievalSchema, type KnowledgeCitation, type KnowledgeBacklink } from "@ontomato/contracts/episteme";
import KnowledgeSpaceFields, { type KnowledgeSpaceDraft } from "./KnowledgeSpaceFields.vue";
import DocumentLinks from "./DocumentLinks.vue";
import DocumentReviewList from "./DocumentReviewList.vue";
import { sourcePassages } from "./source-passages";
import { passageDisplayText } from "./passage-display-text";
import DocumentGraph from "./DocumentGraph.vue";
import KnowledgeConversation, { type InquiryTurn } from "./KnowledgeConversation.vue";
import KnowledgeFeedbackActions from "./KnowledgeFeedbackActions.vue";
import KnowledgeWorkspaceNav from "./KnowledgeWorkspaceNav.vue";
import { useKnowledgeLabels } from "./knowledge-links";
import GovernancePanel from "./GovernancePanel.vue";
import StructuredTable from "./StructuredTable.vue";
import SpreadsheetSource from "./SpreadsheetSource.vue";
import CitationExcerpt from "./CitationExcerpt.vue";
import { videoCitationFrame } from "./video-citation-frame";
import { MarkdownView } from "@ontomato/foundation-ui/markdown";
import "./surface.css";
import ObjectPicker from "./ObjectPicker.vue";
import RetrievalSettings from "./RetrievalSettings.vue";
import ChunkSettings from "./ChunkSettings.vue";
import KnowledgeDisclosure from "./KnowledgeDisclosure.vue";
import ImportQualityPanel from "./ImportQualityPanel.vue";
import DocumentFields, { type DocumentFieldsValue } from "./DocumentFields.vue";
import KnowledgeDocumentEditor from "./KnowledgeDocumentEditor.vue";
import { knowledgeEditorFileLimit } from "@ontomato/contracts/episteme-document-editor";
import DocumentDeadlineStatus from "./DocumentDeadlineStatus.vue";
import { documentDeadlines } from "./document-deadlines";
import { knowledgeMembers } from "./knowledge-members";
import { useEpistemeText, type EpistemeTextKey } from "./text";

type Row = Record<string, any>;
type View = "assistant" | "documents" | "graph" | "search" | "terms" | "objects" | "governance";
const t = useEpistemeText(), { locale } = useI18n();
const { text } = useKnowledgeLabels();
const props = defineProps<{ address?: string; embedded?: boolean }>();
const emit = defineEmits<{ context: [context: import("@ontomato/contracts/page-context").PageContext] }>();
const api = readRuntimeConfig().apiBase, currentRoute = useRoute(), router = useRouter();
const route = computed(() => props.address ? router.resolve(props.address) : currentRoute);
const citationTab = ref("passages");
const user = getUserInfo();
const ownerNames = ref(new Map<string, string>()), ownersLoading = ref(false);
const spaces = ref<(Row & { id: string; title: string })[]>([]), space = ref(typeof route.value.query.spaceId === "string" ? route.value.query.spaceId : ""), documents = ref<Row[]>([]), terms = ref<Row[]>([]);
const recycleOpen = ref(false), recycleRows = ref<Row[]>([]), recycleError = ref(""), recycleLoading = ref(false);
let deletionRequest = 0;
const deletionTarget = ref<Row>(), deletionPreview = ref<Row>(), deletionLoading = ref(false), deletionError = ref("");
async function loadRecycleBin() {
  recycleLoading.value = true; recycleError.value = "";
  const requestedSpace = space.value;
  try { const rows = await request(`/recycle-bin?space_id=${encodeURIComponent(requestedSpace)}`); if (space.value === requestedSpace) recycleRows.value = rows; }
  catch (reason) { recycleError.value = reason instanceof Error ? reason.message : String(reason); }
  finally { recycleLoading.value = false; }
}
async function openRecycleBin() { recycleOpen.value = true; await loadRecycleBin(); }
async function restoreDocument(row: Row) {
  await run(async () => {
    try {
      await request("/actions/restore-document", { document_id: row.id, revision: row.revision });
      await loadRecycleBin(); await refresh();
      ElMessage.success(text("文档已恢复，请检查后重新发布。", "Document restored. Review it before publishing again."));
    } catch (reason) { recycleError.value = reason instanceof Error ? reason.message : String(reason); }
  });
}
async function openDocumentDeletion(row: Row) {
  const requestId = ++deletionRequest;
  deletionTarget.value = row; deletionPreview.value = undefined; deletionError.value = ""; deletionLoading.value = true;
  try {
    const preview = await request(`/documents/${encodeURIComponent(row.id)}/deletion-preview`);
    if (requestId === deletionRequest && deletionTarget.value?.id === row.id) deletionPreview.value = preview;
  } catch (reason) {
    if (requestId === deletionRequest) deletionError.value = reason instanceof Error ? reason.message : String(reason);
  } finally { if (requestId === deletionRequest) deletionLoading.value = false; }
}
async function deleteDocument() {
  const target = deletionTarget.value, preview = deletionPreview.value;
  if (!target || !preview || deletionLoading.value || preview.pending_tasks) return;
  await run(async () => {
    try {
      await request("/actions/delete-document", { document_id: target.id, revision: preview.revision });
      deletionTarget.value = undefined; selected.value = null;
      await navigate("documents"); await refresh(); await loadInquiryHistory(); conversation.value?.reset();
      ElMessage.success(text("文档已移入回收站", "Document moved to the recycle bin"));
    } catch (reason) { deletionError.value = reason instanceof Error ? reason.message : String(reason); }
  });
}
const selected = ref<Row | null>(null), version = ref(""), selectedPassage = ref("");
const dialogError = ref("");
const busy = ref(false), error = ref(""), ready = ref(false);
const view = computed<View>(() => ["documents", "graph", "search", "terms", "objects", "governance"].includes(String(route.value.query.view)) ? route.value.query.view as View : "assistant");
const graphRevision = ref(0);
const isReader = computed(() => !!route.value.query.documentId && !!selected.value);
const navOpen = ref(false), inlineCitation = ref(false);
const citationView = ref<"side" | "full">("side");
const conversation = ref<InstanceType<typeof KnowledgeConversation>>();
const inquiryHistory = ref<(Row & { id: string; question: string })[]>([]), historyError = ref(""), selectedInquiry = ref("");
const currentSpace = computed(() => spaces.value.find(item => item.id === space.value));
const spaceTitle = computed(() => spaces.value.find(item => item.id === space.value)?.title ?? t("space"));
const panelVisible = computed(() => !inlineCitation.value && (isReader.value || view.value !== "assistant"));
const activeDocumentCount = computed(() => documents.value.filter(item => item.state === "active").length);
watch([space, documents], async (_, __, onCleanup) => {
  const controller = new AbortController(); onCleanup(() => controller.abort());
  ownerNames.value = new Map();
  const ids = [...new Set(documents.value.map(row => String(row.owner_id || "")).filter(Boolean))];
  ownersLoading.value = ids.length > 0;
  try {
    for (let start = 0; start < ids.length; start += 100) {
      const members = await knowledgeMembers({ kind: "member", ids: ids.slice(start, start + 100) }, controller.signal);
      if (controller.signal.aborted) return;
      ownerNames.value = new Map([...ownerNames.value, ...members.map(item => [item.id, item.name] as const)]);
    }
  } catch { /* Keep document actions available when the member directory is unavailable. */ }
  finally { if (!controller.signal.aborted) ownersLoading.value = false; }
});
let historyController: AbortController | undefined;
async function loadInquiryHistory() {
  historyController?.abort();
  const controller = new AbortController(); historyController = controller;
  if (!space.value) { inquiryHistory.value = []; return; }
  historyError.value = "";
  try {
    const rows = await request(`/records/qa?space_id=${encodeURIComponent(space.value)}`, undefined, controller.signal);
    if (!controller.signal.aborted) inquiryHistory.value = rows;
  } catch { if (!controller.signal.aborted) historyError.value = text("问答记录暂时无法加载", "Question history could not be loaded"); }
}
function inquiryCompleted(turn: InquiryTurn) {
  if (turn.answer?.recordId) inquiryHistory.value = [{ id: turn.id, question: turn.question, route: turn.answer.route, context_json: JSON.stringify(turn.answer) }, ...inquiryHistory.value.filter(row => row.id !== turn.id)];
}
async function selectInquiry(id: string) {
  const row = inquiryHistory.value.find(item => item.id === id);
  if (!row) return;
  let context: Row = {};
  try { context = typeof row.context_json === "string" ? JSON.parse(row.context_json) : row.context_json ?? {}; } catch { /* Older records may not have structured evidence. */ }
  const deletedSources = new Set<string>(row.deleted_source_ids ?? []);
  const sentences = context.sentences?.map((sentence: Row) => ({ ...sentence, citations: sentence.citations.map((citation: KnowledgeCitation) =>
    deletedSources.has(citation.documentId ?? "") ? { ...citation, availability: "deleted" } : citation) }));
  const result = knowledgeAnswerSchema.safeParse({ status: context.status, sentences, route: row.route, recordId: row.id });
  if (!await navigate("assistant")) return;
  selectedInquiry.value = id;
  conversation.value?.showRecord({ id, question: row.question, ...(result.success ? { answer: result.data } : { error: text("此历史记录缺少完整的来源信息，请重新提问获取当前依据。", "This record has no complete source context. Ask again for current evidence.") }) });
}
async function newInquiry() { if (!await navigate("assistant")) return; selectedInquiry.value = ""; conversation.value?.reset(); }
async function openConversationCitation(source: KnowledgeCitation) { if (source.availability === "deleted") { ElMessage.info(text("来源文档已删除，可在回收站恢复后查看。", "The source document was deleted. Restore it from the recycle bin to view it.")); return; } inlineCitation.value = true; citationView.value = "side"; await showAnswerCitation(source); }
async function closeWorkspace() { if (await navigate("assistant")) { await nextTick(); conversation.value?.focus(); } }
const pageTitle = computed(() => isReader.value ? selected.value!.document.title : view.value === "assistant" ? t("answerMode") : t(view.value));
const pageDescription = computed(() => isReader.value ? `${typeLabel(selected.value!.document.document_type)} · ${stateLabel(selected.value!.document.state)}` : t(({ assistant: "answerEmpty", documents: "description", graph: "graphDescription", search: "searchDescription", terms: "termsDescription", objects: "objectsDescription", governance: "governanceDescription" } as const)[view.value]));
const currentVersion = computed(() => selected.value?.versions.find((row: Row) => row.id === version.value));
const versions = computed<Row[]>(() => [...(selected.value?.versions ?? [])].sort((a, b) => b.version_no - a.version_no));
const visiblePassages = computed<(Row & { id: string; text: string })[]>(() => (selected.value?.passages ?? []).filter((row: Row) => row.version_id === version.value && row.parse_revision === currentVersion.value?.parse_revision).sort((a: Row, b: Row) => a.ordinal - b.ordinal));
const isSpreadsheetSource = computed(() => /\.xlsx?$/i.test(currentVersion.value?.filename ?? ""));
const mediaSource = computed(() => knowledgeMediaFormat(currentVersion.value?.filename ?? ""));
const originalPassages = computed(() => sourcePassages(visiblePassages.value.filter(row => row.kind !== "parent")));
const activePassage = computed(() => visiblePassages.value.find(row => row.id === selectedPassage.value));
const citationFrame = computed(() => videoCitationFrame(activePassage.value, visiblePassages.value));
const citationFrameLocation = computed(() => {
  if (mediaSource.value?.kind !== "video" || !citationFrame.value) return "";
  const position = knowledgeMediaLocationSchema.safeParse(sourceLocation(citationFrame.value.location));
  return position.success && position.data.track === "video" ? locationLabel(position.data) : "";
});
const passageImage = ref("");
watch(() => citationFrame.value?.image_ref ? citationFrame.value.id : "", async (id, _, onCleanup) => {
  passageImage.value = "";
  if (!id) return;
  const controller = new AbortController();
  let url = "";
  onCleanup(() => { controller.abort(); if (url) URL.revokeObjectURL(url); });
  try {
    const response = await fetch(`${api}/episteme/images/${encodeURIComponent(id)}`, { headers: headers(), signal: controller.signal });
    if (!response.ok) return;
    const image = await response.blob();
    if (!controller.signal.aborted) passageImage.value = url = URL.createObjectURL(image);
  } catch { /* The source view remains available when the standalone image cannot load. */ }
});
const libraryLink = computed(() => router.resolve({ path: "/episteme", query: {
  documentId: selected.value?.document.id, versionId: version.value, ...(selectedPassage.value ? { passageId: selectedPassage.value } : {}),
} }).href);
const pending = ref<Row[]>([]);
const governancePanel = ref<{ refresh: () => Promise<void>; beforeLeave: () => Promise<boolean> } | null>(null);
const visibleReview = computed(() => {
  const passageIds = new Set(visiblePassages.value.map(row => row.id));
  return pending.value.filter(row => passageIds.has(row.passage_id) || ["needs_recheck", "evidence_lost", "conflict"].includes(row.state));
});
const readerTab = ref("passages"), diffFrom = ref(""), differences = ref<Row[]>([]), compared = ref(false);
const documentQuery = ref(""), documentState = ref(""), documentType = ref(""), onlyReview = ref(false), page = ref(1);
const dueReviews = computed(() => documents.value.filter(row => row.review_assigned_to_me));
const visibleDocuments = computed(() => documents.value.filter(row => (!documentQuery.value || row.title.toLocaleLowerCase().includes(documentQuery.value.toLocaleLowerCase())) && (!documentState.value || row.state === documentState.value) && (!documentType.value || row.document_type === documentType.value) && (!onlyReview.value || row.review_due)));
const documentTypes = computed(() => [...new Set<string>(documents.value.map(row => row.document_type).filter(Boolean))].sort());
const pagedDocuments = computed(() => visibleDocuments.value.slice((page.value - 1) * 20, page.value * 20));
watch([documentQuery, documentState, documentType, onlyReview, space], () => { page.value = 1; });
const termQuery = ref("");
const visibleTerms = computed(() => terms.value.filter(row => `${row.text} ${row.target_class} ${row.target_id}`.toLocaleLowerCase().includes(termQuery.value.toLocaleLowerCase())));
const reviewedAnswers = ref<Row[]>([]);
const query = ref(""), results = ref<Row[]>([]), searched = ref(false), advanced = ref(false);
let searchGeneration = 0;
let searchController: AbortController | undefined;
function resetSearch() { searchGeneration++; searchController?.abort(); results.value = []; reviewedAnswers.value = []; searched.value = false; }
const answerCitation = shallowRef<KnowledgeCitation>(), citationOpen = ref(false), factLoading = ref(false), factError = ref("");
const factData = ref<{ columns: { key: string; label?: string }[]; rows: Row[] }>();
function showPassageCitation(documentId: string, passageId: string, title?: string, versionId?: string) {
  void showAnswerCitation({
    kind: "passage", id: passageId, title: title || t("sourceDocument"), documentId, versionId,
    href: "#/episteme?" + new URLSearchParams({ documentId, passageId }),
  });
}
async function showAnswerCitation(source: KnowledgeCitation) {
  if (source.kind === "passage" && source.documentId) {
    source = { ...source, href: "/episteme?" + new URLSearchParams({ documentId: source.documentId, passageId: source.id, ...(source.versionId ? { versionId: source.versionId } : {}) }) };
  }
  answerCitation.value = source;
  factData.value = undefined;
  factError.value = "";
  factLoading.value = false;
  citationOpen.value = true;
  if (source.kind !== "fact") return;
  factLoading.value = true;
  try {
    const params = new URLSearchParams(source.href.split("?")[1]);
    const data = await request(`/facts/${encodeURIComponent(params.get("retrievalId") ?? "")}/${encodeURIComponent(source.id)}`);
    if (answerCitation.value === source) factData.value = data;
  } catch (reason) {
    if (answerCitation.value === source) factError.value = reason instanceof Error ? reason.message : String(reason);
  } finally {
    if (answerCitation.value === source) factLoading.value = false;
  }
}
const searchVersionScope = ref("current"), searchNeighborhood = ref(false);
const searchState = ref("active"), searchObjectId = ref(""), searchType = ref(""), definition = ref("");
const searchPredicate = ref("");
const searchDocumentType = ref(""), searchFrom = ref(""), searchTo = ref("");
type DefinitionOption = Pick<BusinessDefinition, "id" | "name" | "objectType" | "parameters">;
type SearchObjectType = { name: string; predicates?: { name: string; label?: string }[] };
const definitionOptions = ref<DefinitionOption[]>([]), definitionsLoading = ref(false), definitionError = ref("");
const searchObjectTypes = ref<SearchObjectType[]>([]);
const searchPredicates = computed(() => searchObjectTypes.value.find(item => item.name === searchType.value)?.predicates ?? []);
const definitionParameters = ref<Record<string, string | number | boolean | null | undefined>>({});
const availableDefinitions = computed(() => definitionOptions.value.filter(item => !searchType.value || item.objectType === searchType.value));
const selectedDefinition = computed(() => definitionOptions.value.find(item => item.id === definition.value));
const validDefinitionParameters = computed(() => selectedDefinition.value?.parameters.every(item => definitionParameters.value[item.name] !== undefined) ?? true);
watch([advanced, view, space], async ([open, current, selectedSpace], _, onCleanup) => {
  if (props.embedded || !open || current !== "search" || !selectedSpace) return;
  let active = true;
  onCleanup(() => { active = false; definitionsLoading.value = false; });
  definitionsLoading.value = true;
  definitionError.value = "";
  try {
    const [options, objectTypes] = await Promise.all([request("/definition-options"), request("/object-types")]);
    if (active) {
      definitionOptions.value = options;
      searchObjectTypes.value = objectTypes;
      if (!definitionOptions.value.some(item => item.id === definition.value)) definition.value = "";
    }
  } catch (reason) {
    if (active) definitionError.value = reason instanceof Error ? reason.message : t("requestFailed");
  } finally {
    if (active) definitionsLoading.value = false;
  }
});
watch(searchType, type => {
  if (type && selectedDefinition.value && selectedDefinition.value.objectType !== type) definition.value = "";
  if (!searchPredicates.value.some(item => item.name === searchPredicate.value)) searchPredicate.value = "";
});
watch(selectedDefinition, item => {
  definitionParameters.value = Object.fromEntries((item?.parameters ?? []).map(parameter => [parameter.name, parameter.defaultValue]));
});

const ingestionTasks = ref<Row[]>([]), taskPanelOpen = ref(false), taskError = ref("");
const knownTaskStates = new Map<string, string>();
let taskTimer: ReturnType<typeof setTimeout> | undefined;
let stopped = false;
async function pollTasks(initial = false) {
  if (stopped || !space.value) return;
  const requestedSpace = space.value;
  try {
    const rows: Row[] = await request(`/ingestions?space_id=${encodeURIComponent(requestedSpace)}`);
    if (stopped || requestedSpace !== space.value) return;
    taskError.value = "";
    let changed = false;
    for (const row of rows) {
      const previous = knownTaskStates.get(row.id);
      const signature = `${row.state}:${row.completedSteps ?? 0}`;
      if (!initial && previous && previous !== signature
        && (["completed", "failed", "cancelled"].includes(row.state) || Number(row.completedSteps) >= 3)) {
        changed = true;
      }
      knownTaskStates.set(row.id, signature);
    }
    ingestionTasks.value = rows;
    if (changed) {
      await refresh();
      if (isReader.value && selected.value) {
        await loadDocument(selected.value.document.id, undefined, version.value);
      }
    }
  } catch { if (requestedSpace === space.value) taskError.value = t("processingLoadFailed"); }
  if (!stopped && requestedSpace === space.value) taskTimer = setTimeout(() => void pollTasks(), 3000);
}
function taskStage(task: Row) { return task.state === "cancelled" ? t("processingCancelled") : task.state === "completed" ? t("processingDone") : task.state === "failed" ? t("processingFailed") : task.state === "pending" ? t("processingPending") : t(({ s1: "parseStage", s2: "indexStage", s3: "publishStage", s4: "extractStage" } as const)[task.stage as "s1"] ?? "processing"); }
const processingStages = ["parseStage", "indexStage", "publishStage", "extractStage"] as const;
function taskProgress(task: Row) {
  const total = Number(task.totalSteps) || 4;
  const completed = Math.max(0, Math.min(total, Number(task.completedSteps) || 0));
  return { total, completed, percentage: Math.round(completed / total * 100) };
}
function taskStepState(task: Row, index: number) {
  if (task.state === "completed" || index < taskProgress(task).completed) return "done";
  if (task.stage === `s${index + 1}`) return ["failed", "cancelled"].includes(task.state) ? "failed" : "current";
  return "pending";
}
const activeTaskCount = computed(() => ingestionTasks.value.filter(task => !["completed", "failed", "cancelled"].includes(task.state)).length);
const latestDocumentTasks = computed(() => {
  const tasks = new Map<string, Row>();
  for (const task of ingestionTasks.value) if (!tasks.has(task.documentId)) tasks.set(task.documentId, task);
  return tasks;
});
const failedTaskCount = computed(() => [...latestDocumentTasks.value.values()].filter(task => task.state === "failed").length);
const processingSummary = computed(() => [
  activeTaskCount.value ? `${t("processing")} ${activeTaskCount.value}` : "",
  failedTaskCount.value ? `${t("processingFailed")} ${failedTaskCount.value}` : "",
].filter(Boolean).join(" · ") || t("processingProgress"));
function documentTask(id: string) { return latestDocumentTasks.value.get(id); }
function openTaskPanel() { taskPanelOpen.value = true; }
watch(space, () => {
  recycleOpen.value = false; deletionTarget.value = undefined; recycleRows.value = [];
  if (props.embedded) return;
  ingestionTasks.value = []; knownTaskStates.clear(); taskError.value = "";
  if (taskTimer) clearTimeout(taskTimer);
  if (ready.value) void pollTasks(true);
});
const objectClass = ref(""), objectId = ref(""), objectTarget = ref<{ className: string; objectId: string } | null>(null);
const selectedObject = computed(() => {
  const className = objectClass.value?.trim();
  const object = objectId.value?.trim();
  return className && object ? { className, objectId: object } : null;
});
watch([objectClass, objectId], () => { objectTarget.value = null; }, { flush: "sync" });
const dialog = ref<"upload" | "metadata" | "term" | "space" | null>(null), baseline = ref("");
const files = ref<File[]>([]), uploadTarget = ref(""), activate = ref(true), dragging = ref(false);
const mediaSupport = ref<{ audio: boolean; video: boolean } | null>(null);
const mediaSupportFailed = ref(false);
const uploadAccept = computed(() => KNOWLEDGE_FILE_ACCEPT.split(",").filter(extension => {
  const media = knowledgeMediaFormat(extension);
  return !media || mediaSupport.value?.[media.kind];
}).join(","));
const uploadFormats = computed(() => [
  t("formats"),
  ...(mediaSupport.value?.audio ? [t("audioFormats")] : []),
  ...(mediaSupport.value?.video ? [t("videoFormats")] : []),
].join(" · "));
const emptyMetadata = (): DocumentFieldsValue => ({ title: "", document_type: "manual", owner_id: "", labels: [], effective_from: "", effective_to: "", review_at: "" });
const metadata = ref(emptyMetadata());
const metadataDocument = shallowRef<Row>();
const spaceName = ref("");
const editingSpace = ref<Row>();
const spaceDraft = ref<KnowledgeSpaceDraft>({ title: "", scope_type: "personal", organization_id: "", include_descendants: false, access_json: [], document_ids: [] });
const moveOpen = ref(false), moveTarget = ref("");
const agentScopeOpen = ref(false), agentScopeId = ref(""), agentScopeIds = ref<string[]>([]);
const agentOptions = ref<{ id: string; name: string; spaceIds: string[] }[]>([]);
function selectAgentScope(id: string) {
  agentScopeIds.value = [...(agentOptions.value.find(agent => agent.id === id)?.spaceIds ?? [])];
}
async function openAgentScope() {
  await run(async () => {
    agentOptions.value = await request("/agent-options");
    const assigned = agentOptions.value.filter(agent => agent.spaceIds.includes(space.value));
    const selectedId = agentOptions.value.some(agent => agent.id === agentScopeId.value) ? agentScopeId.value
      : assigned.length === 1 ? assigned[0].id : agentOptions.value.length === 1 ? agentOptions.value[0].id : "";
    agentScopeId.value = selectedId;
    if (selectedId) selectAgentScope(selectedId);
    else agentScopeIds.value = space.value ? [space.value] : [];
    agentScopeOpen.value = true;
  });
}
async function saveAgentScope() {
  await run(async () => {
    await request("/agent-scope", { id: agentScopeId.value, spaceIds: agentScopeIds.value });
    agentScopeOpen.value = false; ElMessage.success(t("saved"));
  });
}

const writableSpaces = computed(() => spaces.value.filter(item => item.scope_type !== "scenario" && item.access_role !== "reader"));
const access = ref<{ installed: boolean; canManage: boolean; actions: Record<string, string> }>();
const canUpload = computed(() => !!currentSpace.value && currentSpace.value.scope_type !== "scenario" && currentSpace.value.access_role !== "reader");
const canWrite = (operation: string) => canUpload.value && !!access.value?.actions[operation];
const canMove = computed(() => canWrite("move-document") && !!selected.value?.document.can_delete);
async function moveSelectedDocument() {
  if (!selected.value || !moveTarget.value) return;
  await run(async () => {
    await request("/actions/move-document", { document_id: selected.value!.document.id, revision: selected.value!.document.revision, space_id: moveTarget.value });
    moveOpen.value = false;
    space.value = moveTarget.value;
    await loadDocument(selected.value!.document.id);
    await refresh();
    ElMessage.success(t("saved"));
  });
}
const retrieval = ref(knowledgeRetrievalSchema.parse({}));
const chunking = ref(knowledgeChunkingSchema.parse({}));
const preview = ref<Row[]>([]), previewError = ref(""), previewLoading = ref(false), previewFile = ref(0);
const reprocessVersion = ref("");
const chunkPreset = ref("");
const indexOpen = ref(false), indexStatus = ref<Row>(), indexBusy = ref(false), indexError = ref("");
const uploadQuality = computed(() => preview.value[previewFile.value]);
const storedQuality = computed(() => {
  try { return JSON.parse(currentVersion.value?.quality_json ?? "null"); } catch { return null; }
});
const previewInputs = computed(() => JSON.stringify([files.value.map(file => [file.name, file.size, file.lastModified]),
  chunking.value.maxLength, chunking.value.overlap, chunking.value.strategy, chunking.value.cleanWhitespace, chunking.value.removeRepeatedHeaders]));
watch(previewInputs, () => { preview.value = []; previewFile.value = 0; chunking.value.corrections = []; });
async function loadIndexStatus(rebuild = false) {
  if (indexBusy.value) return;
  const space_id = space.value;
  indexBusy.value = true; indexError.value = "";
  try {
    if (rebuild) await request("/index/rebuild", { space_id });
    indexStatus.value = await request("/index/status", { space_id });
  } catch (reason) { indexError.value = reason instanceof Error ? reason.message : String(reason); }
  finally { indexBusy.value = false; }
}
function showIndexStatus() {
  indexStatus.value = undefined; indexOpen.value = true;
  void loadIndexStatus();
}
function uploadForm() {
  const form = new FormData();
  files.value.forEach(file => form.append("files", file));
  const data = metadata.value;
  form.append("metadata", JSON.stringify({
    space_id: space.value, title: data.title.trim() || files.value[0]?.name, document_type: data.document_type.trim(),
    labels: data.labels, activate: activate.value, chunking: chunking.value,
    ...(data.owner_id ? { owner_id: data.owner_id } : {}), ...dates(data),
    ...(uploadTarget.value ? { document_id: uploadTarget.value } : {}),
  }));
  return form;
}
async function previewImport() {
  previewLoading.value = true; previewError.value = "";
  const revision = previewInputs.value;
  try {
    const result = reprocessVersion.value
      ? await request(`/documents/${encodeURIComponent(uploadTarget.value)}/preview`, { version_id: reprocessVersion.value, chunking: chunking.value })
      : await request("/preview", uploadForm());
    if (revision === previewInputs.value && dialog.value === "upload") preview.value = result.results;
  } catch (reason) { previewError.value = reason instanceof Error ? reason.message : String(reason); }
  finally { previewLoading.value = false; }
}
function setCorrection(ordinal: number, patch: { text?: string; exclude?: boolean }) {
  const previous = chunking.value.corrections.find(row => row.ordinal === ordinal);
  chunking.value.corrections = [...chunking.value.corrections.filter(row => row.ordinal !== ordinal),
    { ...previous, ordinal, exclude: previous?.exclude ?? false, ...patch }];
}
function openReprocess() {
  if (!currentVersion.value) return;
  const versionId = version.value;
  const settings = currentVersion.value.chunking_json;
  openUpload(selected.value!.document.id);
  if (dialog.value !== "upload") return;
  reprocessVersion.value = versionId;
  activate.value = false;
  if (settings) {
    try { chunking.value = knowledgeChunkingSchema.parse(JSON.parse(settings)); } catch { /* Use current defaults for old versions. */ }
  }
  const corrections = chunking.value.corrections;
  void nextTick(() => { chunking.value.corrections = corrections; baseline.value = formSnapshot(); });
}
async function retryProcessing() {
  await request(`/documents/${encodeURIComponent(selected.value!.document.id)}/retry-processing`, { version_id: version.value });
  await loadDocument(selected.value!.document.id);
  openTaskPanel();
  if (taskTimer) clearTimeout(taskTimer);
  await pollTasks();
}
async function retryEnhancement() {
  const documentId = String(selected.value?.document.id), versionId = version.value;
  await request(`/versions/${encodeURIComponent(versionId)}/retry-enhancement`, {});
  await loadDocument(documentId, undefined, versionId);
  ElMessage.success(t("saved"));
}
const backlinksPanel = ref<{ refresh: () => Promise<void> }>();
const linkReview = ref<KnowledgeBacklink>();
const linkClass = ref(""), linkObject = ref(""), linkProperty = ref(""), linkBaseline = ref("");
const linkSnapshot = () => JSON.stringify([linkClass.value, linkObject.value, linkProperty.value]);
function openLinkReview(link: KnowledgeBacklink) {
  linkClass.value = objectTarget.value!.className; linkObject.value = objectTarget.value!.objectId;
  linkProperty.value = link.propertyName ?? ""; linkReview.value = link; linkBaseline.value = linkSnapshot();
}
async function saveLinkReview(state: string) {
  const link = linkReview.value;
  if (!link) return;
  await request("/actions/review", { kind: "mention", id: link.id, document_id: link.documentId, state,
    target_class: linkClass.value, target_id: linkObject.value, property_name: linkProperty.value || undefined });
  linkReview.value = undefined;
  await backlinksPanel.value?.refresh();
}
function addLinkAlias(link: KnowledgeBacklink) {
  openTerm();
  term.value.text = link.quote;
  term.value.target_class = objectTarget.value!.className;
  term.value.target_id = objectTarget.value!.objectId;
}
watch(objectTarget, () => { linkReview.value = undefined; });
const emptyTerm = () => ({ text: "", target_class: "", target_id: "", target_kind: "object", language: locale.value.startsWith("zh") ? "zh" : "en" });
const term = ref(emptyTerm()), editingTermId = ref("");
const formSnapshot = () => JSON.stringify({ spaceName: spaceName.value, spaceDraft: spaceDraft.value, chunking: chunking.value, metadata: metadata.value, term: term.value, files: files.value.map(file => [file.name, file.size, file.lastModified]), target: uploadTarget.value, activate: activate.value });
const dirty = () => !!dialog.value && baseline.value !== formSnapshot() || !!linkReview.value && linkBaseline.value !== linkSnapshot();
async function discardDialog() {
  if (busy.value) return false;
  if (dirty() && !await confirmDanger(t("discardHint"), t("discardTitle"), { confirmButtonText: t("discard"), cancelButtonText: t("cancel") })) return false;
  dialog.value = null; linkReview.value = undefined;
  return true;
}
useUnsavedChanges({ dirty, paths: () => [route.value.path], guardSamePath: async () => !dialog.value && !linkReview.value || await discardDialog() });
function beforeDialogClose(done: () => void) { void discardDialog().then(ok => { if (ok) done(); }); }
function showDialog(kind: "upload" | "metadata" | "term" | "space") { dialogError.value = ""; dialog.value = kind; baseline.value = formSnapshot(); }
function openSpace(row?: Row) {
  editingSpace.value = row;
  const list = (value: unknown) => typeof value === "string" ? JSON.parse(value) : value ?? [];
  spaceDraft.value = { title: row?.title ?? "", scope_type: row ? row.scope_type ?? "legacy" : "personal", organization_id: row?.organization_id ?? "", include_descendants: String(row?.include_descendants) === "true", access_json: list(row?.access_json), document_ids: list(row?.document_ids) };
  showDialog("space");
}
async function deleteSpace() {
  const target = editingSpace.value;
  if (!target?.can_delete || busy.value) return;
  if (governancePanel.value && !await governancePanel.value.beforeLeave()) return;
  const message = target.scope_type === "scenario"
    ? text(`删除“${target.title}”后，该场景知识范围将不可用。来源知识空间及其文档不受影响。未保存的设置将被丢弃。`, `After deleting “${target.title}”, this scenario scope will be unavailable. Source knowledge spaces and documents are unaffected. Unsaved settings will be discarded.`)
    : text(`删除“${target.title}”后，成员和智能体将无法再访问其中的文档、问答及检索结果。底层记录保留用于审计，界面暂不支持恢复。未保存的设置将被丢弃。`, `After deleting “${target.title}”, members and agents will no longer be able to access its documents, questions or search results. Records are retained for audit; restoration is not available in the interface. Unsaved settings will be discarded.`);
  if (!await confirmDanger(message, text("删除知识空间", "Delete knowledge space"), {
    confirmButtonText: text("删除知识空间", "Delete knowledge space"), cancelButtonText: t("cancel"),
  })) return;
  await run(async () => {
    await request("/actions/delete-space", { id: target.id, revision: target.revision });
    dialog.value = null;
    selected.value = null;
    space.value = "";
    await refresh();
    await changeSpace(space.value);
    ElMessage.success(text("知识空间已删除", "Knowledge space deleted"));
  });
}
function openUpload(target = "") {
  if (target && selected.value?.document.state === "offline") return;
  if (!canUpload.value) { ElMessage.info(text("请在可维护的来源知识空间中上传文档。", "Upload documents in a source knowledge space where you can contribute.")); return; }
  chunking.value = knowledgeChunkingSchema.parse({});
  chunkPreset.value = "";
  preview.value = []; previewError.value = ""; previewFile.value = 0; reprocessVersion.value = "";
  files.value = []; metadata.value = emptyMetadata(); uploadTarget.value = target; activate.value = true;
  if (target && selected.value) metadata.value = { ...emptyMetadata(), ...selected.value.document, title: selected.value.document.title, labels: [] };
  showDialog("upload");
  void refreshMediaSupport();
}
async function refreshMediaSupport() {
  mediaSupport.value = null;
  mediaSupportFailed.value = false;
  try {
    mediaSupport.value = await request("/media-support");
  } catch {
    mediaSupportFailed.value = true;
  }
}
function openMetadata(document: Row = selected.value!.document) {
  metadataDocument.value = document;
  metadata.value = { ...emptyMetadata(), ...document, labels: [] };
  showDialog("metadata");
}
function openTerm(row?: Row) {
  if (!canWrite("save-term")) return; editingTermId.value = row?.id ?? ""; term.value = row ? { text: row.text, target_class: row.target_class, target_id: row.target_id || "", target_kind: row.target_kind, language: row.language } : emptyTerm(); showDialog("term"); }
function versionOptionLabel(item: Row): string {
  const base = props.embedded ? `${t("version")} ${item.version_no}` : `${t("version")} ${item.version_no} · ${item.filename}`;
  if (item.processing_state === "failed") return `${base} · ${t("processingFailed")}`;
  if (item.processing_state !== "indexed") return `${base} · ${t("processing")}`;
  return base;
}
const currentVersionState = computed(() => String(currentVersion.value?.processing_state ?? ""));
const currentVersionError = computed(() =>
  currentVersionState.value === "failed" ? String(currentVersion.value?.processing_error ?? "") : "",
);
const canPublishCurrentVersion = computed(() =>
  !!selected.value
  && !!currentVersion.value
  && selected.value!.document.state !== "offline"
  && currentVersionState.value === "indexed"
  && !(version.value === selected.value.document.current_version_id && selected.value!.document.state === "active"),
);
function headers(): Record<string, string> {
  const token = getToken(), key = getApiKey();
  return {
    ...(key ? { "X-API-Key": key } : token ? { tk: token } : {}),
    "Accept-Language": locale.value,
  };
}
async function request(path: string, body?: unknown, signal?: AbortSignal) {
  const response = await fetch(`${api}/episteme${path}`, { signal, method: body === undefined ? "GET" : "POST", headers: { ...headers(), ...(body !== undefined ? { "Idempotency-Key": randomId(), ...(body instanceof FormData ? {} : { "Content-Type": "application/json" }) } : {}) }, body: body === undefined ? undefined : body instanceof FormData ? body : JSON.stringify(body) });
  const data = await response.json();
  if (!response.ok || data.success === false) throw new Error(data.error?.message ?? data.message ?? t("requestFailed"));
  return data;
}
async function run(operation: () => Promise<unknown>) { if (busy.value) return; busy.value = true; error.value = ""; if (dialog.value) dialogError.value = ""; try { await operation(); } catch (reason) { const message = reason instanceof Error ? reason.message : String(reason); if (dialog.value) dialogError.value = message; else error.value = message; } finally { busy.value = false; } }
async function refresh() {
  graphRevision.value++;
  access.value = await request("/access");
  spaces.value = await request("/spaces");
  if (!props.embedded && access.value?.actions["save-space"] && !spaces.value.some(item => item.scope_type === "personal" && String(item.owner_id) === String(user?.userId ?? user?.id))) {
    try { await request("/spaces/personal", {}); spaces.value = await request("/spaces"); }
    catch { /* Existing read-only members can still use their shared knowledge spaces. */ }
  }
  spaces.value = spaces.value.map(item => item.can_delete === false && item.title === "我的知识库"
    ? { ...item, title: text("我的知识空间", "My knowledge space") } : item);
  spaces.value.sort((a, b) => Number(b.scope_type === "personal" && String(b.owner_id) === String(user?.userId ?? user?.id)) - Number(a.scope_type === "personal" && String(a.owner_id) === String(user?.userId ?? user?.id)));
  if (!spaces.value.some(row => row.id === space.value)) space.value = spaces.value[0]?.id ?? "";
  if (space.value) [documents.value, terms.value] = await Promise.all([request(`/documents?space_id=${encodeURIComponent(space.value)}`), request(`/terms?space_id=${encodeURIComponent(space.value)}`)]);
  else { documents.value = []; terms.value = []; }
}
async function changeSpace(id: string) { if (governancePanel.value && !await governancePanel.value.beforeLeave()) return; space.value = id; resetSearch(); objectTarget.value = null; await router.replace({ query: { ...route.value.query, documentId: undefined, passageId: undefined, versionId: undefined, spaceId: id } }); selectedInquiry.value = ""; inquiryHistory.value = []; inlineCitation.value = false; citationOpen.value = false; await run(refresh); void loadInquiryHistory(); }
async function navigate(id: string) { if ((dialog.value || linkReview.value) && !await discardDialog()) return false; if (governancePanel.value && !await governancePanel.value.beforeLeave()) return false; error.value = ""; if (id !== "search") resetSearch(); await router.push({ path: route.value.path, query: { ...(id === "assistant" ? {} : { view: id }), ...(space.value ? { spaceId: space.value } : {}) } }); inlineCitation.value = false; citationOpen.value = false; navOpen.value = false; conversation.value?.collapse(); return true; }
function setSelected(data: Row) {
  selected.value = data;
  pending.value = [...data.mentions.map((row: Row) => ({ ...row, kind: "mention" })), ...data.assertions.map((row: Row) => ({ ...row, kind: "assertion" }))].filter(row => ["proposed", "needs_recheck", "evidence_lost", "conflict"].includes(row.state));
}
async function loadDocument(id: string, passage?: string, preferredVersion?: string) {
  setSelected(await request(`/documents/${encodeURIComponent(id)}`));
  if (currentSpace.value?.scope_type !== "scenario" && space.value !== selected.value!.document.space_id) { space.value = selected.value!.document.space_id; if (!props.embedded) await refresh(); }
  version.value = preferredVersion
    ?? selected.value!.passages.find((row: Row) => row.id === passage)?.version_id
    ?? selected.value!.document.current_version_id ?? versions.value[0]?.id ?? "";
  selectedPassage.value = passage ?? visiblePassages.value[0]?.id ?? "";
  diffFrom.value = ""; differences.value = []; compared.value = false; readerTab.value = "passages";
  await nextTick(); scrollToPassage();
}
async function openDocument(id: string, passage?: string) { await router.push({ path: route.value.path, query: { view: "documents", spaceId: space.value, documentId: id, ...(passage ? { passageId: passage } : {}) } }); }
async function openGraphDocument(documentId: string, passageId?: string, versionId?: string) {
  await router.push({ path: route.value.path, query: { view: "graph", spaceId: space.value, documentId, ...(passageId ? { passageId } : {}), ...(versionId ? { versionId } : {}) } });
}
function scrollToPassage() {
  if (!props.embedded) document.getElementById(`passage-${selectedPassage.value}`)?.scrollIntoView({ block: "nearest" });
  document.getElementById(`source-${selectedPassage.value}`)?.scrollIntoView({ block: "nearest" });
}
async function selectPassage(id: string) { selectedPassage.value = id; await nextTick(); scrollToPassage(); }
const isMarkdownSource = computed(() => /\.(?:md|markdown)$/i.test(currentVersion.value?.filename ?? ""));
watch(() => [route.value.query.documentId, route.value.query.passageId, route.value.query.versionId], async () => { if (!props.embedded && ready.value && typeof route.value.query.documentId === "string") await run(() => loadDocument(String(route.value.query.documentId), typeof route.value.query.passageId === "string" ? route.value.query.passageId : undefined, typeof route.value.query.versionId === "string" ? route.value.query.versionId : undefined)); });
watch(version, () => { if (!visiblePassages.value.some(row => row.id === selectedPassage.value)) selectedPassage.value = visiblePassages.value[0]?.id ?? ""; differences.value = []; compared.value = false; });
async function install() { await request("/install", {}); await refresh(); if (!spaces.value.length) { const initial = await request("/actions/save-space", { title: t("space") }); space.value = initial.id; await refresh(); } }
function addFiles(incoming: File[]) {
  for (const file of incoming) {
    const media = knowledgeMediaFormat(file.name);
    if (media && !mediaSupport.value?.[media.kind]) {
      ElMessage.warning(t(mediaSupport.value ? (media.kind === "audio" ? "audioModelRequired" : "videoModelRequired")
        : mediaSupportFailed.value ? "mediaSupportUnavailable" : "checkingMediaSupport"));
      return;
    }
  }
  const next = [...files.value, ...incoming].filter((file, index, all) => all.findIndex(other => other.name === file.name && other.size === file.size && other.lastModified === file.lastModified) === index);
  if (next.length > (uploadTarget.value ? 1 : 10) || next.some(file => file.size > KNOWLEDGE_FILE_MAX_BYTES || !isKnowledgeFile(file.name)) || next.reduce((sum, file) => sum + file.size, 0) > KNOWLEDGE_UPLOAD_MAX_BYTES) { ElMessage.warning(t("invalidFiles")); return; }
  files.value = next;
}
function pick(event: Event) { const input = event.target as HTMLInputElement; addFiles(Array.from(input.files ?? [])); input.value = ""; }
function drop(event: DragEvent) { dragging.value = false; addFiles(Array.from(event.dataTransfer?.files ?? [])); }
async function saveDialog() {
  let uploadedVersionId: string | undefined;
  if (dialog.value === "space") {
    const name = spaceDraft.value.title.trim();
    if (!name || spaceDraft.value.access_json.some(grant => !grant.id) || (spaceDraft.value.scope_type === "department" && !spaceDraft.value.organization_id)) throw new Error(t("required"));
    const created = await request("/actions/save-space", { ...spaceDraft.value, scope_type: spaceDraft.value.scope_type === "legacy" ? undefined : spaceDraft.value.scope_type, title: name, labels: editingSpace.value ? JSON.parse(editingSpace.value.labels || "[]") : [], ...(editingSpace.value ? { id: editingSpace.value.id, revision: editingSpace.value.revision } : {}) });
    dialog.value = null;
    await changeSpace(created.id);
    await refresh();
    ElMessage.success(t("saved"));
    return;
  }
  if (dialog.value === "upload") {
    if (chunking.value.overlap >= chunking.value.maxLength) throw new Error(text("重叠长度必须小于切片长度", "Overlap must be smaller than chunk length"));
    if (!reprocessVersion.value && (!files.value.length || !metadata.value.document_type.trim())) throw new Error(t("required"));
    const submission = reprocessVersion.value
      ? await request(`/documents/${encodeURIComponent(uploadTarget.value)}/reprocess`, { version_id: reprocessVersion.value, chunking: chunking.value, activate: activate.value })
      : await request("/upload", uploadForm());
    if (uploadTarget.value) uploadedVersionId = submission.results[0].version_id;
    for (const task of submission.results ?? []) if (task.runId) knownTaskStates.set(task.runId, task.state);
    window.dispatchEvent(new CustomEvent("episteme-ingestion-submitted", { detail: { spaceId: space.value, tasks: submission.results } }));

  } else if (dialog.value === "metadata") {
    if (!metadata.value.title.trim() || !metadata.value.document_type.trim()) throw new Error(t("required"));
    await request("/actions/update-document", { document_id: metadataDocument.value!.id, revision: metadataDocument.value!.revision, title: metadata.value.title.trim(), document_type: metadata.value.document_type.trim(), owner_id: metadata.value.owner_id || user?.userId, effective_from: metadata.value.effective_from ? new Date(metadata.value.effective_from).toISOString() : null, effective_to: metadata.value.effective_to ? new Date(metadata.value.effective_to).toISOString() : null, review_at: metadata.value.review_at ? new Date(metadata.value.review_at).toISOString() : null });
  } else {
    if (!term.value.text.trim() || !term.value.target_class.trim() || (term.value.target_kind !== "type" && !term.value.target_id.trim())) throw new Error(t("required"));
    await request("/actions/save-term", { ...term.value, text: term.value.text.trim(), ...(editingTermId.value ? { id: editingTermId.value } : {}), space_id: space.value, source: "manual" });
  }
  const imported = dialog.value === "upload";
  dialog.value = null; await refresh();
  if (imported && !isReader.value) page.value = 1;
  if (isReader.value) await loadDocument(selected.value!.document.id, undefined, uploadedVersionId);
  ElMessage.success(t(imported ? "submitted" : "saved"));
  if (imported) { openTaskPanel(); if (taskTimer) clearTimeout(taskTimer); await pollTasks(); }
}
function dates(data: DocumentFieldsValue) { return Object.fromEntries(["effective_from", "effective_to", "review_at"].filter(key => data[key as keyof DocumentFieldsValue]).map(key => [key, new Date(String(data[key as keyof DocumentFieldsValue])).toISOString()])); }
async function search() {
  if (!query.value.trim() || !validDefinitionParameters.value) return;
  resetSearch();
  const generation = searchGeneration;
  const controller = new AbortController(); searchController = controller;
  const searchRequest = request("/search", { query: query.value.trim(), space_id: space.value, mode: retrieval.value.mode, limit: retrieval.value.topK, candidate_limit: retrieval.value.candidateLimit, rerank: retrieval.value.rerank, min_relevance: retrieval.value.minRelevance, version_scope: searchVersionScope.value, neighborhood: !!searchObjectId.value && !!searchType.value && searchNeighborhood.value, state: searchState.value, ...(searchObjectId.value ? { object_ids: [searchObjectId.value] } : {}), ...(searchDocumentType.value ? { document_type: searchDocumentType.value } : {}), ...(searchFrom.value ? { from: new Date(searchFrom.value).toISOString() } : {}), ...(searchTo.value ? { to: new Date(searchTo.value).toISOString() } : {}), ...(searchType.value ? { object_type: searchType.value } : {}), ...(searchPredicate.value ? { predicate: searchPredicate.value } : {}), ...(definition.value ? { definitionId: definition.value, parameters: definitionParameters.value } : {}) }, controller.signal);
  const reviewedRequest = !searchObjectId.value && !searchType.value && !searchPredicate.value && !definition.value && !searchDocumentType.value && !searchFrom.value && !searchTo.value && searchVersionScope.value === "current" && searchState.value === "active"
    ? request("/reviewed-answers", { space_id: space.value, query: query.value.trim() }, controller.signal) : [];
  try {
    const [hits, answers] = await Promise.allSettled([searchRequest, reviewedRequest]);
    if (generation !== searchGeneration) return;
    if (hits.status === "fulfilled") results.value = hits.value;
    if (answers.status === "fulfilled") reviewedAnswers.value = answers.value;
    searched.value = hits.status === "fulfilled" && answers.status === "fulfilled";
    if (hits.status === "rejected") throw hits.reason;
    if (answers.status === "rejected") throw answers.reason;
  } catch (error) { if (generation === searchGeneration) throw error; }
}
function reviewedCitations(row: Row): KnowledgeCitation[] {
  try {
    const unique = new Map<string, KnowledgeCitation>();
    for (const sentence of JSON.parse(row.context_json).sentences)
      for (const citation of sentence.citations) unique.set(citation.id, citation);
    return [...unique.values()];
  } catch { return []; }
}
async function feedbackResult(result: Row, helpful: boolean) {
  let comment = "";
  if (!helpful) {
    try {
      const response = await ElMessageBox.prompt(t("feedbackPrompt"), t("sendFeedback"), {
        inputType: "textarea", confirmButtonText: t("submitFeedback"), cancelButtonText: t("cancel"),
        inputValidator: value => !value?.trim() || value.length > 4000 ? t("feedbackRequired") : true,
      });
      comment = response.value.trim();
    } catch { return; }
  }
  await run(async () => {
    await request("/actions/feedback", { space_id: space.value, passage_id: result.id, query: query.value, helpful: String(helpful), comment });
    ElMessage.success(t("feedbackSubmitted"));
  });
}
async function review(row: Row, state: string) { await request("/actions/review", { kind: row.kind, id: row.id, document_id: selected.value!.document.id, state, ...(row.kind === "mention" ? { target_class: row.target_class, target_id: row.target_id, property_name: row.property_name || undefined } : {}) }); setSelected(await request(`/documents/${selected.value!.document.id}`)); }
async function lifecycle(operation: string) {
  if (operation === "reactivate" && !await confirmDanger(text("确认重新上线此文档？重新上线后，当前版本将恢复用于知识检索。", "Put this document online again? Its selected version will become available to knowledge retrieval."), text("重新上线文档", "Put document online"), { confirmButtonText: text("重新上线", "Put online"), cancelButtonText: t("cancel") })) return;
  if (operation === "offline" && !await confirmDanger(t("offlineHint"), t("offlineTitle"), { confirmButtonText: t("takeOffline"), cancelButtonText: t("cancel") })) return;
  await request(`/actions/${operation === "reactivate" ? "publish" : operation}`, { document_id: selected.value!.document.id, version_id: version.value, revision: selected.value!.document.revision, ...(operation === "reactivate" ? { reactivate: true } : {}) }); await refresh(); await loadDocument(selected.value!.document.id);
}
async function compareVersions() { differences.value = await request(`/documents/${selected.value!.document.id}/diff?from=${encodeURIComponent(diffFrom.value)}&to=${encodeURIComponent(version.value)}`); compared.value = true; }
async function downloadSource() { const response = await fetch(`${api}/episteme/versions/${encodeURIComponent(version.value)}/source`, { headers: headers() }); if (!response.ok) throw new Error(t("requestFailed")); const url = URL.createObjectURL(await response.blob()), link = document.createElement("a"); link.href = url; link.download = currentVersion.value?.filename ?? "document"; link.click(); setTimeout(() => URL.revokeObjectURL(url), 1000); }
const sourceUrl = ref(""), sourceLoading = ref(false), sourceError = ref(""), sourceWidth = ref(1), sourceHeight = ref(1);
const mediaPlayer = ref<HTMLMediaElement>();
const sourceVisible = computed(() => props.embedded ? citationTab.value === "source" : readerTab.value !== "links");
let previewGeneration = 0;
function sourceLocation(value: unknown): Row { if (typeof value === "object" && value) return value as Row; try { return JSON.parse(String(value)); } catch { return {}; } }
const location = computed(() => sourceLocation(activePassage.value?.location));
function finishMediaLoad() {
  sourceLoading.value = false;
  seekMedia();
}
function failMediaLoad() {
  sourceLoading.value = false;
  sourceError.value = t("mediaPlaybackFailed");
}
function seekMedia() {
  const player = mediaPlayer.value, position = knowledgeMediaLocationSchema.safeParse(location.value);
  if (player && player.readyState > 0 && position.success)
    player.currentTime = Math.min(position.data.startMs / 1000, player.duration || Infinity);
}
watch(() => location.value.startMs, seekMedia, { flush: "post" });
const sourceStyle = computed(() => { if (!Array.isArray(location.value.bbox)) return {}; const [x1, y1, x2, y2] = location.value.bbox, scale = location.value.unit === "point" ? 150 / 72 : 1; return { left: `${100 * x1 * scale / sourceWidth.value}%`, top: `${100 * y1 * scale / sourceHeight.value}%`, width: `${100 * (x2 - x1) * scale / sourceWidth.value}%`, height: `${100 * (y2 - y1) * scale / sourceHeight.value}%` }; });
watch([version, mediaSource, isSpreadsheetSource, () => mediaSource.value ? undefined : location.value.page, sourceVisible], async (_values, _oldValues, onCleanup) => {
  const controller = new AbortController();
  onCleanup(() => controller.abort());
  const generation = ++previewGeneration; if (sourceUrl.value.startsWith("blob:")) URL.revokeObjectURL(sourceUrl.value); sourceUrl.value = ""; sourceError.value = ""; sourceLoading.value = false;
  if (isSpreadsheetSource.value || !sourceVisible.value || !version.value || !mediaSource.value && !/\.(pdf|docx?|pptx?|xlsx?|png|jpe?g|tiff?|bmp|webp)$/i.test(currentVersion.value?.filename ?? "")) return;
  sourceLoading.value = true;
  const versionUrl = `${api}/episteme/versions/${encodeURIComponent(version.value)}`;
  if (mediaSource.value) {
    sourceUrl.value = `${versionUrl}/playback`;
    return;
  }
  try { const response = await fetch(`${versionUrl}/source?page=${location.value.page ?? 1}`, { headers: headers(), signal: controller.signal }); if (!response.ok) throw new Error(t("requestFailed")); const blob = await response.blob(); if (generation === previewGeneration) sourceUrl.value = URL.createObjectURL(blob); }
  catch (reason) { if (!controller.signal.aborted && generation === previewGeneration) sourceError.value = String(reason); }
  finally { if (generation === previewGeneration) sourceLoading.value = false; }
});
onBeforeUnmount(() => { searchController?.abort(); historyController?.abort(); stopped = true; if (taskTimer) clearTimeout(taskTimer); previewGeneration++; if (sourceUrl.value.startsWith("blob:")) URL.revokeObjectURL(sourceUrl.value); });
function typeLabel(value: string) { if (!value) return "—"; return ["manual", "policy", "report", "contract", "other"].includes(value) ? t(value as EpistemeTextKey) : value; }
function stateLabel(value: string) { return ["active", "draft", "offline", "superseded"].includes(value) ? t(value as EpistemeTextKey) : value; }
function owner(row: Row) {
  if (!row.owner_id) return "—";
  const currentName = String(row.owner_id) === String(user?.userId ?? user?.id) ? user?.userName || user?.loginCode : "";
  return ownerNames.value.get(String(row.owner_id)) || row.owner_name || currentName || t(ownersLoading.value ? "memberNameLoading" : "memberNameUnavailable");
}
function heading(value: string) {
  const display = (part: unknown) => String(part).replace(/^xl\/worksheets\/sheet(\d+)\.xml$/, (_, number) => `${t("worksheet")} ${number}`);
  try { const data = JSON.parse(value); return Array.isArray(data) ? data.map(display).join(" › ") : display(data); }
  catch { return value ? display(value) : ""; }
}
function locationLabel(value: unknown) {
  const data = sourceLocation(value), media = knowledgeMediaLocationSchema.safeParse(data);
  if (media.success) {
    const { startMs, endMs, track } = media.data;
    const time = (ms: number) => `${Math.floor(ms / 60000)}:${String(Math.floor(ms / 1000) % 60).padStart(2, "0")}`;
    return track === "video" ? time(startMs) : `${time(startMs)}–${time(endMs)}`;
  }
  return data.page ? `${t("page")} ${data.page}` : data.startLine ? `${t("lines")} ${data.startLine}–${data.endLine ?? data.startLine}` : t("sourceLocation");
}
function clearDocumentFilters() { documentQuery.value = ""; documentState.value = ""; documentType.value = ""; onlyReview.value = false; }
function showDueDocuments() { clearDocumentFilters(); onlyReview.value = true; }
const editorAvailable = ref(false);
const editingDocument = ref<{ id: string; versionId: string }>();
const documentEditor = ref<InstanceType<typeof KnowledgeDocumentEditor>>();
watch(() => route.value.fullPath, () => { editingDocument.value = undefined; });
const canEditOnline = computed(() => !props.embedded && editorAvailable.value && canUpload.value
  && !!currentVersion.value && selected.value?.document.state !== "offline"
  && currentVersion.value.id === versions.value[0]?.id
  && knowledgeEditorFileLimit(String(currentVersion.value.filename)) !== null);
async function closeDocumentEditor(done?: () => void) {
  if (documentEditor.value && !await documentEditor.value.beforeLeave()) return;
  editingDocument.value = undefined; done?.();
}
async function savedDocumentEdit(result: { results: Array<{ version_id: string; runId?: string; state?: string }> }) {
  const id = editingDocument.value?.id;
  editingDocument.value = undefined;
  for (const task of result.results) if (task.runId) knownTaskStates.set(task.runId, task.state ?? "pending");
  window.dispatchEvent(new CustomEvent("episteme-ingestion-submitted", { detail: { spaceId: space.value, tasks: result.results } }));
  await run(async () => { await refresh(); if (id) await loadDocument(id, undefined, result.results[0]?.version_id); });
  ElMessage.success(text("新版本已提交处理，完成后可发布。", "The new version is being processed. Publish it when ready."));
}
onMounted(async () => {
  if (props.embedded) return;
  try { editorAvailable.value = !!(await request("/document-editor")).available; }
  catch { editorAvailable.value = false; }
});

const actions = computed<PlatformPageAction[]>(() => isReader.value ? [
  ...(canEditOnline.value ? [{ id: "edit-online", label: text("在线编辑", "Edit online"), icon: FilePenLine, disabled: busy.value, onClick: () => { editingDocument.value = { id: String(selected.value!.document.id), versionId: version.value }; } }] : []),
  { id: "download", label: t("download"), icon: Download, disabled: busy.value, onClick: () => run(downloadSource) },
  ...(canWrite("update-document") ? [{ id: "edit", label: t("edit"), icon: Pencil, disabled: busy.value, onClick: () => openMetadata() }] : []),
  ...(canWrite("publish") ? [{ id: "publish", label: t("publish"), primary: true, disabled: busy.value || !canPublishCurrentVersion.value, onClick: () => run(() => lifecycle("publish")) }] : []),
] : [
  { id: "refresh", label: t("refresh"), icon: RefreshCw, iconOnly: true, disabled: busy.value, onClick: () => view.value === "governance" ? governancePanel.value?.refresh() : run(refresh) },
  ...(space.value && view.value === "documents" ? [{ id: "processing", label: processingSummary.value, icon: ListChecks, onClick: openTaskPanel }, ...(canWrite("register") ? [{ id: "upload", label: t("upload"), icon: Upload, primary: true, disabled: !canUpload.value, onClick: () => openUpload() }] : [])] : []),
  ...(space.value && view.value === "terms" && canWrite("save-term") ? [{ id: "term", label: t("addTerm"), icon: Plus, primary: true, onClick: () => openTerm() }] : []),
]);
const more = computed<PlatformPageAction[]>(() => isReader.value ? [
  ...(canWrite("publish") && selected.value!.document.state === "offline" ? [{ id: "reactivate", icon: RotateCcw, label: text("重新上线", "Put online"), disabled: busy.value || currentVersionState.value !== "indexed", onClick: () => run(() => lifecycle("reactivate")) }] : []),
  ...(canUpload.value && selected.value!.document.state !== "offline" && currentVersionState.value === "failed" ? [{ id: "retry-processing", icon: RefreshCw, label: text("重新处理", "Retry processing"), onClick: () => run(retryProcessing) }] : []),
  ...(canWrite("register") ? [{ id: "version", icon: FilePlus2, label: t("newVersion"), disabled: selected.value!.document.state === "offline", onClick: () => openUpload(selected.value!.document.id) }] : []),
  ...(canUpload.value && selected.value!.document.state !== "offline" ? [{ id: "reprocess", icon: Scissors, label: text("重新分段", "Reprocess chunks"), onClick: openReprocess }] : []),
  ...(canUpload.value && ["failed", "restricted"].includes(currentVersion.value?.enhancement_state) && selected.value!.document.state !== "offline"
  && currentVersionState.value === "indexed"
    ? [{ id: "retry-enhancement", icon: Sparkles, label: text("重试本体增强", "Retry ontology enrichment"), onClick: () => run(retryEnhancement) }] : []),
  ...(canMove.value ? [{ id: "move", icon: FolderInput, label: text("移动到知识空间", "Move to knowledge space"), onClick: () => { moveTarget.value = ""; moveOpen.value = true; } }] : []),
  ...(canWrite("offline") ? [{ id: "offline", icon: CircleMinus, label: t("takeOffline"), danger: true, disabled: busy.value || selected.value!.document.state !== "active", onClick: () => run(() => lifecycle("offline")) }] : []),
  ...(selected.value!.document.can_delete ? [{ id: "delete-document", icon: Trash2, label: text("删除文档", "Delete document"), danger: true, disabled: busy.value, onClick: () => openDocumentDeletion(selected.value!.document) }] : []),
] : [
  ...(view.value === "documents" && space.value ? [
    { id: "index-status", label: text("索引状态", "Index status"), icon: Database, onClick: showIndexStatus },
    { id: "recycle-bin", label: text("回收站", "Recycle bin"), icon: Trash2, onClick: openRecycleBin },
  ] : []),
  ...(access.value?.canManage ? [{ id: "sync-model", label: t("syncModel"), icon: Network, dividerBefore: view.value === "documents" && !!space.value,
    onClick: () => run(async () => { await request("/refresh-model", {}); ElMessage.success(t("modelSynced")); }) }] : []),
]);
onMounted(async () => { if (props.embedded) return; await run(async () => { await refresh(); if (typeof route.value.query.documentId === "string") await loadDocument(route.value.query.documentId, typeof route.value.query.passageId === "string" ? route.value.query.passageId : undefined, typeof route.value.query.versionId === "string" ? route.value.query.versionId : undefined); }); ready.value = true; void loadInquiryHistory(); await pollTasks(true); });

// Citation navigation owns its load so a newer click cannot be dropped by an earlier request.
watch(() => props.address, async (_, _previous, onCleanup) => {
  if (!props.embedded || typeof route.value.query.documentId !== "string") return;
  let current = true;
  onCleanup(() => { current = false; });
  const documentId = route.value.query.documentId;
  const passageId = route.value.query.passageId;
  busy.value = true; error.value = ""; selected.value = null;
  citationTab.value = "passages";
  try {
    const data = await request(`/documents/${encodeURIComponent(documentId)}`);
    if (!current) return;
    setSelected(data);
    space.value = data.document.space_id;
    version.value = typeof route.value.query.versionId === "string" ? route.value.query.versionId : data.passages.find((row: Row) => row.id === passageId)?.version_id ?? data.document.current_version_id ?? versions.value[0]?.id ?? "";
    selectedPassage.value = typeof passageId === "string" ? passageId : visiblePassages.value[0]?.id ?? "";
    ready.value = true;
    await nextTick(); scrollToPassage();
  } catch (reason) {
    if (current) error.value = reason instanceof Error ? reason.message : String(reason);
  } finally { if (current) busy.value = false; }
}, { immediate: true });
watch([pageTitle, selectedPassage], () => {
  if (props.embedded) emit("context", {
    url: route.value.fullPath, label: pageTitle.value,
    selection: activePassage.value ? [{ kind: "knowledge-passage", id: selectedPassage.value, label: `${heading(activePassage.value.heading_path)} · ${locationLabel(activePassage.value.location)}`, url: route.value.fullPath }] : [],
  });
});
watch(citationTab, async () => { await nextTick(); scrollToPassage(); });
</script>

<template>
  <main class="episteme-frame" :class="{ 'citation-reader': embedded }"><div class="episteme">
    <button v-if="!embedded && navOpen" class="knowledge-nav-scrim" :aria-label="text('收起导航', 'Close navigation')" @click="navOpen = false" />
    <KnowledgeWorkspaceNav v-if="!embedded" :class="{ 'nav-open': navOpen }" :spaces="spaces" :space-id="space" :active="inlineCitation ? 'assistant' : isReader && view !== 'graph' ? 'documents' : view" :history="inquiryHistory" :history-error="historyError" :selected-record="selectedInquiry" :busy="busy" @new="newInquiry" @navigate="navigate" @space="changeSpace" @create-space="openSpace()" @manage-space="openSpace(currentSpace)" @configure-agent="openAgentScope" @history="selectInquiry" @retry="loadInquiryHistory" @close="navOpen = false" />
    <div class="knowledge-stage" :class="{ 'has-workspace': !embedded && panelVisible, 'is-embedded': embedded }">
    <button v-if="!embedded" class="knowledge-nav-toggle" :aria-label="text('展开导航', 'Open navigation')" @click="navOpen = !navOpen"><PanelLeft :size="18" /></button>
    <el-alert v-if="!embedded && error && !panelVisible && space" class="knowledge-home-error" :title="error" type="error" show-icon @close="error = ''" />
    <KnowledgeConversation v-if="!embedded && space" v-show="!inlineCitation || !citationOpen || citationView === 'side'" ref="conversation" :floating="panelVisible" :space-id="space" :space-title="spaceTitle" :document-count="activeDocumentCount" :can-upload="canWrite('register')" :request="request" @navigate="navigate" @upload="openUpload()" @cite="openConversationCitation" @completed="inquiryCompleted" @selected="selectedInquiry = $event" />
    <section v-show="embedded || !space || panelVisible && !inlineCitation" v-loading="busy && !dialog" class="workspace" :aria-label="pageTitle">
      <div v-if="!embedded && panelVisible" class="knowledge-workspace-heading"><PlatformPageHeader :title="pageTitle" :description="pageDescription" :actions="actions" :more="more" :more-label="t('more')" :back-label="isReader ? (view === 'graph' ? t('backToGraph') : t('back')) : undefined" @back="navigate(view === 'graph' ? 'graph' : 'documents')" /><div class="workspace-window-controls"><button :data-tooltip="text('返回问答', 'Return to inquiry')" :aria-label="text('返回问答', 'Return to inquiry')" @click="closeWorkspace"><X :size="17" /></button></div></div>
      <div v-if="error" class="error-banner platform-page-gutter"><el-alert :title="error" type="error" show-icon @close="error = ''" /></div>
      <KnowledgeEmptyState v-if="!embedded && !space && ready && !error && access?.installed === false && access.canManage" :description="t('setup')" :hint="t('setupHint')"><el-button type="primary" @click="run(install)">{{ t('install') }}</el-button></KnowledgeEmptyState>
      <template v-else-if="space">


        <section v-if="!embedded && !isReader && view === 'documents'" class="page-body platform-page-gutter">
          <el-alert v-if="dueReviews.length" class="deadline-reminder" :title="`${t('reviewReminder')} · ${dueReviews.length}`" type="warning" show-icon :closable="false"><p>{{ t('reviewReminderHint') }}</p><el-button link type="primary" @click="showDueDocuments">{{ t('showDueDocuments') }}</el-button></el-alert>
          <div class="filter-bar"><el-input v-model="documentQuery" clearable :placeholder="t('filterDocuments')" :aria-label="t('filterDocuments')" class="query-input"><template #prefix><Search :size="15" /></template></el-input><el-select v-model="documentState" :aria-label="t('state')" :placeholder="t('allStates')" clearable><el-option v-for="state in ['active', 'draft', 'offline']" :key="state" :value="state" :label="stateLabel(state)" /></el-select><el-select v-model="documentType" :aria-label="t('type')" :placeholder="t('allTypes')" clearable><el-option v-for="kind in documentTypes" :key="kind" :value="kind" :label="typeLabel(kind)" /></el-select><el-checkbox v-model="onlyReview">{{ t('onlyReview') }}</el-checkbox><span class="catalog-count">{{ visibleDocuments.length }} {{ t('total') }}</span></div>
          <div class="episteme-table-surface clickable-rows">
            <el-table :data="pagedDocuments" height="100%" row-class-name="document-row" @row-click="(row: Row) => openDocument(row.id)">
              <el-table-column :label="t('title')" min-width="200"><template #default="{ row }"><div class="document-cell"><FileText :size="18" /><button class="text-link document-title" :data-tooltip="row.title" @click.stop="openDocument(row.id)">{{ row.title }}</button></div></template></el-table-column>
              <el-table-column :label="t('type')" min-width="100"><template #default="{ row }">{{ typeLabel(row.document_type) }}</template></el-table-column>
              <el-table-column :label="t('state')" min-width="150"><template #default="{ row }"><div class="document-state"><el-tag :type="row.state === 'active' ? 'success' : 'info'" effect="light" size="small">{{ stateLabel(row.state) }}</el-tag><button v-if="documentTask(row.id) && documentTask(row.id)!.state !== 'completed'" type="button" class="document-processing" :class="{ failed: documentTask(row.id)!.state === 'failed' }" :aria-label="`${row.title} · ${t('processingProgress')}`" @click.stop="openTaskPanel"><span>{{ taskStage(documentTask(row.id)!) }}</span><ChevronRight :size="12" /></button></div></template></el-table-column>
              <el-table-column :label="t('owner')" min-width="90" show-overflow-tooltip><template #default="{ row }">{{ owner(row) }}</template></el-table-column>
              <el-table-column :label="t('reviewDates')" min-width="190"><template #default="{ row }"><DocumentDeadlineStatus :document="row" :editable="canWrite('update-document')" @edit="openMetadata(row)" /></template></el-table-column>
              <template #empty><KnowledgeEmptyState :description="documents.length ? t('noMatches') : t('emptyDocuments')" :hint="documents.length ? t('emptyResultHint') : t('emptyDocumentsHint')"><el-button v-if="documents.length" @click="clearDocumentFilters">{{ t('clearFilters') }}</el-button><el-button v-else-if="canWrite('register')" type="primary" @click="openUpload()">{{ t('upload') }}</el-button></KnowledgeEmptyState></template>
            </el-table>
          </div><footer v-if="visibleDocuments.length > 20" class="table-footer"><el-pagination v-model:current-page="page" :page-size="20" :total="visibleDocuments.length" layout="prev, pager, next" /></footer>
        </section>
        <DocumentGraph v-else-if="!embedded && !isReader && view === 'graph'" :space-id="space" :revision="graphRevision" :request="request" @open="openGraphDocument" />
        <section v-else-if="!embedded && !isReader && view === 'search'" class="page-body platform-page-gutter">
          <form class="search-form" @submit.prevent="run(search)"><div class="search-line"><el-input v-model="query" clearable :placeholder="t('searchPlaceholder')" :aria-label="t('searchPlaceholder')"><template #prefix><Search :size="16" /></template></el-input><el-button type="primary" native-type="submit" :disabled="!query.trim() || !validDefinitionParameters">{{ t('search') }}</el-button><el-button :aria-expanded="advanced" @click="advanced = !advanced">{{ t('filters') }}</el-button></div>
            <el-form v-if="advanced" label-position="top" class="search-filters"><KnowledgeDisclosure class="search-retrieval-settings" :title="text('检索设置', 'Retrieval settings')"><RetrievalSettings v-model="retrieval" :columns="3" :show-parent-context="false" /></KnowledgeDisclosure><el-form-item :label="t('versionScope')"><el-select v-model="searchVersionScope"><el-option v-for="scope in ['current', 'history', 'all']" :key="scope" :value="scope" :label="t(({current: 'currentVersions', history: 'historicalVersions', all: 'allVersions'} as const)[scope as 'current'])" /></el-select></el-form-item><el-form-item :label="t('state')"><el-select v-model="searchState"><el-option v-for="state in ['active', 'draft', 'offline']" :key="state" :value="state" :label="stateLabel(state)" /></el-select></el-form-item><el-form-item :label="t('type')"><el-select v-model="searchDocumentType" clearable filterable :placeholder="t('allTypes')"><el-option v-for="kind in documentTypes" :key="kind" :value="kind" :label="typeLabel(kind)" /></el-select></el-form-item><ObjectPicker v-model:class-name="searchType" v-model:object-id="searchObjectId" :required="false" @error="error = $event" /><el-form-item v-if="searchType" :label="t('predicate')"><el-select v-model="searchPredicate" clearable filterable :placeholder="t('optional')"><el-option v-for="item in searchPredicates" :key="item.name" :value="item.name" :label="item.label || item.name" /></el-select></el-form-item><el-form-item v-if="searchType && searchObjectId"><el-checkbox v-model="searchNeighborhood">{{ t('neighborSearch') }}</el-checkbox></el-form-item><el-form-item :label="t('definition')">
              <el-select v-model="definition" filterable clearable :loading="definitionsLoading" :placeholder="t('chooseDefinition')">
                <el-option v-for="item in availableDefinitions" :key="item.id" :value="item.id" :label="item.name" />
              </el-select>
              <p v-if="definitionError" class="form-hint" role="alert">{{ definitionError }}</p>
            </el-form-item>
            <el-form-item v-for="parameter in selectedDefinition?.parameters ?? []" :key="parameter.name" :label="parameter.name" :required="parameter.defaultValue === undefined">
              <el-input-number v-if="parameter.type === 'number'" :model-value="typeof definitionParameters[parameter.name] === 'number' ? Number(definitionParameters[parameter.name]) : undefined" @update:model-value="definitionParameters[parameter.name] = $event" />
              <el-select v-else-if="parameter.type === 'boolean'" :model-value="definitionParameters[parameter.name]" @update:model-value="definitionParameters[parameter.name] = $event">
                <el-option :value="true" :label="t('yes')" /><el-option :value="false" :label="t('no')" />
              </el-select>
              <el-input v-else :model-value="String(definitionParameters[parameter.name] ?? '')" @update:model-value="definitionParameters[parameter.name] = $event" />
            </el-form-item><el-form-item :label="t('startDate')"><el-date-picker v-model="searchFrom" type="datetime" value-format="YYYY-MM-DDTHH:mm:ssZ" clearable /></el-form-item><el-form-item :label="t('endDate')"><el-date-picker v-model="searchTo" type="datetime" value-format="YYYY-MM-DDTHH:mm:ssZ" clearable /></el-form-item></el-form>
          </form>
          <div class="scroll-content search-results"><KnowledgeEmptyState v-if="!results.length && !reviewedAnswers.length" :description="searched ? t('noMatches') : t('searchEmpty')" :hint="searched ? t('emptyResultHint') : t('searchEmptyHint')"></KnowledgeEmptyState><template v-else><article v-for="answer in reviewedAnswers" :key="answer.id" class="search-result">
              <el-tag size="small" effect="light">{{ t('reviewedAnswers') }}</el-tag><h3>{{ answer.question }}</h3>
              <p class="reading-text">{{ answer.answer }}</p>
              <el-button v-for="citation in reviewedCitations(answer)" :key="citation.id" text type="primary" @click="showAnswerCitation(citation)">{{ citation.title }}</el-button>
            </article><p v-if="results.length" class="result-count">{{ results.length }} {{ t('results') }}</p><article v-for="result in results" :key="result.id" class="search-result"><button class="text-link result-title" @click="showPassageCitation(result.document_id, result.id, documents.find(row => row.id === result.document_id)?.title, result.version_id)"><FileText :size="16" />{{ documents.find(row => row.id === result.document_id)?.title || t('sourceDocument') }}<ArrowUpRight :size="14" /></button><el-tag v-if="result.historical" type="warning" effect="light" size="small">{{ t('historicalVersions') }} · {{ t('version') }} {{ result.version_no }}</el-tag><p class="reading-text">{{ result.text }}</p><div class="source-caption">{{ heading(result.heading_path) }}<span>{{ locationLabel(result.location) }}</span></div><KnowledgeFeedbackActions class="result-feedback" :disabled="busy" @feedback="feedbackResult(result, $event)" /></article></template></div>
        </section>
        <section v-else-if="isReader" class="reader">
          <div v-if="embedded" class="citation-toolbar platform-page-gutter">
            <PlatformTabs :active-id="citationTab" :label="t('readingView')" variant="segmented" :tabs="[{ id: 'passages', label: t('citedPassages') }, { id: 'source', label: t('source') }]" @select="citationTab = $event" />
            <a class="text-link open-library" :href="libraryLink" target="_blank" rel="noopener noreferrer">{{ t('openLibrary') }}<ArrowUpRight :size="14" /></a>
          </div>
          <div class="reader-toolbar platform-page-gutter"><el-select v-model="version" :aria-label="t('version')"><el-option v-for="item in versions" :key="item.id" :value="item.id" :label="versionOptionLabel(item)" /></el-select><el-tag v-if="currentVersionState === 'failed'" type="danger" effect="light">{{ t('processingFailed') }}</el-tag><el-tag v-else-if="currentVersionState !== 'indexed'" type="info" effect="light">{{ t('processing') }}</el-tag><el-tag v-else-if="version !== selected!.document.current_version_id" type="warning" effect="light">{{ t('oldVersion') }}</el-tag><el-tag v-else size="small" effect="light" :type="selected!.document.state === 'active' ? 'success' : 'info'">{{ stateLabel(selected!.document.state) }}</el-tag><el-popover v-if="!embedded && storedQuality" :width="360" trigger="click">
            <template #reference><el-button text>{{ text('导入质量', 'Import quality') }}</el-button></template>
            <ImportQualityPanel :quality="storedQuality" />
          </el-popover><span v-if="embedded && activePassage" class="citation-location">{{ locationLabel(activePassage.location) }}</span></div>
          <div v-if="currentVersionState === 'failed' && currentVersionError" class="error-banner platform-page-gutter"><el-alert :title="currentVersionError" type="error" show-icon :closable="false" /></div>
          <div class="reader-columns" :class="{ 'connections-view': !embedded && readerTab === 'links' }">
            <section v-show="embedded ? citationTab === 'source' : readerTab !== 'links'" class="original-pane" :aria-label="t('source')"><div class="pane-heading"><h2>{{ t('source') }}</h2><span v-if="location.page || location.kind === 'media'" class="muted">{{ locationLabel(activePassage?.location) }}</span></div><div v-loading="sourceLoading" class="original-scroll"><el-alert v-if="sourceError" :title="sourceError" type="warning" :closable="false" /><SpreadsheetSource v-if="isSpreadsheetSource" :passages="visiblePassages" :active-id="selectedPassage" /><template v-else-if="mediaSource"><video v-if="sourceUrl && mediaSource.kind === 'video'" ref="mediaPlayer" class="media-player" :src="sourceUrl" controls preload="metadata" :aria-label="t('source')" @loadedmetadata="finishMediaLoad" @error="failMediaLoad" /><audio v-else-if="sourceUrl" ref="mediaPlayer" class="media-player" :src="sourceUrl" controls preload="metadata" :aria-label="t('source')" @loadedmetadata="finishMediaLoad" @error="failMediaLoad" /></template><div v-else-if="sourceUrl" class="source-preview"><img :src="sourceUrl" :alt="t('source')" @load="event => { sourceWidth = (event.target as HTMLImageElement).naturalWidth; sourceHeight = (event.target as HTMLImageElement).naturalHeight; }" /><div v-if="location.bbox" class="source-highlight" :style="sourceStyle" /></div><div v-else-if="!sourceLoading" class="text-document"><div v-if="!embedded" class="text-document-title"><FileText :size="20" /><h2>{{ currentVersion?.filename }}</h2></div><article v-for="passage in originalPassages" :id="`source-${passage.id}`" :key="passage.id" class="text-source-passage" :class="{ selected: passage.id === selectedPassage, 'section-heading': isMarkdownSource && /^#{1,6}\s/.test(passage.text) }"><MarkdownView v-if="isMarkdownSource" :content="passage.text" /><p v-else class="reading-text">{{ passage.text }}</p></article><KnowledgeEmptyState v-if="!visiblePassages.length" :description="currentVersionState === 'failed' ? t('processingFailed') : currentVersionState !== 'indexed' ? t('processing') : t('noPassages')" /></div></div></section>
            <section v-show="!embedded || citationTab === 'passages'" class="evidence-pane"><el-tabs v-if="!embedded" v-model="readerTab" class="reader-tabs"><el-tab-pane :label="`${t('passages')} (${visiblePassages.length})`" name="passages" /><el-tab-pane :label="`${t('review')} (${visibleReview.length})`" name="review" /><el-tab-pane :label="t('compare')" name="compare" /><el-tab-pane :label="t('localGraph')" name="links" /></el-tabs>
              <div class="evidence-scroll" :aria-label="embedded ? t('citedPassages') : undefined">
                <CitationExcerpt v-if="embedded" :passages="visiblePassages" :selected-id="selectedPassage" :markdown="isMarkdownSource" :image="passageImage" :frame-location="citationFrameLocation" @source="citationTab = 'source'" /><DocumentLinks v-else-if="readerTab === 'links'" :document-id="selected!.document.id" :document-title="selected!.document.title" :version-id="version" :space-id="space" :editable="canWrite('save-document-relation')" :request="request" @open-document="openDocument" @open="value => showPassageCitation(value.documentId, value.passageId, undefined, value.versionId)" /><template v-else-if="readerTab === 'passages'"><KnowledgeEmptyState v-if="!visiblePassages.length" :description="currentVersionState === 'failed' ? t('processingFailed') : currentVersionState !== 'indexed' ? t('processing') : t('noPassages')" /><article v-for="(passage, index) in visiblePassages.filter(row => row.kind !== 'parent' || row.id === selectedPassage)" :id="`passage-${passage.id}`" :key="passage.id" class="passage" :class="{ highlighted: passage.id === selectedPassage }" :data-selected="passage.id === selectedPassage"><button type="button" class="text-link passage-heading" :aria-pressed="passage.id === selectedPassage" @click="selectPassage(passage.id)"><span class="passage-number">{{ String(index + 1).padStart(2, '0') }}</span>{{ heading(passage.heading_path) || t('passages') }}</button><img v-if="passage.id === selectedPassage && passageImage" class="passage-image" :src="passageImage" :alt="t('source')" /><el-tag v-if="passage.description_state === 'generated'" size="small" effect="light">{{ t('visualDescription') }}</el-tag><StructuredTable v-if="passage.kind === 'table' && passage.structure_json && passage.structure_json !== 'null'" :value="passage.structure_json" /><span v-else class="reading-text">{{ passageDisplayText(passage) }}</span><span class="source-caption">{{ locationLabel(passage.location) }}</span></article></template>
                <DocumentReviewList v-else-if="readerTab === 'review'" :key="`${selected!.document.id}:${version}`" :rows="visibleReview" :passages="selected!.passages" :busy="busy" :readonly="!canWrite('review')" :request="request" @review="(row, state) => run(() => review(row, state))" @source="selectPassage" @error="error = $event" />
                <template v-else><KnowledgeEmptyState v-if="versions.length < 2" :description="t('onlyVersion')" /><template v-else><el-form label-position="top" class="compare-form"><el-form-item :label="t('compareFrom')"><el-select v-model="diffFrom"><el-option v-for="item in versions.filter(row => row.id !== version)" :key="item.id" :value="item.id" :label="`${t('version')} ${item.version_no}`" /></el-select></el-form-item><el-button type="primary" :disabled="!diffFrom" @click="run(compareVersions)">{{ t('compare') }}</el-button><p class="muted">{{ t('compareHint') }}</p></el-form><KnowledgeEmptyState v-if="compared && !differences.length" :description="t('unchanged')" /><article v-for="(difference, index) in differences" :key="index" class="difference"><el-tag :type="difference.kind === 'added' ? 'success' : difference.kind === 'deleted' ? 'danger' : 'info'" size="small">{{ t((difference.kind === 'deleted' ? 'removed' : difference.kind) as EpistemeTextKey) }}</el-tag><p v-if="difference.before" class="reading-text diff-before">− {{ difference.before.text }}</p><p v-if="difference.after" class="reading-text diff-after">+ {{ difference.after.text }}</p></article></template></template>
              </div>
            </section>
          </div>
        </section>
        <section v-else-if="!embedded && view === 'governance'" class="page-body platform-page-gutter"><GovernancePanel ref="governancePanel" :space-id="space" :request="request" @open="(id, passage) => passage ? showPassageCitation(id, passage) : openDocument(id)" @cite="showAnswerCitation" /></section>
        <section v-else-if="!embedded && view === 'terms'" class="page-body platform-page-gutter"><div class="filter-bar"><el-input v-model="termQuery" class="query-input" clearable :placeholder="t('filterTerms')" :aria-label="t('filterTerms')"><template #prefix><Search :size="15" /></template></el-input><span class="catalog-count">{{ visibleTerms.length }} {{ t('records') }}</span></div><div class="episteme-table-surface clickable-rows"><el-table :data="visibleTerms" height="100%" @row-click="openTerm"><el-table-column :label="t('term')" min-width="180"><template #default="{ row }"><button class="text-link" @click.stop="openTerm(row)">{{ row.text }}</button></template></el-table-column><el-table-column :label="t('termKind')" min-width="110"><template #default="{ row }">{{ t(row.target_kind === 'type' ? 'objectType' : row.target_kind === 'property' ? 'attribute' : 'object') }}</template></el-table-column><el-table-column prop="target_class" :label="t('className')" min-width="150" /><el-table-column prop="target_id" :label="t('termTarget')" min-width="160" show-overflow-tooltip /><el-table-column prop="language" :label="t('language')" min-width="90" /><template #empty><KnowledgeEmptyState :description="termQuery ? t('noMatches') : t('emptyTerms')" :hint="termQuery ? t('emptyResultHint') : t('emptyTermsHint')"><el-button v-if="termQuery" @click="termQuery = ''">{{ t('clearFilters') }}</el-button><el-button v-else-if="canWrite('save-term')" type="primary" @click="openTerm()">{{ t('addTerm') }}</el-button></KnowledgeEmptyState></template></el-table></div></section>
        <section v-else-if="!embedded && view === 'objects'" class="page-body platform-page-gutter"><el-form label-position="top" class="object-form" @submit.prevent="objectTarget = selectedObject"><ObjectPicker v-model:class-name="objectClass" v-model:object-id="objectId" @error="error = $event" /><el-button type="primary" native-type="submit" :disabled="!selectedObject">{{ t('lookup') }}</el-button></el-form><div class="scroll-content"><ObjectKnowledge v-if="objectTarget" hide-passages show-facts :space-id="space" :class-name="objectTarget.className" :object-id="objectTarget.objectId" @open="value => showPassageCitation(value.documentId, value.passageId, undefined, value.versionId)" /><ObjectBacklinks v-if="objectTarget" ref="backlinksPanel" :editable="canWrite('review')" :space-id="space" :class-name="objectTarget.className" :object-id="objectTarget.objectId" @open="value => showPassageCitation(value.documentId, value.passageId, undefined, value.versionId)" @review="openLinkReview" @alias="addLinkAlias" /><KnowledgeEmptyState v-else :description="t('chooseObject')" :hint="t('chooseObjectHint')"></KnowledgeEmptyState></div></section>
      </template>
    </section>
    <PagePane v-if="!embedded && inlineCitation && citationOpen" class="knowledge-evidence-pane" :title="t('evidenceDetail')" :view="citationView" paired scrolls-itself :labels="{ close: text('关闭预览', 'Close preview'), expand: text('展开预览', 'Expand preview'), collapse: text('在右侧预览', 'Preview beside conversation'), menu: text('展开导航', 'Open navigation') }" @expand="citationView = 'full'" @collapse="citationView = 'side'" @close="inlineCitation = false; citationOpen = false; answerCitation = undefined" @menu="navOpen = !navOpen">
      <EpistemePage v-if="answerCitation?.kind === 'passage'" :address="answerCitation.href.replace(/^#/, '')" embedded />
      <div v-else v-loading="factLoading" class="knowledge-fact-preview"><el-alert v-if="factError" :title="factError" type="error" show-icon /><el-table v-if="factData" :data="factData.rows" max-height="70vh"><el-table-column v-for="column in factData.columns" :key="column.key" :prop="column.key" :label="column.label || column.key" min-width="140" /></el-table></div>
    </PagePane>
    </div>
    <el-dialog v-if="!embedded" v-model="indexOpen" class="episteme-dialog" align-center :title="text('索引状态', 'Index status')" width="min(460px, 94vw)">
      <div v-loading="indexBusy" class="index-status-body">
        <el-alert v-if="indexError" :title="indexError" type="warning" :closable="false" />
        <template v-if="indexStatus">
          <dl class="index-status-data">
            <dt>{{ text('向量模型', 'Embedding model') }}</dt><dd>{{ indexStatus.model }}</dd>
            <dt>{{ text('已索引 / 可向量化片段', 'Indexed / eligible chunks') }}</dt><dd class="index-status-count">{{ indexStatus.indexed }} / {{ indexStatus.eligible ?? indexStatus.passages }}</dd>
            <template v-if="indexStatus.blockedByPolicy"><dt>{{ text('受策略限制的片段', 'Policy-restricted chunks') }}</dt><dd>{{ indexStatus.blockedByPolicy }}</dd></template>
          </dl>
          <el-alert v-if="indexStatus.blockedByPolicy" type="info" :closable="false" show-icon :title="text('部分片段因标签策略不允许发送给当前模型，仍可使用关键词检索。重建索引不会解除此限制。', 'Label policies prevent sending some chunks to the current model. Keyword search remains available; rebuilding does not change this policy.')" />
          <p v-if="indexStatus.needsRebuild">{{ text('部分段落缺少当前模型的向量索引，检索可能使用关键词。', 'Some passages lack vectors for the current model. Retrieval may use keywords.') }}</p>
        </template>
      </div>
      <template #footer>
        <el-button :disabled="indexBusy" @click="loadIndexStatus()">{{ t('refresh') }}</el-button>
        <el-button v-if="currentSpace?.access_role === 'manager'" :disabled="indexStatus?.eligible === 0" :loading="indexBusy" type="primary" @click="loadIndexStatus(true)">{{ text('重建索引', 'Rebuild index') }}</el-button>
      </template>
    </el-dialog>
    <el-drawer v-if="!embedded" v-model="taskPanelOpen" :title="t('processingTasks')" size="min(440px, 100vw)" class="episteme-tasks" append-to-body>
      <p class="task-intro">{{ spaceTitle }} · {{ t('processingHint') }}</p>
      <el-alert v-if="taskError" :title="taskError" type="warning" :closable="false" show-icon />
      <KnowledgeEmptyState v-else-if="!ingestionTasks.length" :description="t('noProcessingTasks')" :hint="t('noProcessingTasksHint')" />
      <div class="task-list" aria-live="polite">
        <article v-for="task in ingestionTasks" :key="task.id" class="task-item">
          <div class="task-heading"><FileText :size="16" /><strong>{{ task.title || task.filename }}</strong></div>
          <div class="task-status"><el-tag :type="task.state === 'completed' ? 'success' : ['failed', 'cancelled'].includes(task.state) ? 'danger' : 'info'" effect="light" size="small">{{ taskStage(task) }}</el-tag><span v-if="!['completed', 'failed', 'cancelled'].includes(task.state)">{{ taskProgress(task).completed }} / {{ taskProgress(task).total }}</span></div>
          <el-progress v-if="!['completed', 'failed', 'cancelled'].includes(task.state)" :percentage="taskProgress(task).percentage" :indeterminate="!taskProgress(task).completed" :stroke-width="4" :show-text="false" />
          <ol v-if="!['completed', 'failed', 'cancelled'].includes(task.state)" class="task-stages">
            <li v-for="(stage, index) in processingStages" :key="stage" :class="taskStepState(task, index)" :aria-current="taskStepState(task, index) === 'current' ? 'step' : undefined"><span class="task-stage-dot" />{{ t(stage) }}</li>
          </ol>
          <p v-if="task.state === 'completed' && ['failed', 'restricted'].includes(task.enhancementState)" class="task-error">
            {{ text('文档可以检索。本体增强待重试。', 'The document is searchable. Ontology enrichment needs a retry.') }}
          </p>
          <p v-if="task.error" class="task-error">{{ task.error }}</p>
          <el-button v-if="task.documentId" text type="primary" @click="taskPanelOpen = false; openDocument(task.documentId)">{{ t('open') }}<ChevronRight :size="14" /></el-button>
        </article>
      </div>
    </el-drawer>
    <el-drawer v-if="!embedded && !inlineCitation" v-model="citationOpen" class="episteme-overlay" :title="t('evidenceDetail')" size="min(860px, 100vw)" destroy-on-close @closed="answerCitation = undefined">
      <EpistemePage v-if="answerCitation?.kind === 'passage'" :address="answerCitation.href.replace(/^#/, '')" embedded />
      <div v-else v-loading="factLoading">
        <el-alert v-if="factError" :title="factError" type="error" show-icon />
        <el-table v-if="factData" :data="factData.rows" border max-height="70vh">
          <el-table-column v-for="column in factData.columns" :key="column.key" :prop="column.key" :label="column.label || column.key" min-width="140" />
        <template #empty><KnowledgeEmptyState :description="t('noRecords')" /></template></el-table>
      </div>
    </el-drawer>
    <el-dialog v-model="agentScopeOpen" :title="text('智能体知识范围', 'Agent knowledge scope')" width="560px" class="episteme-dialog" :close-on-click-modal="false">
      <el-form label-position="top" class="dialog-stack">
        <el-form-item :label="text('选择智能体', 'Select an agent')"><el-select v-model="agentScopeId" :aria-label="text('选择智能体', 'Select an agent')" filterable @change="selectAgentScope"><el-option v-for="agent in agentOptions" :key="agent.id" :value="agent.id" :label="agent.name" /></el-select></el-form-item>
        <el-form-item :label="text('知识范围', 'Knowledge scope')"><el-select v-model="agentScopeIds" multiple filterable :aria-label="text('知识范围', 'Knowledge scope')"><el-option v-for="item in spaces" :key="item.id" :value="item.id" :label="item.title" /></el-select></el-form-item>
        <p class="form-hint">{{ text('仅列出你可编辑的智能体。保存将替换其知识范围；留空表示使用执行用户可读的全部知识空间。', 'Only editable agents are listed. Saving replaces their knowledge scope; an empty selection uses all spaces readable by the executing user.') }}</p>
      </el-form>
      <template #footer><el-button @click="agentScopeOpen = false">{{ t('cancel') }}</el-button><el-button type="primary" :disabled="!agentScopeId" :loading="busy" @click="saveAgentScope">{{ t('save') }}</el-button></template>
    </el-dialog>
    <el-dialog v-model="moveOpen" :title="text('移动到知识空间', 'Move to knowledge space')" width="480px" class="episteme-dialog" :close-on-click-modal="false">
      <div class="dialog-stack">
        <p class="form-hint">{{ text('移动后，文档及其版本、段落将继承目标知识空间的访问权限。', 'The document, versions and passages will inherit the destination access.') }}</p>
        <el-select v-model="moveTarget" :aria-label="text('目标知识空间', 'Destination knowledge space')"><el-option v-for="item in writableSpaces.filter(item => item.id !== selected?.document.space_id)" :key="item.id" :value="item.id" :label="item.title" /></el-select>
      </div>
      <template #footer><el-button @click="moveOpen = false">{{ t('cancel') }}</el-button><el-button type="primary" :loading="busy" :disabled="!moveTarget" @click="moveSelectedDocument">{{ t('save') }}</el-button></template>
    </el-dialog>
    <el-dialog v-if="!embedded" :model-value="!!linkReview" :title="t('reviewLink')" width="560px" :close-on-click-modal="false" :close-on-press-escape="!busy" :show-close="!busy" :before-close="beforeDialogClose" class="episteme-overlay" @close="linkReview = undefined">
      <div v-if="linkReview" class="dialog-stack">
        <el-alert :title="t('linkScopeHint')" type="info" :closable="false" />
        <KnowledgeEvidence :link="linkReview" expanded @open="value => showPassageCitation(value.documentId, value.passageId, undefined, value.versionId)" />
        <el-alert v-if="error" :title="error" type="error" :closable="false" />
        <el-form label-position="top" :disabled="busy" class="dialog-stack"><ObjectPicker v-model:class-name="linkClass" v-model:object-id="linkObject" v-model:property-name="linkProperty" show-property @error="error = $event" /></el-form>
      </div>
      <template #footer><el-button :disabled="busy" @click="discardDialog">{{ t('cancel') }}</el-button><el-button :disabled="busy" @click="run(() => saveLinkReview('rejected'))">{{ t('reject') }}</el-button><el-button type="primary" :loading="busy" :disabled="!linkClass || !linkObject" @click="run(() => saveLinkReview('confirmed'))">{{ t('confirmed') }}</el-button></template>
    </el-dialog>
    <el-dialog v-if="!embedded" v-model="recycleOpen" :title="text('文档回收站', 'Document recycle bin')" width="760px" align-center class="episteme-dialog episteme-overlay document-recycle-dialog" :close-on-click-modal="false">
      <div class="dialog-stack">
        <el-alert :title="text('恢复后文档保持草稿或下线状态，检查后再发布。', 'Restored documents stay in draft or offline until reviewed and published.')" type="info" :closable="false" />
        <el-alert v-if="recycleError" :title="recycleError" type="error" :closable="false" />
        <el-table v-loading="recycleLoading" :data="recycleRows" :empty-text="text('回收站为空', 'The recycle bin is empty')">
          <el-table-column prop="title" :label="t('title')" min-width="180" />
          <el-table-column :label="text('删除时间', 'Deleted at')" min-width="150"><template #default="{ row }">{{ row.deleted_at ? new Date(row.deleted_at).toLocaleString() : '—' }}</template></el-table-column>
          <el-table-column width="116" fixed="right"><template #default="{ row }"><el-button text type="primary" :icon="RotateCcw" :disabled="busy" @click="restoreDocument(row)">{{ text('恢复', 'Restore') }}</el-button></template></el-table-column>
        </el-table>
      </div>
      <template #footer><el-button :disabled="recycleLoading || busy" @click="loadRecycleBin">{{ t('refresh') }}</el-button><el-button @click="recycleOpen = false">{{ text('关闭', 'Close') }}</el-button></template>
    </el-dialog>
    <el-dialog v-if="!embedded" :model-value="!!deletionTarget" :title="text('删除文档', 'Delete document')" width="560px" align-center class="episteme-dialog episteme-overlay document-delete-dialog" :close-on-click-modal="false" :close-on-press-escape="!busy" :show-close="!busy" @close="deletionTarget = undefined">
      <div v-loading="deletionLoading" class="dialog-stack">
        <p class="deletion-title">{{ deletionTarget?.title }}</p>
        <el-alert :title="text('文档将移入回收站，不再用于检索和智能体问答。历史引用会标记来源已删除，可恢复文档后查看。', 'The document will move to the recycle bin and leave retrieval and agent answers. Historical citations will mark the deleted source; restore the document to view it.')" type="warning" :closable="false" />
        <el-alert v-if="deletionError" :title="deletionError" type="error" :closable="false" />
        <template v-if="deletionPreview">
          <div class="deletion-references"><span>{{ text('当前可见关联', 'Visible references') }}</span><span>{{ text('问答', 'Questions') }} {{ deletionPreview.references.qa }}</span><span>{{ text('知识文章', 'Articles') }} {{ deletionPreview.references.article }}</span><span>{{ text('提案', 'Proposals') }} {{ deletionPreview.references.proposal }}</span><span>{{ text('场景范围', 'Scenario scopes') }} {{ deletionPreview.references.scenario }}</span><span>{{ text('已采纳事实', 'Adopted facts') }} {{ deletionPreview.references.adopted }}</span></div>
          <p class="form-hint">{{ text('已采纳的业务事实保留，需在知识治理中单独检查。', 'Adopted business facts are retained and should be reviewed separately in knowledge governance.') }}</p>
          <el-alert v-if="deletionPreview.pending_tasks" :title="text('文档仍有处理任务，请等待任务结束或取消后重试。', 'Processing is still running. Wait for completion or cancel the task before deleting.')" type="error" :closable="false" />
        </template>
      </div>
      <template #footer><el-button :disabled="busy" autofocus @click="deletionTarget = undefined">{{ t('cancel') }}</el-button><el-button type="danger" :icon="Trash2" :loading="busy" :disabled="deletionLoading || !deletionPreview || !!deletionPreview.pending_tasks" @click="deleteDocument">{{ text('移入回收站', 'Move to recycle bin') }}</el-button></template>
    </el-dialog>
    <el-dialog v-if="!embedded" :model-value="!!dialog" :title="dialog === 'space' ? (editingSpace ? text('知识空间权限与范围', 'Knowledge space access and scope') : text('新建知识空间', 'New knowledge space')) : dialog === 'upload' ? reprocessVersion ? text('重新分段', 'Reprocess chunks') : t(uploadTarget ? 'newVersion' : 'upload') : dialog === 'metadata' ? t('edit') : t(editingTermId ? 'editTerm' : 'addTerm')" width="640px" align-center class="episteme-dialog episteme-overlay" :close-on-click-modal="false" :close-on-press-escape="!busy" :show-close="!busy" :before-close="beforeDialogClose" destroy-on-close>
      <el-alert v-if="dialogError" :title="dialogError" type="error" :closable="false" class="dialog-error" />
      <el-form label-position="top" :disabled="busy" class="dialog-stack" @submit.prevent="run(saveDialog)">
        <KnowledgeSpaceFields v-if="dialog === 'space'" v-model="spaceDraft" :request="request" :existing="!!editingSpace" />
        <template v-else-if="dialog === 'upload'"><el-form-item v-if="!reprocessVersion" :label="t('files')" required><label class="file-drop" :class="{ dragging }" @dragover.prevent="dragging = true" @dragleave.prevent="dragging = false" @drop.prevent="drop"><input type="file" :multiple="!uploadTarget" :accept="uploadAccept" :disabled="busy" @change="pick" /><Upload :size="24" /><strong>{{ t('dropFiles') }}</strong><span>{{ uploadFormats }}</span><small>{{ t('fileLimits') }}</small></label>
          <div v-if="mediaSupportFailed" class="muted">{{ t('mediaSupportUnavailable') }}</div>
          <div v-else-if="mediaSupport" class="muted">
            <div v-if="!mediaSupport.audio">{{ t('audioModelRequired') }}</div>
            <div v-if="!mediaSupport.video">{{ t('videoModelRequired') }}</div>
            <div v-else-if="!mediaSupport.audio">{{ t('videoAudioModelRequired') }}</div>
          </div><ul v-if="files.length" class="file-list"><li v-for="(file, index) in files" :key="`${file.name}-${file.size}`"><FileText :size="16" /><span>{{ file.name }}</span><small>{{ (file.size / 1024).toFixed(1) }} KB</small><el-button text :aria-label="`${t('removeFile')} ${file.name}`" @click="files.splice(index, 1)"><X :size="14" /></el-button></li></ul></el-form-item><DocumentFields v-if="!reprocessVersion" v-model="metadata" upload /><KnowledgeDisclosure :title="text('切片设置', 'Chunk settings')"><ChunkSettings v-model="chunking" /></KnowledgeDisclosure>
          <p v-if="files.some(file => knowledgeMediaFormat(file.name)) || reprocessVersion && mediaSource" class="muted">{{ t('mediaBackgroundOnly') }}</p>
          <el-button v-else :disabled="!files.length && !reprocessVersion" :loading="previewLoading" @click="previewImport">
            {{ text('预览切片', 'Preview chunks') }}
          </el-button>
          <el-alert v-if="previewError" :title="previewError" type="warning" :closable="false" />
          <el-select v-if="preview.length > 1" v-model="previewFile" :aria-label="t('files')">
            <el-option v-for="(item, index) in preview" :key="index" :value="index" :label="item.filename" />
          </el-select>
          <ImportQualityPanel
v-if="uploadQuality" :quality="uploadQuality.quality" :passages="uploadQuality.passages"
            :truncated="uploadQuality.truncated" :corrections="chunking.corrections" :editable="preview.length === 1" @correction="setCorrection" />
          <el-form-item><el-switch v-model="activate" :active-text="t('publishAfter')" /><p class="form-hint">{{ t('draftHint') }}</p></el-form-item></template>
        <template v-else-if="dialog === 'metadata'"><el-alert v-if="metadataDocument && documentDeadlines(metadataDocument).length" class="metadata-deadline-hint" :title="t('reviewDates')" :description="t('reviewReminderHint')" type="warning" show-icon :closable="false" /><DocumentFields v-model="metadata" /></template>
        <template v-else-if="dialog === 'term'"><el-form-item :label="t('term')" required><el-input v-model="term.text" maxlength="200" /></el-form-item><div class="form-grid"><el-form-item :label="t('termKind')"><el-select v-model="term.target_kind" @change="term.target_id = ''"><el-option :label="t('object')" value="object" /><el-option :label="t('objectType')" value="type" /><el-option :label="t('attribute')" value="property" /></el-select></el-form-item><el-form-item :label="t('language')"><el-select v-model="term.language" filterable allow-create><el-option label="中文" value="zh" /><el-option label="English" value="en" /></el-select></el-form-item></div><ObjectPicker v-model:class-name="term.target_class" v-model:object-id="term.target_id" v-model:property-name="term.target_id" :require-object="term.target_kind === 'object'" :show-property="term.target_kind === 'property'" :require-property="term.target_kind === 'property'" @error="error = $event" /></template>
      </el-form>
      <template #footer><div class="knowledge-dialog-footer"><el-button v-if="dialog === 'space' && editingSpace?.can_delete" class="space-delete" type="danger" plain :icon="Trash2" :disabled="busy" @click="deleteSpace">{{ text('删除知识空间', 'Delete knowledge space') }}</el-button><span v-else-if="dialog === 'space' && editingSpace?.can_delete === false" class="space-protected">{{ text('默认“我的知识空间”不能删除', 'The default personal knowledge space cannot be deleted') }}</span><div class="knowledge-dialog-actions"><el-button :disabled="busy" @click="discardDialog">{{ t('cancel') }}</el-button><el-button type="primary" :loading="busy" :disabled="dialog === 'upload' && !files.length && !reprocessVersion" @click="run(saveDialog)">{{ busy && dialog === 'upload' ? t('uploadingFile') : reprocessVersion && dialog === 'upload' ? text('创建新版本', 'Create new version') : t(dialog === 'upload' ? 'upload' : 'save') }}</el-button></div></div></template>
    </el-dialog>
  </div></main>
  <el-dialog :model-value="!!editingDocument" :show-close="false" :close-on-click-modal="false" :close-on-press-escape="false" :before-close="closeDocumentEditor" destroy-on-close class="knowledge-editor-dialog" :title="text('在线编辑', 'Online editing')">
    <KnowledgeDocumentEditor v-if="editingDocument" ref="documentEditor" :key="`${editingDocument.id}:${editingDocument.versionId}`" :document-id="editingDocument.id" :version-id="editingDocument.versionId" :api="api" :headers="headers" @close="closeDocumentEditor()" @saved="savedDocumentEdit" />
  </el-dialog>
</template>

<style scoped>
.deletion-title { margin: 0; font-weight: var(--font-medium); overflow-wrap: anywhere; }
.deletion-references { display: flex; flex-wrap: wrap; gap: var(--spacing-sm) var(--spacing-lg); font-size: var(--text-sm); }

.knowledge-dialog-footer { width: 100%; display: flex; align-items: center; justify-content: space-between; gap: var(--spacing-md); flex-wrap: wrap; }
.knowledge-dialog-actions { margin-inline-start: auto; display: flex; gap: var(--spacing-sm); }
.knowledge-dialog-actions :deep(.el-button + .el-button) { margin-inline-start: 0; }
.space-protected { max-width: 100%; color: var(--el-text-color-secondary); font-size: var(--text-xs); text-align: start; }

.knowledge-home-error { position: absolute; inset: 58px var(--spacing-xl) auto; z-index: 3; width: auto; }
.knowledge-stage { display: flex; flex: 1; min-width: 0; min-height: 0; position: relative; container-type: size; background: var(--el-bg-color); }
.knowledge-stage.is-embedded { display: contents; }
.knowledge-workspace-heading { display: flex; flex-shrink: 0; align-items: center; border-bottom: 1px solid var(--el-border-color-lighter); min-width: 0; }
.knowledge-workspace-heading :deep(.platform-page-header) { flex: 1; min-width: 0; border-bottom: 0; }
.knowledge-workspace-heading :deep(.page-description) { display: none; }
.workspace-window-controls { display: flex; align-items: center; gap: var(--spacing-xs); padding-inline: var(--spacing-sm); flex-shrink: 0; }
.workspace-window-controls > button, .knowledge-nav-toggle { display: inline-flex; align-items: center; justify-content: center; width: 28px; height: 28px; border: 0; border-radius: var(--radius-sm); color: var(--el-text-color-secondary); background: transparent; cursor: pointer; }
.workspace-window-controls > button:hover, .knowledge-nav-toggle:hover { background: var(--el-fill-color-light); color: var(--el-text-color-primary); }
.workspace-window-controls > button:focus-visible, .knowledge-nav-toggle:focus-visible { outline: 2px solid var(--el-color-primary); outline-offset: -2px; }
.knowledge-evidence-pane :deep(.pane-body > .episteme-frame) { flex: 1; min-height: 0; }
.knowledge-fact-preview { padding: var(--spacing-lg); overflow: auto; }
.knowledge-nav-toggle, .knowledge-nav-scrim { display: none; }
@container (max-width: 760px) {
  .episteme > .knowledge-nav { display: none; }
  .episteme > .knowledge-nav.nav-open { display: flex; position: absolute; inset: 0 auto 0 0; z-index: 22; width: min(280px, 85%); box-shadow: var(--el-box-shadow); }
  .knowledge-nav-scrim { display: block; position: absolute; inset: 0; z-index: 21; border: 0; background: var(--el-overlay-color-lighter); }
  .knowledge-nav-toggle { display: flex; position: absolute; inset: 14px auto auto 8px; z-index: 2; }
  .knowledge-stage :deep(.knowledge-conversation:not(.floating) .conversation-heading) { padding-inline-start: 44px; }
  .knowledge-workspace-heading { padding-inline-start: 32px; }
}
.episteme-frame { position: relative; height: 100%; min-height: 0; container-type: inline-size; overflow: hidden; }
.episteme { display: flex; height: 100%; min-height: 0; overflow: hidden; color: var(--el-text-color-primary); background: transparent; }
.passage-image { display: block; max-width: 100%; max-height: 320px; object-fit: contain; margin-block: var(--spacing-sm); }
.citation-toolbar { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: var(--spacing-sm); padding-block: var(--spacing-md); border-bottom: 1px solid var(--el-border-color); }
.open-library { display: inline-flex; align-items: center; gap: var(--spacing-xs); font-size: var(--text-sm); color: var(--el-text-color-secondary); text-decoration: none; }
.open-library:hover { color: var(--el-color-primary); }
.citation-reader .reader-columns { display: flex; overflow: hidden; }
.citation-reader .original-pane, .citation-reader .evidence-pane { flex: 1; min-height: 0; max-height: none; border: 0; }
.citation-reader .reader-toolbar { padding-block: var(--spacing-xs) var(--spacing-md); border-bottom-color: var(--el-border-color-lighter); }
.citation-reader .reader-toolbar .el-select { width: 110px; min-width: 0; }
.citation-location { color: var(--el-text-color-secondary); font-size: var(--text-caption); margin-inline-start: auto; }
.citation-reader .citation-toolbar { padding-block: var(--spacing-md) var(--spacing-xs); border-bottom: 0; }
.citation-reader .pane-heading { display: none; }
.citation-reader .original-scroll { background: var(--el-bg-color); padding: var(--spacing-lg) var(--page-gutter); }
.citation-reader .text-document { padding: 0; border: 0; }
.workspace { container-type: inline-size; display: flex; flex: 1; flex-direction: column; min-width: 0; min-height: 0; }
.task-intro { margin: 0 0 var(--spacing-lg); color: var(--el-text-color-secondary); font-size: var(--text-sm); line-height: var(--leading-base); }
.task-list { display: flex; flex-direction: column; gap: 12px; }
.task-item { display: flex; flex-direction: column; gap: 12px; padding: 16px; border: 1px solid var(--el-border-color-lighter); border-radius: 10px; background: var(--el-bg-color); }
.task-stages { list-style: none; margin: 0; padding: 0; display: grid; grid-template-columns: 1fr 1fr; gap: 8px 12px; }
.task-stages li { display: flex; align-items: center; gap: 6px; font-size: 12px; line-height: 1.5; color: var(--el-text-color-placeholder); }
.task-stage-dot { width: 6px; height: 6px; border-radius: 50%; background: var(--el-border-color); flex-shrink: 0; }
.task-stages .current { color: var(--el-color-primary); }
.task-stages .current .task-stage-dot { background: var(--el-color-primary); box-shadow: 0 0 0 3px var(--el-color-primary-light-9); }
.task-stages .done { color: var(--el-text-color-regular); }
.task-stages .done .task-stage-dot { background: var(--el-color-success); }
.task-heading { display: flex; align-items: flex-start; gap: var(--spacing-sm); }
.task-heading svg { flex-shrink: 0; margin-top: 2px; color: var(--el-text-color-secondary); }
.task-heading strong { font-size: var(--text-sm); font-weight: var(--font-medium); overflow-wrap: anywhere; }
.task-status { display: flex; align-items: center; justify-content: space-between; gap: var(--spacing-sm); color: var(--el-text-color-secondary); font-size: var(--text-xs); }
.task-item > .el-button { align-self: flex-start; margin-left: -12px; }
.task-error { margin: 0; color: var(--el-color-danger-text, var(--el-color-danger)); font-size: var(--text-sm); overflow-wrap: anywhere; }
:global(.episteme-tasks) { max-width: 100vw; }
:global(.episteme-tasks .el-drawer__body) { overflow-y: auto; padding: 20px; }
:global(.episteme-tasks .el-alert) { margin-bottom: 16px; }
:global(.episteme-tasks .el-drawer__header) { margin-bottom: 0; padding: 20px; border-bottom: 1px solid var(--el-border-color-lighter); }
.page-body { display: flex; flex: 1; flex-direction: column; gap: var(--manager-content-gap, var(--spacing-lg)); min-height: 0; padding-block: var(--manager-content-gap, var(--spacing-lg)) var(--page-content-gap); }
.deadline-reminder { flex-shrink: 0; }
.deadline-reminder p { margin: var(--spacing-xs) 0; line-height: var(--leading-base); }
.error-banner { padding-top: 12px; }
.filter-bar { display: flex; align-items: center; gap: var(--manager-control-gap, var(--spacing-sm)); flex-wrap: wrap; flex-shrink: 0; min-height: var(--control-height-lg); }
.filter-bar .el-select { width: 148px; }
.query-input { max-width: 260px; min-width: 180px; }
.clickable-rows :deep(.el-table__row) { cursor: pointer; }
.catalog-count { color: var(--el-text-color-secondary); font-size: var(--text-sm); white-space: nowrap; }
.table-footer { display: flex; justify-content: space-between; align-items: center; min-height: 28px; color: var(--el-text-color-secondary); font-size: var(--text-sm); }
.document-state { display: flex; align-items: flex-start; flex-direction: column; gap: var(--spacing-xs); }
.document-processing { display: inline-flex; align-items: center; gap: 2px; border: 0; padding: 0; background: transparent; color: var(--el-text-color-secondary); font: inherit; font-size: var(--text-xs); cursor: pointer; }
.document-processing.failed { color: var(--el-color-danger); }
.document-processing:hover { color: var(--el-color-primary); }
.document-processing:focus-visible { outline: 2px solid var(--el-color-primary); outline-offset: 2px; }
.document-cell { display: flex; gap: var(--manager-control-gap, var(--spacing-sm)); align-items: center; }
.document-cell > svg { color: var(--el-text-color-secondary); flex-shrink: 0; }
.text-link { border: 0; padding: 0; background: none; color: var(--el-color-primary); cursor: pointer; font: inherit; text-align: left; }
.document-title { min-width: 0; color: var(--el-text-color-primary); font-weight: var(--font-semibold); max-width: 100%; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.text-link:hover { color: var(--el-color-primary); text-decoration: underline; }
.text-link:focus-visible, .passage:focus-visible { outline: 2px solid var(--el-color-primary); outline-offset: 3px; }
.muted, .source-caption, .result-count { color: var(--el-text-color-secondary); font-size: var(--text-sm); }
.search-form { flex-shrink: 0; }
.search-line { display: flex; gap: var(--spacing-sm); }
.search-line > .el-button + .el-button { margin-left: 0; }
.search-line > .el-input { max-width: 720px; }
.search-filters { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 180px), 1fr)); gap: var(--manager-module-gap, var(--spacing-lg)); padding: var(--manager-module-padding, var(--spacing-lg)); margin-top: var(--manager-content-gap, var(--spacing-lg)); max-height: 36vh; overflow: auto; border: 1px solid var(--el-border-color); border-radius: var(--radius-md); }
.search-retrieval-settings { grid-column: 1 / -1; padding-bottom: var(--spacing-sm); border-bottom: 1px solid var(--el-border-color-lighter); }
.search-retrieval-settings > summary { cursor: pointer; color: var(--el-text-color-primary); font-weight: var(--font-medium); }
.search-retrieval-settings[open] > summary { margin-bottom: var(--spacing-md); }
.index-status-body { min-height: 64px; overflow-wrap: anywhere; }
.index-status-data { display: grid; grid-template-columns: minmax(0, auto) minmax(0, 1fr); gap: var(--spacing-sm) var(--spacing-lg); margin: 0; }
.index-status-data dt { color: var(--el-text-color-secondary); }
.index-status-data dd { margin: 0; }
.index-status-count { font-variant-numeric: tabular-nums; }
.search-filters :deep(.el-form-item) { margin: 0; }
.search-filters :deep(.el-date-editor), .search-filters .el-select { width: 100%; }
.scroll-content { flex: 1; min-height: 0; overflow: auto; }
.scroll-content:has(> .knowledge-empty:only-child) { display: flex; }
.scroll-content > .knowledge-empty:only-child { flex: 1; }
.search-results { border-top: 1px solid var(--el-border-color-lighter); }
.search-result { padding: var(--manager-module-padding, var(--spacing-lg)) 0; border-bottom: 1px solid var(--el-border-color-lighter); }
.result-feedback { margin-top: var(--spacing-sm); }
.result-title { display: inline-flex; gap: 8px; align-items: center; font-weight: 500; max-width: 100%; overflow-wrap: anywhere; }
.result-title svg { flex-shrink: 0; }
.reading-text { display: block; white-space: pre-wrap; overflow-wrap: anywhere; font-size: var(--text-reading, 15px); line-height: var(--leading-reading, 26px); }
.source-caption { display: flex; flex-wrap: wrap; gap: var(--manager-control-gap, var(--spacing-sm)); line-height: var(--leading-sm); }
.reader { display: flex; flex: 1; min-height: 0; flex-direction: column; }
.reader-toolbar { display: flex; align-items: center; gap: var(--manager-control-gap, var(--spacing-sm)); flex-wrap: wrap; padding-block: var(--manager-content-gap, var(--spacing-lg)); border-bottom: 1px solid var(--el-border-color); }
.reader-toolbar .el-select { width: 300px; max-width: 100%; }
.reader-columns { display: grid; grid-template-columns: minmax(0, 1fr) minmax(280px, 42%); flex: 1; min-height: 0; }
.original-pane, .evidence-pane { display: flex; flex-direction: column; min-height: 0; min-width: 0; }
.reader-columns.connections-view { grid-template-columns: minmax(0, 1fr); }
.original-pane { border-right: 1px solid var(--el-border-color); }
.pane-heading { display: flex; align-items: center; justify-content: space-between; padding: var(--manager-content-gap, var(--spacing-lg)) var(--page-gutter); min-height: 20px; }
.pane-heading h2, .text-document-title h2 { font-size: var(--text-sm); font-weight: 500; margin: 0; }
.original-scroll { flex: 1; min-height: 0; overflow: auto; background: var(--el-bg-color); padding: var(--manager-module-padding, var(--spacing-lg)); }
.source-preview { position: relative; max-width: 1000px; margin: auto; }
.source-preview img { display: block; width: 100%; }
.source-highlight { position: absolute; background: color-mix(in srgb, var(--el-color-warning) 22%, transparent); border: 2px solid var(--el-color-warning); pointer-events: none; box-sizing: border-box; }
.text-document { padding: clamp(16px, 3vw, 36px); }
.text-document-title { display: flex; align-items: center; gap: 10px; padding-bottom: 20px; border-bottom: 1px solid var(--el-border-color-lighter); overflow-wrap: anywhere; }
.text-source-passage { padding: 5px 12px; border-left: 2px solid transparent; }
.text-source-passage + .text-source-passage.section-heading { padding-top: 18px; }
.text-source-passage :deep(.markdown-view) { --ms-leading-body: 1.65; }
.text-source-passage :deep(.markdown-view :is(p, h1, h2, h3, h4, h5, h6, ul, ol, blockquote)) { margin-block: 0; }
.text-source-passage :deep(.markdown-view .list-item) { margin-block: 3px; }
.text-source-passage :deep(.markdown-view blockquote) { margin-inline: 0; padding-inline-start: 12px; }
.text-source-passage.selected { border-left-color: var(--el-color-primary); background: var(--el-color-primary-light-9); }
.reader-tabs { padding-inline: 16px; }
.reader-tabs :deep(.el-tabs__header) { margin-bottom: 0; }
.reader-tabs :deep(.el-tabs__item) { font-size: var(--text-sm); }
.evidence-scroll { flex: 1; overflow: auto; min-height: 0; }
.evidence-scroll:has(> .review-list) { display: flex; overflow: hidden; }
.passage { display: block; width: 100%; text-align: left; background: transparent; border: 0; border-bottom: 1px solid var(--el-border-color-lighter); border-left: 3px solid transparent; padding: var(--manager-module-padding, var(--spacing-lg)); font: inherit; color: inherit; }
.passage.highlighted { background: var(--el-color-primary-light-9); border-left-color: var(--el-color-primary); }
.passage-heading { display: flex; color: var(--el-text-color-primary); gap: 8px; font-size: var(--text-sm); font-weight: 500; margin-bottom: 10px; }
.passage-number { color: var(--el-text-color-secondary); font-variant-numeric: tabular-nums; }
.passage .source-caption { margin-top: 12px; }
.difference, .compare-form { padding: var(--manager-module-padding, var(--spacing-lg)); border-bottom: 1px solid var(--el-border-color-lighter); }
.diff-before { padding: 8px; background: var(--el-color-danger-light-9); }
.diff-after { padding: 8px; background: var(--el-color-success-light-9); }
.object-form { display: flex; align-items: flex-end; gap: var(--manager-control-gap, var(--spacing-sm)); flex-wrap: wrap; border-bottom: 1px solid var(--el-border-color); padding-bottom: var(--manager-content-gap, var(--spacing-lg)); }
.object-form :deep(.el-form-item) { margin-bottom: 0; flex: 1; min-width: 180px; max-width: 320px; }
.object-form :deep(.el-select) { min-width: 0; }
.object-form .el-button { margin-bottom: 1px; }
.form-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: var(--manager-module-gap, var(--spacing-lg)); }
.file-drop { display: flex; position: relative; flex-direction: column; align-items: center; justify-content: center; width: 100%; padding: 20px 12px; box-sizing: border-box; border: 1px dashed var(--el-border-color-dark); border-radius: 8px; background: var(--el-fill-color-lighter); line-height: 24px; cursor: pointer; text-align: center; }
.file-drop input { position: absolute; inset: 0; width: 100%; height: 100%; opacity: 0; cursor: pointer; }
.file-drop:hover, .file-drop.dragging, .file-drop:focus-within { border-color: var(--el-color-primary); background: var(--el-color-primary-light-9); }
.file-drop svg { color: var(--el-text-color-secondary); margin-bottom: 8px; }
.file-drop strong { font-weight: 500; }
.file-drop span, .file-drop small, .form-hint { color: var(--el-text-color-secondary); font-size: var(--text-sm); }
.file-list { list-style: none; width: 100%; padding: 0; margin: 8px 0 0; }
.file-list li { display: flex; align-items: center; gap: 8px; border-bottom: 1px solid var(--el-border-color-lighter); }
.file-list li > span { flex: 1; overflow-wrap: anywhere; }
.file-list small { white-space: nowrap; color: var(--el-text-color-secondary); }
.form-hint { width: 100%; margin: 4px 0 0; line-height: 20px; }
.dialog-stack { display: flex; flex-direction: column; gap: var(--spacing-lg); min-width: 0; }
.dialog-stack > .form-hint { margin: 0; }
.dialog-stack :deep(.el-form-item) { margin-bottom: 0; }

.dialog-error { margin-bottom: 16px; }
:global(.episteme-dialog) { max-width: calc(100vw - 32px); }
:global(.episteme-dialog .el-dialog__body) { max-height: min(68vh, calc(100dvh - 180px)); overflow-y: auto; }
:global(.episteme-dialog .el-select) { width: 100%; }
@container (max-width: 820px) { .reader-columns { grid-template-columns: minmax(0, 1fr); overflow: auto; } .original-pane { min-height: 360px; max-height: 55vh; border-right: 0; border-bottom: 1px solid var(--el-border-color); } .evidence-pane { min-height: 360px; } }
@container (max-width: 600px) { .citation-reader .episteme { flex-direction: column; } .workspace { width: 100%; } .query-input { max-width: none; width: 100%; } .filter-bar .el-select { flex: 1; width: 120px; } .filter-bar .el-checkbox { flex-basis: 100%; } .search-line { flex-wrap: wrap; } .search-line > .el-input { flex-basis: 100%; } }
@container (max-width: 600px) { .object-form :deep(.el-form-item) { max-width: none; flex-basis: 100%; min-width: 0; } .object-form > .el-button { width: 100%; } }
@media (max-width: 600px) { .form-grid { grid-template-columns: 1fr; gap: var(--spacing-md); } }
.media-player { display: block; width: 100%; max-height: 65vh; }
</style>


<style>
.el-dialog.knowledge-editor-dialog {
  --knowledge-editor-gap: 24px;
  display: flex;
  flex-direction: column;
  width: calc(100% - var(--knowledge-editor-gap) * 2);
  min-width: 0;
  max-width: none;
  height: calc(100dvh - var(--knowledge-editor-gap) * 2);
  margin: var(--knowledge-editor-gap) auto;
  overflow: hidden;
}
.knowledge-editor-dialog .el-dialog__header { display: none; }
.knowledge-editor-dialog .el-dialog__body {
  flex: 1;
  min-height: 0;
  padding: var(--spacing-lg) !important;
  overflow: hidden;
}
@media (max-width: 600px) {
  .el-dialog.knowledge-editor-dialog { --knowledge-editor-gap: 8px; }
  .knowledge-editor-dialog .el-dialog__body { padding: var(--spacing-md) !important; }
}
.media-player { display: block; width: 100%; max-height: 65vh; }
</style>
