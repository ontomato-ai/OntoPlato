<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import { useI18n } from "vue-i18n";
import { getToken, getApiKey, getUserInfo } from "@ontomato/platform-auth";
import { AppMenu, PlatformPageHeader, confirmDanger, useUnsavedChanges, type PlatformPageAction } from "@ontomato/platform-shell";
import { randomId } from "@ontomato/contracts/random-id";
import { readRuntimeConfig } from "@ontomato/platform-web";
import { ElMessage } from "element-plus";
import { BookOpen, Files, Search, Tags, Network, Upload, RefreshCw, Download, Pencil, Plus, X, FileText, ArrowUpRight, ListChecks, ChevronRight } from "lucide-vue-next";
import { ObjectKnowledge } from "@ontomato/workbench-ui/features/episteme";
import ObjectPicker from "./ObjectPicker.vue";
import DocumentFields, { type DocumentFieldsValue } from "./DocumentFields.vue";
import { useEpistemeText, type EpistemeTextKey } from "./text";

type Row = Record<string, any>;
type View = "documents" | "search" | "terms" | "objects";
const t = useEpistemeText(), { locale } = useI18n();
const api = readRuntimeConfig().apiBase, route = useRoute(), router = useRouter();
const user = getUserInfo();
const spaces = ref<Row[]>([]), space = ref(""), documents = ref<Row[]>([]), terms = ref<Row[]>([]);
const selected = ref<Row | null>(null), version = ref(""), selectedPassage = ref("");
const busy = ref(false), error = ref(""), ready = ref(false);
const view = computed<View>(() => ["search", "terms", "objects"].includes(String(route.query.view)) ? route.query.view as View : "documents");
const isReader = computed(() => !!route.query.documentId && !!selected.value);
const menu = computed(() => [{ key: "knowledge", items: [
  { id: "documents", label: t("documents"), icon: Files }, { id: "search", label: t("search"), icon: Search },
  { id: "terms", label: t("terms"), icon: Tags }, { id: "objects", label: t("objects"), icon: Network },
] }]);
const pageTitle = computed(() => isReader.value ? selected.value!.document.title : t(view.value));
const pageDescription = computed(() => isReader.value ? `${typeLabel(selected.value!.document.document_type)} · ${stateLabel(selected.value!.document.state)}` : t(({ documents: "description", search: "searchDescription", terms: "termsDescription", objects: "objectsDescription" } as const)[view.value]));
const currentVersion = computed(() => selected.value?.versions.find((row: Row) => row.id === version.value));
const versions = computed<Row[]>(() => [...(selected.value?.versions ?? [])].sort((a, b) => b.version_no - a.version_no));
const visiblePassages = computed<Row[]>(() => (selected.value?.passages ?? []).filter((row: Row) => row.version_id === version.value && row.parse_revision === currentVersion.value?.parse_revision).sort((a: Row, b: Row) => a.ordinal - b.ordinal));
const activePassage = computed(() => visiblePassages.value.find(row => row.id === selectedPassage.value));
const pending = ref<Row[]>([]);
const visibleReview = computed(() => {
  const passageIds = new Set(visiblePassages.value.map(row => row.id));
  return pending.value.filter(row => passageIds.has(row.passage_id));
});
const readerTab = ref("passages"), diffFrom = ref(""), differences = ref<Row[]>([]), compared = ref(false);
const documentQuery = ref(""), documentState = ref(""), documentType = ref(""), onlyReview = ref(false), page = ref(1);
const dueReviews = computed(() => documents.value.filter(row => row.review_assigned_to_me));
const visibleDocuments = computed(() => documents.value.filter(row => (!documentQuery.value || row.title.toLocaleLowerCase().includes(documentQuery.value.toLocaleLowerCase())) && (!documentState.value || row.state === documentState.value) && (!documentType.value || row.document_type === documentType.value) && (!onlyReview.value || row.review_due)));
const documentTypes = computed(() => [...new Set(documents.value.map(row => String(row.document_type)))]);
const pagedDocuments = computed(() => visibleDocuments.value.slice((page.value - 1) * 20, page.value * 20));
watch([documentQuery, documentState, documentType, onlyReview, space], () => { page.value = 1; });
const termQuery = ref("");
const visibleTerms = computed(() => terms.value.filter(row => `${row.text} ${row.target_class} ${row.target_id}`.toLocaleLowerCase().includes(termQuery.value.toLocaleLowerCase())));
const query = ref(""), results = ref<Row[]>([]), searched = ref(false), advanced = ref(false);
const searchState = ref("active"), searchObjectId = ref(""), searchType = ref(""), definition = ref("");
const searchDocumentType = ref(""), searchFrom = ref(""), searchTo = ref("");
const ingestionTasks = ref<Row[]>([]), taskPanelOpen = ref(false);
const knownTaskStates = new Map<string, string>();
let taskTimer: ReturnType<typeof setTimeout> | undefined;
let stopped = false;
async function pollTasks(initial = false) {
  if (stopped || !space.value) return;
  try {
    const rows: Row[] = await request(`/ingestions?space_id=${encodeURIComponent(space.value)}`);
    let changed = false;
    for (const row of rows) {
      const previous = knownTaskStates.get(row.id);
      if (!initial && previous && previous !== row.state && ["completed", "failed", "cancelled"].includes(row.state)) {
        changed = true;
      }
      knownTaskStates.set(row.id, row.state);
    }
    ingestionTasks.value = rows;
    if (changed) await refresh();
  } catch { /* The page still supports manual refresh when the status service is temporarily unavailable. */ }
  if (!stopped) taskTimer = setTimeout(() => void pollTasks(), 3000);
}
function taskStage(task: Row) { return task.state === "cancelled" ? t("processingCancelled") : task.state === "completed" ? t("processingDone") : task.state === "failed" ? t("processingFailed") : task.state === "pending" ? t("processingPending") : t(({ s1: "parseStage", s2: "extractStage", s3: "indexStage", s4: "publishStage" } as const)[task.stage as "s1"] ?? "processing"); }
const activeTaskCount = computed(() => ingestionTasks.value.filter(task => !["completed", "failed", "cancelled"].includes(task.state)).length);
const objectClass = ref(""), objectId = ref(""), objectTarget = ref<{ className: string; objectId: string } | null>(null);
const selectedObject = computed(() => {
  const className = objectClass.value?.trim();
  const object = objectId.value?.trim();
  return className && object ? { className, objectId: object } : null;
});
watch([objectClass, objectId], () => { objectTarget.value = null; }, { flush: "sync" });
const dialog = ref<"upload" | "metadata" | "term" | null>(null), baseline = ref("");
const files = ref<File[]>([]), uploadTarget = ref(""), activate = ref(true), dragging = ref(false);
const emptyMetadata = (): DocumentFieldsValue => ({ title: "", document_type: "manual", owner_id: "", labels: [], effective_from: "", effective_to: "", review_at: "" });
const metadata = ref(emptyMetadata());
const emptyTerm = () => ({ text: "", target_class: "", target_id: "", target_kind: "object", language: locale.value.startsWith("zh") ? "zh" : "en" });
const term = ref(emptyTerm()), editingTermId = ref("");
const formSnapshot = () => JSON.stringify({ metadata: metadata.value, term: term.value, files: files.value.map(file => [file.name, file.size, file.lastModified]), target: uploadTarget.value, activate: activate.value });
const dirty = () => !!dialog.value && baseline.value !== formSnapshot();
async function discardDialog() {
  if (busy.value) return false;
  if (dirty() && !await confirmDanger(t("discardHint"), t("discardTitle"), { confirmButtonText: t("discard"), cancelButtonText: t("cancel") })) return false;
  dialog.value = null;
  return true;
}
useUnsavedChanges({ dirty, paths: () => [route.path], guardSamePath: async () => !dialog.value || await discardDialog() });
function beforeDialogClose(done: () => void) { void discardDialog().then(ok => { if (ok) done(); }); }
function showDialog(kind: "upload" | "metadata" | "term") { dialog.value = kind; baseline.value = formSnapshot(); }
function openUpload(target = "") {
  files.value = []; metadata.value = emptyMetadata(); uploadTarget.value = target; activate.value = true;
  if (target && selected.value) metadata.value = { ...emptyMetadata(), ...selected.value.document, title: selected.value.document.title, labels: [] };
  showDialog("upload");
}
function openMetadata() { metadata.value = { ...emptyMetadata(), ...selected.value!.document, labels: [] }; showDialog("metadata"); }
function openTerm(row?: Row) { editingTermId.value = row?.id ?? ""; term.value = row ? { text: row.text, target_class: row.target_class, target_id: row.target_id || "", target_kind: row.target_kind, language: row.language } : emptyTerm(); showDialog("term"); }
function headers(): Record<string, string> { const token = getToken(), key = getApiKey(); return key ? { "X-API-Key": key } : token ? { tk: token } : {}; }
async function request(path: string, body?: unknown) {
  const response = await fetch(`${api}/episteme${path}`, { method: body === undefined ? "GET" : "POST", headers: { ...headers(), ...(body !== undefined ? { "Idempotency-Key": randomId(), ...(body instanceof FormData ? {} : { "Content-Type": "application/json" }) } : {}) }, body: body === undefined ? undefined : body instanceof FormData ? body : JSON.stringify(body) });
  const data = await response.json();
  if (!response.ok || data.success === false) throw new Error(data.error?.code === "KNOWLEDGE_UPLOAD_LIMIT" ? t("uploadLimit") : data.error?.code === "KNOWLEDGE_INVALID_RESPONSE" ? t("invalidResponse") : data.error?.message ?? data.message ?? t("requestFailed"));
  return data;
}
async function run(operation: () => Promise<unknown>) { if (busy.value) return; busy.value = true; error.value = ""; try { await operation(); } catch (reason) { error.value = reason instanceof Error ? reason.message : String(reason); } finally { busy.value = false; } }
async function refresh() {
  spaces.value = await request("/spaces");
  if (!spaces.value.some(row => row.id === space.value)) space.value = spaces.value[0]?.id ?? "";
  if (space.value) [documents.value, terms.value] = await Promise.all([request(`/documents?space_id=${encodeURIComponent(space.value)}`), request(`/terms?space_id=${encodeURIComponent(space.value)}`)]);
  else { documents.value = []; terms.value = []; }
}
async function changeSpace() { results.value = []; searched.value = false; objectTarget.value = null; await run(refresh); }
async function navigate(id: string) { if (dialog.value && !await discardDialog()) return; await router.push({ path: route.path, query: id === "documents" ? {} : { view: id } }); }
function setSelected(data: Row) {
  selected.value = data;
  pending.value = [...data.mentions.map((row: Row) => ({ ...row, kind: "mention" })), ...data.assertions.map((row: Row) => ({ ...row, kind: "assertion" }))].filter(row => row.state === "proposed");
}
async function loadDocument(id: string, passage?: string) {
  setSelected(await request(`/documents/${encodeURIComponent(id)}`));
  if (space.value !== selected.value!.document.space_id) { space.value = selected.value!.document.space_id; await refresh(); }
  version.value = selected.value!.passages.find((row: Row) => row.id === passage)?.version_id ?? selected.value!.document.current_version_id ?? versions.value[0]?.id ?? "";
  selectedPassage.value = passage ?? visiblePassages.value[0]?.id ?? "";
  diffFrom.value = ""; differences.value = []; compared.value = false; readerTab.value = "passages";
  await nextTick(); scrollToPassage();
}
async function openDocument(id: string, passage?: string) { await router.push({ path: route.path, query: { documentId: id, ...(passage ? { passageId: passage } : {}) } }); }
function scrollToPassage() {
  document.getElementById(`passage-${selectedPassage.value}`)?.scrollIntoView({ block: "nearest" });
  document.getElementById(`source-${selectedPassage.value}`)?.scrollIntoView({ block: "nearest" });
}
async function selectPassage(id: string) { selectedPassage.value = id; await nextTick(); scrollToPassage(); }
function sourceBlockTag(text: string) { return /^(#{1,6})\s/.test(text) ? "h3" : "p"; }
function sourceBlockText(text: string) { return /\.(?:md|markdown)$/i.test(currentVersion.value?.filename ?? "") ? text.replace(/^#{1,6}\s+/, "") : text; }
watch(() => [route.query.documentId, route.query.passageId], async () => { if (ready.value && typeof route.query.documentId === "string") await run(() => loadDocument(String(route.query.documentId), typeof route.query.passageId === "string" ? route.query.passageId : undefined)); });
watch(version, () => { if (!visiblePassages.value.some(row => row.id === selectedPassage.value)) selectedPassage.value = visiblePassages.value[0]?.id ?? ""; differences.value = []; compared.value = false; });
async function install() { await request("/install", {}); await refresh(); if (!spaces.value.length) { const initial = await request("/actions/save-space", { title: t("space") }); space.value = initial.id; await refresh(); } }
function addFiles(incoming: File[]) {
  const next = [...files.value, ...incoming].filter((file, index, all) => all.findIndex(other => other.name === file.name && other.size === file.size && other.lastModified === file.lastModified) === index);
  if (next.length > (uploadTarget.value ? 1 : 10) || next.some(file => file.size > 48 * 1024 * 1024 || !/\.(pdf|docx?|pptx?|xlsx?|md|markdown|txt|html?|png|jpe?g|tiff?|bmp|webp)$/i.test(file.name)) || next.reduce((sum, file) => sum + file.size, 0) > 64 * 1024 * 1024) { ElMessage.warning(t("invalidFiles")); return; }
  files.value = next;
}
function pick(event: Event) { const input = event.target as HTMLInputElement; addFiles(Array.from(input.files ?? [])); input.value = ""; }
function drop(event: DragEvent) { dragging.value = false; addFiles(Array.from(event.dataTransfer?.files ?? [])); }
async function saveDialog() {
  if (dialog.value === "upload") {
    if (!files.value.length || !metadata.value.document_type.trim()) throw new Error(t("required"));
    const form = new FormData(); files.value.forEach(file => form.append("files", file));
    const data = metadata.value;
    form.append("metadata", JSON.stringify({ space_id: space.value, title: data.title.trim() || files.value[0].name, document_type: data.document_type.trim(), labels: data.labels, activate: activate.value, ...(data.owner_id ? { owner_id: data.owner_id } : {}), ...dates(data), ...(uploadTarget.value ? { document_id: uploadTarget.value } : {}) }));
    const submission = await request("/upload", form);
    for (const task of submission.results ?? []) if (task.runId) knownTaskStates.set(task.runId, task.state);
    window.dispatchEvent(new CustomEvent("episteme-ingestion-submitted", { detail: { spaceId: space.value, tasks: submission.results } }));

  } else if (dialog.value === "metadata") {
    if (!metadata.value.title.trim() || !metadata.value.document_type.trim()) throw new Error(t("required"));
    await request("/actions/update-document", { document_id: selected.value!.document.id, revision: selected.value!.document.revision, title: metadata.value.title.trim(), document_type: metadata.value.document_type.trim(), owner_id: metadata.value.owner_id || user?.userId, effective_from: metadata.value.effective_from ? new Date(metadata.value.effective_from).toISOString() : null, effective_to: metadata.value.effective_to ? new Date(metadata.value.effective_to).toISOString() : null, review_at: metadata.value.review_at ? new Date(metadata.value.review_at).toISOString() : null });
  } else {
    if (!term.value.text.trim() || !term.value.target_class.trim() || (term.value.target_kind !== "type" && !term.value.target_id.trim())) throw new Error(t("required"));
    await request("/actions/save-term", { ...term.value, text: term.value.text.trim(), ...(editingTermId.value ? { id: editingTermId.value } : {}), space_id: space.value, source: "manual" });
  }
  const imported = dialog.value === "upload";
  dialog.value = null; await refresh();
  if (isReader.value) await loadDocument(selected.value!.document.id);
  ElMessage.success(t(imported ? "submitted" : "saved"));
  if (imported) { if (taskTimer) clearTimeout(taskTimer); await pollTasks(); }
}
function dates(data: DocumentFieldsValue) { return Object.fromEntries(["effective_from", "effective_to", "review_at"].filter(key => data[key as keyof DocumentFieldsValue]).map(key => [key, new Date(String(data[key as keyof DocumentFieldsValue])).toISOString()])); }
async function search() {
  if (!query.value.trim()) return;
  results.value = await request("/search", { query: query.value.trim(), space_id: space.value, mode: "hybrid", limit: 20, state: searchState.value, ...(searchObjectId.value ? { object_ids: [searchObjectId.value] } : {}), ...(searchDocumentType.value ? { document_type: searchDocumentType.value } : {}), ...(searchFrom.value ? { from: new Date(searchFrom.value).toISOString() } : {}), ...(searchTo.value ? { to: new Date(searchTo.value).toISOString() } : {}), ...(searchType.value ? { object_type: searchType.value } : {}), ...(definition.value ? { definitionId: definition.value } : {}) });
  searched.value = true;
}
async function review(row: Row, state: string) { await request("/actions/review", { kind: row.kind, id: row.id, document_id: selected.value!.document.id, state, ...(row.kind === "mention" ? { target_class: row.target_class, target_id: row.target_id, property_name: row.property_name || undefined } : {}) }); setSelected(await request(`/documents/${selected.value!.document.id}`)); }
async function lifecycle(operation: string) {
  if (operation === "offline" && !await confirmDanger(t("offlineHint"), t("offlineTitle"), { confirmButtonText: t("takeOffline"), cancelButtonText: t("cancel") })) return;
  await request(`/actions/${operation}`, { document_id: selected.value!.document.id, version_id: version.value, revision: selected.value!.document.revision }); await refresh(); await loadDocument(selected.value!.document.id);
}
async function compareVersions() { differences.value = await request(`/documents/${selected.value!.document.id}/diff?from=${encodeURIComponent(diffFrom.value)}&to=${encodeURIComponent(version.value)}`); compared.value = true; }
async function downloadSource() { const response = await fetch(`${api}/episteme/versions/${encodeURIComponent(version.value)}/source`, { headers: headers() }); if (!response.ok) throw new Error(t("requestFailed")); const url = URL.createObjectURL(await response.blob()), link = document.createElement("a"); link.href = url; link.download = currentVersion.value?.filename ?? "document"; link.click(); setTimeout(() => URL.revokeObjectURL(url), 1000); }
const sourceUrl = ref(""), sourceLoading = ref(false), sourceError = ref(""), sourceWidth = ref(1), sourceHeight = ref(1);
let previewGeneration = 0;
function sourceLocation(value: unknown): Row { if (typeof value === "object" && value) return value as Row; try { return JSON.parse(String(value)); } catch { return {}; } }
const location = computed(() => sourceLocation(activePassage.value?.location));
const sourceStyle = computed(() => { if (!Array.isArray(location.value.bbox)) return {}; const [x1, y1, x2, y2] = location.value.bbox, scale = location.value.unit === "point" ? 150 / 72 : 1; return { left: `${100 * x1 * scale / sourceWidth.value}%`, top: `${100 * y1 * scale / sourceHeight.value}%`, width: `${100 * (x2 - x1) * scale / sourceWidth.value}%`, height: `${100 * (y2 - y1) * scale / sourceHeight.value}%` }; });
watch([version, () => location.value.page], async () => {
  const generation = ++previewGeneration; if (sourceUrl.value) URL.revokeObjectURL(sourceUrl.value); sourceUrl.value = ""; sourceError.value = ""; sourceLoading.value = false;
  if (!version.value || !/\.(pdf|docx?|pptx?|xlsx?|png|jpe?g|tiff?|bmp|webp)$/i.test(currentVersion.value?.filename ?? "")) return;
  sourceLoading.value = true;
  try { const response = await fetch(`${api}/episteme/versions/${encodeURIComponent(version.value)}/source?page=${location.value.page ?? 1}`, { headers: headers() }); if (!response.ok) throw new Error(t("requestFailed")); const blob = await response.blob(); if (generation === previewGeneration) sourceUrl.value = URL.createObjectURL(blob); }
  catch (reason) { if (generation === previewGeneration) sourceError.value = String(reason); }
  finally { if (generation === previewGeneration) sourceLoading.value = false; }
});
onBeforeUnmount(() => { stopped = true; if (taskTimer) clearTimeout(taskTimer); previewGeneration++; if (sourceUrl.value) URL.revokeObjectURL(sourceUrl.value); });
function typeLabel(value: string) { return ["manual", "policy", "report", "contract", "other"].includes(value) ? t(value as EpistemeTextKey) : value; }
function stateLabel(value: string) { return ["active", "draft", "offline", "superseded"].includes(value) ? t(value as EpistemeTextKey) : value; }
function date(value: string) { if (!value) return "—"; const parsed = new Date(value); return Number.isNaN(parsed.getTime()) ? "—" : parsed.toLocaleDateString(locale.value); }
function owner(row: Row) { return String(row.owner_id) === String(user?.userId ?? user?.id) ? t("me") : row.owner_name || row.owner_id || "—"; }
function heading(value: string) { try { const data = JSON.parse(value); return Array.isArray(data) ? data.join(" › ") : String(data); } catch { return value || ""; } }
function locationLabel(value: unknown) { const data = sourceLocation(value); return data.page ? `${t("page")} ${data.page}` : data.startLine ? `${t("lines")} ${data.startLine}–${data.endLine ?? data.startLine}` : t("sourceLocation"); }
function clearDocumentFilters() { documentQuery.value = ""; documentState.value = ""; documentType.value = ""; onlyReview.value = false; }
const actions = computed<PlatformPageAction[]>(() => isReader.value ? [
  ...(ingestionTasks.value.length ? [{ id: "tasks", label: t("processingTasks"), icon: ListChecks, onClick: () => { taskPanelOpen.value = true; } }] : []),
  { id: "download", label: t("download"), icon: Download, disabled: busy.value, onClick: () => run(downloadSource) },
  { id: "edit", label: t("edit"), icon: Pencil, disabled: busy.value, onClick: openMetadata },
  { id: "publish", label: t("publish"), primary: true, disabled: busy.value || version.value === selected.value!.document.current_version_id && selected.value!.document.state === "active", onClick: () => run(() => lifecycle("publish")) },
] : [
  ...(ingestionTasks.value.length ? [{ id: "tasks", label: activeTaskCount.value ? `${t("processingTasks")} · ${activeTaskCount.value}` : t("processingTasks"), icon: ListChecks, onClick: () => { taskPanelOpen.value = true; } }] : []),
  { id: "refresh", label: t("refresh"), icon: RefreshCw, iconOnly: true, disabled: busy.value, onClick: () => run(refresh) },
  ...(space.value && view.value === "documents" ? [{ id: "upload", label: t("upload"), icon: Upload, primary: true, onClick: () => openUpload() }] : []),
  ...(space.value && view.value === "terms" ? [{ id: "term", label: t("addTerm"), icon: Plus, primary: true, onClick: () => openTerm() }] : []),
]);
const more = computed<PlatformPageAction[]>(() => isReader.value ? [
  { id: "version", label: t("newVersion"), onClick: () => openUpload(selected.value!.document.id) },
  { id: "offline", label: t("takeOffline"), danger: true, disabled: busy.value || selected.value!.document.state !== "active", onClick: () => run(() => lifecycle("offline")) },
] : [{ id: "sync-model", label: t("syncModel"), onClick: () => run(async () => { await request("/refresh-model", {}); ElMessage.success(t("modelSynced")); }) }]);
onMounted(async () => { await run(async () => { await refresh(); if (typeof route.query.documentId === "string") await loadDocument(route.query.documentId, typeof route.query.passageId === "string" ? route.query.passageId : undefined); }); ready.value = true; await pollTasks(true); });
</script>

<template>
  <main class="episteme-frame"><div class="episteme">
    <AppMenu :title="t('app')" :groups="menu" :active-id="isReader ? 'documents' : view" :aria-label="t('app')" @select="navigate" />
    <section v-loading="busy && !dialog" class="workspace" :aria-label="pageTitle">
      <PlatformPageHeader :title="pageTitle" :description="pageDescription" :actions="actions" :more="more" :more-label="t('more')" :back-label="isReader ? t('back') : undefined" @back="navigate('documents')" />
      <div v-if="error" class="error-banner platform-page-gutter"><el-alert :title="error" type="error" show-icon @close="error = ''" /></div>
      <div v-if="!space && ready && !error" class="setup"><BookOpen :size="36" /><h2>{{ t('setup') }}</h2><p>{{ t('setupHint') }}</p><el-button type="primary" @click="run(install)">{{ t('install') }}</el-button></div>
      <template v-else-if="space">
        <div v-if="!isReader" class="space-bar platform-page-gutter"><label for="knowledge-space">{{ t('space') }}</label><el-select id="knowledge-space" v-model="space" :aria-label="t('space')" @change="changeSpace"><el-option v-for="item in spaces" :key="item.id" :value="item.id" :label="item.title === '知识空间 / Knowledge space' ? t('space') : item.title" /></el-select></div>

        <section v-if="!isReader && view === 'documents'" class="page-body platform-page-gutter">
          <el-alert v-if="dueReviews.length" :title="`${t('reviewReminder')} · ${dueReviews.length}`" type="warning" show-icon :closable="false" />
          <div class="filter-bar"><el-input v-model="documentQuery" clearable :placeholder="t('filterDocuments')" :aria-label="t('filterDocuments')" class="query-input"><template #prefix><Search :size="15" /></template></el-input><el-select v-model="documentState" :aria-label="t('state')" :placeholder="t('allStates')" clearable><el-option v-for="state in ['active', 'draft', 'offline']" :key="state" :value="state" :label="stateLabel(state)" /></el-select><el-select v-model="documentType" :aria-label="t('type')" :placeholder="t('allTypes')" clearable><el-option v-for="kind in documentTypes" :key="kind" :value="kind" :label="typeLabel(kind)" /></el-select><el-checkbox v-model="onlyReview">{{ t('onlyReview') }}</el-checkbox></div>
          <div class="table-frame">
            <el-table :data="pagedDocuments" height="100%" row-class-name="document-row" @row-click="(row: Row) => openDocument(row.id)">
              <el-table-column :label="t('title')" min-width="240"><template #default="{ row }"><div class="document-cell"><FileText :size="18" /><button class="text-link document-title" @click.stop="openDocument(row.id)">{{ row.title }}</button></div></template></el-table-column>
              <el-table-column :label="t('type')" min-width="110"><template #default="{ row }">{{ typeLabel(row.document_type) }}</template></el-table-column>
              <el-table-column :label="t('state')" min-width="100"><template #default="{ row }"><el-tag :type="row.state === 'active' ? 'success' : 'info'" effect="plain" size="small">{{ stateLabel(row.state) }}</el-tag></template></el-table-column>
              <el-table-column :label="t('owner')" min-width="110" show-overflow-tooltip><template #default="{ row }">{{ owner(row) }}</template></el-table-column>
              <el-table-column :label="t('reviewAt')" min-width="125"><template #default="{ row }"><el-tag v-if="row.review_due" type="warning" size="small" effect="plain">{{ t('due') }}</el-tag><span v-else class="muted">{{ date(row.review_at) }}</span></template></el-table-column>
              <template #empty><el-empty :description="documents.length ? t('noMatches') : t('emptyDocuments')"><p>{{ documents.length ? t('emptyResultHint') : t('emptyDocumentsHint') }}</p><el-button v-if="documents.length" @click="clearDocumentFilters">{{ t('clearFilters') }}</el-button><el-button v-else type="primary" @click="openUpload()">{{ t('upload') }}</el-button></el-empty></template>
            </el-table>
          </div><footer class="table-footer"><span>{{ visibleDocuments.length }} {{ t('total') }}</span><el-pagination v-if="visibleDocuments.length > 20" v-model:current-page="page" :page-size="20" :total="visibleDocuments.length" layout="prev, pager, next" /></footer>
        </section>
        <section v-else-if="!isReader && view === 'search'" class="page-body platform-page-gutter">
          <form class="search-form" @submit.prevent="run(search)"><div class="search-line"><el-input v-model="query" clearable :placeholder="t('searchPlaceholder')" :aria-label="t('searchPlaceholder')"><template #prefix><Search :size="16" /></template></el-input><el-button type="primary" native-type="submit" :disabled="!query.trim()">{{ t('search') }}</el-button><el-button :aria-expanded="advanced" @click="advanced = !advanced">{{ t('filters') }}</el-button></div>
            <el-form v-if="advanced" label-position="top" class="search-filters"><el-form-item :label="t('state')"><el-select v-model="searchState"><el-option v-for="state in ['active', 'draft', 'offline']" :key="state" :value="state" :label="stateLabel(state)" /></el-select></el-form-item><el-form-item :label="t('type')"><el-input v-model="searchDocumentType" clearable /></el-form-item><el-form-item :label="t('className')"><el-input v-model="searchType" clearable /></el-form-item><el-form-item :label="t('objectId')"><el-input v-model="searchObjectId" clearable /></el-form-item><el-form-item :label="t('definition')"><el-input v-model="definition" clearable :placeholder="t('definitionHint')" /></el-form-item><el-form-item :label="t('startDate')"><el-date-picker v-model="searchFrom" type="datetime" value-format="YYYY-MM-DDTHH:mm:ssZ" clearable /></el-form-item><el-form-item :label="t('endDate')"><el-date-picker v-model="searchTo" type="datetime" value-format="YYYY-MM-DDTHH:mm:ssZ" clearable /></el-form-item></el-form>
          </form>
          <div class="scroll-content search-results"><el-empty v-if="!results.length" :description="searched ? t('noMatches') : t('searchEmpty')"><p>{{ searched ? t('emptyResultHint') : t('searchEmptyHint') }}</p></el-empty><template v-else><p class="result-count">{{ results.length }} {{ t('results') }}</p><article v-for="result in results" :key="result.id" class="search-result"><button class="text-link result-title" @click="openDocument(result.document_id, result.id)"><FileText :size="16" />{{ documents.find(row => row.id === result.document_id)?.title || t('sourceDocument') }}<ArrowUpRight :size="14" /></button><p class="reading-text">{{ result.text }}</p><div class="source-caption">{{ heading(result.heading_path) }}<span>{{ locationLabel(result.location) }}</span></div></article></template></div>
        </section>
        <section v-else-if="isReader" class="reader">
          <div class="reader-toolbar platform-page-gutter"><el-select v-model="version" :aria-label="t('version')"><el-option v-for="item in versions" :key="item.id" :value="item.id" :label="`${t('version')} ${item.version_no} · ${item.filename}`" /></el-select><el-tag v-if="version !== selected!.document.current_version_id" type="warning" effect="plain">{{ t('oldVersion') }}</el-tag><span v-else class="muted">{{ stateLabel(selected!.document.state) }}</span></div>
          <div class="reader-columns">
            <section class="original-pane" :aria-label="t('source')"><div class="pane-heading"><h2>{{ t('source') }}</h2><span v-if="location.page" class="muted">{{ locationLabel(activePassage?.location) }}</span></div><div v-loading="sourceLoading" class="original-scroll"><el-alert v-if="sourceError" :title="sourceError" type="warning" :closable="false" /><div v-if="sourceUrl" class="source-preview"><img :src="sourceUrl" :alt="t('source')" @load="event => { sourceWidth = (event.target as HTMLImageElement).naturalWidth; sourceHeight = (event.target as HTMLImageElement).naturalHeight; }" /><div v-if="location.bbox" class="source-highlight" :style="sourceStyle" /></div><div v-else-if="!sourceLoading" class="text-document"><div class="text-document-title"><FileText :size="20" /><h2>{{ currentVersion?.filename }}</h2></div><article v-for="passage in visiblePassages" :id="`source-${passage.id}`" :key="passage.id" class="text-source-passage" :class="{ selected: passage.id === selectedPassage }"><component :is="sourceBlockTag(passage.text)" class="reading-text">{{ sourceBlockText(passage.text) }}</component></article><el-empty v-if="!visiblePassages.length" :description="t('noPassages')" /></div></div></section>
            <section class="evidence-pane"><el-tabs v-model="readerTab" class="reader-tabs"><el-tab-pane :label="`${t('passages')} (${visiblePassages.length})`" name="passages" /><el-tab-pane :label="`${t('review')} (${visibleReview.length})`" name="review" /><el-tab-pane :label="t('compare')" name="compare" /></el-tabs>
              <div class="evidence-scroll">
                <template v-if="readerTab === 'passages'"><el-empty v-if="!visiblePassages.length" :description="t('noPassages')" /><button v-for="(passage, index) in visiblePassages" :id="`passage-${passage.id}`" :key="passage.id" class="passage" :class="{ highlighted: passage.id === selectedPassage }" :aria-pressed="passage.id === selectedPassage" @click="selectPassage(passage.id)"><span class="passage-heading"><span class="passage-number">{{ String(index + 1).padStart(2, '0') }}</span>{{ heading(passage.heading_path) || t('passages') }}</span><span class="reading-text">{{ passage.text }}</span><span class="source-caption">{{ locationLabel(passage.location) }}</span></button></template>
                <template v-else-if="readerTab === 'review'"><el-empty v-if="!visibleReview.length" :description="t('noReview')"><p>{{ t('noReviewHint') }}</p></el-empty><article v-for="row in visibleReview" :key="row.id" class="review-item"><h3>{{ t(row.kind === 'mention' ? 'mention' : 'claim') }}</h3><p v-if="row.kind === 'assertion'" class="reading-text">{{ row.subject_class }} · {{ row.subject_id }}<br />{{ row.predicate }}: {{ row.value_json || row.object_id }}</p><el-form v-else label-position="top"><ObjectPicker v-model:class-name="row.target_class" v-model:object-id="row.target_id" v-model:property-name="row.property_name" show-property @error="error = $event" /></el-form><div class="review-actions"><el-button type="primary" :disabled="row.kind === 'mention' && (!row.target_class || !row.target_id)" @click="run(() => review(row, 'confirmed'))">{{ t('confirm') }}</el-button><el-button @click="run(() => review(row, 'rejected'))">{{ t('reject') }}</el-button></div></article></template>
                <template v-else><el-empty v-if="versions.length < 2" :description="t('onlyVersion')" /><template v-else><el-form label-position="top" class="compare-form"><el-form-item :label="t('compareFrom')"><el-select v-model="diffFrom"><el-option v-for="item in versions.filter(row => row.id !== version)" :key="item.id" :value="item.id" :label="`${t('version')} ${item.version_no}`" /></el-select></el-form-item><el-button type="primary" :disabled="!diffFrom" @click="run(compareVersions)">{{ t('compare') }}</el-button><p class="muted">{{ t('compareHint') }}</p></el-form><el-empty v-if="compared && !differences.length" :description="t('unchanged')" /><article v-for="(difference, index) in differences" :key="index" class="difference"><el-tag :type="difference.kind === 'added' ? 'success' : difference.kind === 'deleted' ? 'danger' : 'info'" size="small">{{ t((difference.kind === 'deleted' ? 'removed' : difference.kind) as EpistemeTextKey) }}</el-tag><p v-if="difference.before" class="reading-text diff-before">− {{ difference.before.text }}</p><p v-if="difference.after" class="reading-text diff-after">+ {{ difference.after.text }}</p></article></template></template>
              </div>
            </section>
          </div>
        </section>
        <section v-else-if="view === 'terms'" class="page-body platform-page-gutter"><div class="filter-bar"><el-input v-model="termQuery" class="query-input" clearable :placeholder="t('filterTerms')" :aria-label="t('filterTerms')"><template #prefix><Search :size="15" /></template></el-input></div><div class="table-frame"><el-table :data="visibleTerms" height="100%" @row-click="openTerm"><el-table-column :label="t('term')" min-width="180"><template #default="{ row }"><button class="text-link" @click.stop="openTerm(row)">{{ row.text }}</button></template></el-table-column><el-table-column :label="t('termKind')" min-width="110"><template #default="{ row }">{{ t(row.target_kind === 'type' ? 'objectType' : row.target_kind === 'property' ? 'attribute' : 'object') }}</template></el-table-column><el-table-column prop="target_class" :label="t('className')" min-width="150" /><el-table-column prop="target_id" :label="t('termTarget')" min-width="160" show-overflow-tooltip /><el-table-column prop="language" :label="t('language')" min-width="90" /><template #empty><el-empty :description="termQuery ? t('noMatches') : t('emptyTerms')"><p>{{ t('emptyTermsHint') }}</p><el-button type="primary" @click="openTerm()">{{ t('addTerm') }}</el-button></el-empty></template></el-table></div><footer class="table-footer">{{ visibleTerms.length }} {{ t('records') }}</footer></section>
        <section v-else class="page-body platform-page-gutter"><el-form label-position="top" class="object-form" @submit.prevent="objectTarget = selectedObject"><ObjectPicker v-model:class-name="objectClass" v-model:object-id="objectId" @error="error = $event" /><el-button type="primary" native-type="submit" :disabled="!selectedObject">{{ t('lookup') }}</el-button></el-form><div class="scroll-content"><ObjectKnowledge v-if="objectTarget" :space-id="space" :class-name="objectTarget.className" :object-id="objectTarget.objectId" @open="value => openDocument(value.documentId, value.passageId)" /><el-empty v-else :description="t('chooseObject')"><p>{{ t('chooseObjectHint') }}</p></el-empty></div></section>
      </template>
    </section>
    <el-drawer v-model="taskPanelOpen" :title="t('processingTasks')" size="440px" class="episteme-tasks" append-to-body>
      <p class="task-intro">{{ t('processingHint') }}</p>
      <div class="task-list">
        <article v-for="task in ingestionTasks" :key="task.id" class="task-item">
          <div class="task-heading"><FileText :size="16" /><strong>{{ task.title || task.filename }}</strong></div>
          <div class="task-status"><el-tag :type="task.state === 'completed' ? 'success' : ['failed', 'cancelled'].includes(task.state) ? 'danger' : 'info'" effect="plain" size="small">{{ taskStage(task) }}</el-tag><span v-if="!['completed', 'failed', 'cancelled'].includes(task.state)">{{ task.completedSteps }} / {{ task.totalSteps }}</span></div>
          <el-progress v-if="!['completed', 'failed', 'cancelled'].includes(task.state)" :percentage="Math.round(task.completedSteps / Math.max(1, task.totalSteps) * 100)" :stroke-width="4" :show-text="false" />
          <p v-if="task.error" class="task-error">{{ task.error }}</p>
          <el-button v-if="task.state === 'completed'" text type="primary" @click="taskPanelOpen = false; openDocument(task.documentId)">{{ t('open') }}<ChevronRight :size="14" /></el-button>
        </article>
      </div>
    </el-drawer>
    <el-dialog :model-value="!!dialog" :title="dialog === 'upload' ? t(uploadTarget ? 'newVersion' : 'upload') : dialog === 'metadata' ? t('edit') : t(editingTermId ? 'editTerm' : 'addTerm')" width="640px" align-center class="episteme-dialog" :close-on-click-modal="false" :close-on-press-escape="!busy" :show-close="!busy" :before-close="beforeDialogClose" destroy-on-close>
      <el-alert v-if="error" :title="error" type="error" :closable="false" class="dialog-error" />
      <el-form label-position="top" :disabled="busy" @submit.prevent="run(saveDialog)">
        <template v-if="dialog === 'upload'"><el-form-item :label="t('target')"><el-select v-model="uploadTarget" :empty-values="[null, undefined]" :disabled="files.length > 1"><el-option :value="''" :label="t('newDocument')" /><el-option v-for="doc in documents" :key="doc.id" :value="doc.id" :label="`${t('newVersion')} · ${doc.title}`" /></el-select></el-form-item><el-form-item :label="t('files')" required><label class="file-drop" :class="{ dragging }" @dragover.prevent="dragging = true" @dragleave.prevent="dragging = false" @drop.prevent="drop"><input type="file" :multiple="!uploadTarget" accept=".pdf,.doc,.docx,.ppt,.pptx,.xls,.xlsx,.md,.markdown,.txt,.htm,.html,.png,.jpg,.jpeg,.tif,.tiff,.bmp,.webp" :disabled="busy" @change="pick" /><Upload :size="24" /><strong>{{ t('dropFiles') }}</strong><span>{{ t('formats') }}</span><small>{{ t('fileLimits') }}</small></label><ul v-if="files.length" class="file-list"><li v-for="(file, index) in files" :key="`${file.name}-${file.size}`"><FileText :size="16" /><span>{{ file.name }}</span><small>{{ (file.size / 1024).toFixed(1) }} KB</small><el-button text :aria-label="`${t('removeFile')} ${file.name}`" @click="files.splice(index, 1)"><X :size="14" /></el-button></li></ul></el-form-item><DocumentFields v-model="metadata" upload /><el-form-item><el-switch v-model="activate" :active-text="t('publishAfter')" /><p class="form-hint">{{ t('draftHint') }}</p></el-form-item></template>
        <DocumentFields v-else-if="dialog === 'metadata'" v-model="metadata" />
        <template v-else-if="dialog === 'term'"><el-form-item :label="t('term')" required><el-input v-model="term.text" maxlength="200" /></el-form-item><div class="form-grid"><el-form-item :label="t('termKind')"><el-select v-model="term.target_kind" @change="term.target_id = ''"><el-option :label="t('object')" value="object" /><el-option :label="t('objectType')" value="type" /><el-option :label="t('attribute')" value="property" /></el-select></el-form-item><el-form-item :label="t('language')"><el-select v-model="term.language" filterable allow-create><el-option label="中文" value="zh" /><el-option label="English" value="en" /></el-select></el-form-item></div><ObjectPicker v-model:class-name="term.target_class" v-model:object-id="term.target_id" v-model:property-name="term.target_id" :require-object="term.target_kind === 'object'" :show-property="term.target_kind === 'property'" :require-property="term.target_kind === 'property'" @error="error = $event" /></template>
      </el-form>
      <template #footer><el-button :disabled="busy" @click="discardDialog">{{ t('cancel') }}</el-button><el-button type="primary" :loading="busy" :disabled="dialog === 'upload' && !files.length" @click="run(saveDialog)">{{ busy && dialog === 'upload' ? t('uploadingFile') : t(dialog === 'upload' ? 'upload' : 'save') }}</el-button></template>
    </el-dialog>
  </div></main>
</template>

<style scoped>
.episteme-frame { height: 100%; min-height: 0; container-type: inline-size; overflow: hidden; }
.episteme { display: flex; height: 100%; min-height: 0; overflow: hidden; color: var(--el-text-color-primary); background: var(--el-bg-color); }
.workspace { display: flex; flex: 1; flex-direction: column; min-width: 0; min-height: 0; }
.task-intro { margin: 0 0 var(--spacing-lg); color: var(--el-text-color-secondary); font-size: var(--text-sm); line-height: var(--leading-base); }
.task-list { display: flex; flex-direction: column; }
.task-item { display: flex; flex-direction: column; gap: var(--spacing-sm); padding-block: var(--spacing-lg); border-bottom: 1px solid var(--el-border-color-lighter); }
.task-item:first-child { padding-top: 0; }
.task-heading { display: flex; align-items: flex-start; gap: var(--spacing-sm); }
.task-heading svg { flex-shrink: 0; margin-top: 2px; color: var(--el-text-color-secondary); }
.task-heading strong { font-size: var(--text-sm); font-weight: var(--font-medium); overflow-wrap: anywhere; }
.task-status { display: flex; align-items: center; justify-content: space-between; gap: var(--spacing-sm); color: var(--el-text-color-secondary); font-size: var(--text-xs); }
.task-item > .el-button { align-self: flex-start; margin-left: -12px; }
.task-error { margin: 0; color: var(--el-color-danger-text, var(--el-color-danger)); font-size: var(--text-sm); overflow-wrap: anywhere; }
:global(.episteme-tasks) { max-width: 100vw; }
:global(.episteme-tasks .el-drawer__body) { overflow-y: auto; }
.space-bar { display: flex; align-items: center; gap: 12px; padding-block: 14px 0; flex-shrink: 0; font-size: var(--text-sm); }
.space-bar label { color: var(--el-text-color-secondary); }
.space-bar .el-select { width: 224px; }
.page-body { display: flex; flex: 1; flex-direction: column; gap: 16px; min-height: 0; padding-block: 16px 12px; }
.error-banner { padding-top: 12px; }
.filter-bar { display: flex; align-items: center; gap: 12px; flex-wrap: wrap; flex-shrink: 0; }
.filter-bar .el-select { width: 148px; }
.query-input { max-width: 320px; min-width: 180px; }
.table-frame { flex: 1; min-height: 0; overflow: hidden; border: 1px solid var(--el-border-color); border-radius: var(--radius-md, 8px); }
.table-frame :deep(.el-table) { --el-table-header-bg-color: var(--el-fill-color-light); font-size: var(--text-sm); }
/* The enclosing frame owns the perimeter; keep cell dividers inside the table. */
.table-frame :deep(.el-table__inner-wrapper::before) { display: none; }
.table-frame :deep(.el-table__row) { cursor: pointer; }
.table-frame :deep(.el-table__cell) { padding-block: 10px; }
.table-footer { display: flex; justify-content: space-between; align-items: center; min-height: 28px; color: var(--el-text-color-secondary); font-size: var(--text-sm); }
.document-cell { display: flex; gap: 10px; align-items: center; }
.document-cell > svg { color: var(--el-text-color-secondary); flex-shrink: 0; }
.text-link { border: 0; padding: 0; background: none; color: var(--el-color-primary); cursor: pointer; font: inherit; text-align: left; }
.document-title { color: var(--el-text-color-primary); max-width: 100%; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.text-link:hover { color: var(--el-color-primary); text-decoration: underline; }
.text-link:focus-visible, .passage:focus-visible { outline: 2px solid var(--el-color-primary); outline-offset: 3px; }
.muted, .source-caption, .result-count { color: var(--el-text-color-secondary); font-size: var(--text-sm); }
.search-form { flex-shrink: 0; }
.search-line { display: flex; gap: 8px; }
.search-line > .el-input { max-width: 720px; }
.search-filters { display: grid; grid-template-columns: repeat(auto-fit, minmax(180px, 1fr)); gap: 0 16px; padding: 16px 16px 0; margin-top: 12px; max-height: 36vh; overflow: auto; border: 1px solid var(--el-border-color); border-radius: 8px; }
.search-filters :deep(.el-date-editor), .search-filters .el-select { width: 100%; }
.scroll-content { flex: 1; min-height: 0; overflow: auto; }
.search-results { border-top: 1px solid var(--el-border-color-lighter); }
.search-result { padding: 20px 4px; border-bottom: 1px solid var(--el-border-color-lighter); }
.result-title { display: inline-flex; gap: 8px; align-items: center; font-weight: 500; }
.reading-text { display: block; white-space: pre-wrap; overflow-wrap: anywhere; font-size: var(--text-reading, 15px); line-height: var(--leading-reading, 26px); }
.source-caption { display: flex; flex-wrap: wrap; gap: 12px; line-height: 20px; }
.reader { display: flex; flex: 1; min-height: 0; flex-direction: column; }
.reader-toolbar { display: flex; align-items: center; gap: 12px; flex-wrap: wrap; padding-block: 12px; border-bottom: 1px solid var(--el-border-color); }
.reader-toolbar .el-select { width: 300px; max-width: 100%; }
.reader-columns { display: grid; grid-template-columns: minmax(0, 1fr) minmax(340px, 42%); flex: 1; min-height: 0; }
.original-pane, .evidence-pane { display: flex; flex-direction: column; min-height: 0; min-width: 0; }
.original-pane { border-right: 1px solid var(--el-border-color); }
.pane-heading { display: flex; align-items: center; justify-content: space-between; padding: 12px 20px; min-height: 20px; }
.pane-heading h2, .text-document-title h2 { font-size: var(--text-sm); font-weight: 500; margin: 0; }
.original-scroll { flex: 1; min-height: 0; overflow: auto; background: var(--el-fill-color-light); padding: 20px; }
.source-preview { position: relative; max-width: 1000px; margin: auto; }
.source-preview img { display: block; width: 100%; }
.source-highlight { position: absolute; background: #ffd54f55; border: 2px solid #b77900; pointer-events: none; box-sizing: border-box; }
.text-document { background: var(--el-bg-color); padding: clamp(16px, 3vw, 36px); border: 1px solid var(--el-border-color-light); border-radius: 4px; }
.text-document-title { display: flex; align-items: center; gap: 10px; padding-bottom: 20px; border-bottom: 1px solid var(--el-border-color-lighter); overflow-wrap: anywhere; }
.text-source-passage { padding: 4px 12px; border-left: 2px solid transparent; }
.text-source-passage h3 { font-weight: 600; margin-block: 20px 8px; }
.text-source-passage.selected { border-left-color: var(--el-color-primary); background: var(--el-color-primary-light-9); }
.reader-tabs { padding-inline: 16px; }
.reader-tabs :deep(.el-tabs__header) { margin-bottom: 0; }
.reader-tabs :deep(.el-tabs__item) { font-size: var(--text-sm); }
.evidence-scroll { flex: 1; overflow: auto; min-height: 0; }
.passage { display: block; width: 100%; text-align: left; background: transparent; border: 0; border-bottom: 1px solid var(--el-border-color-lighter); border-left: 3px solid transparent; padding: 20px 17px; font: inherit; color: inherit; cursor: pointer; }
.passage:hover { background: var(--el-fill-color-light); }
.passage.highlighted { background: var(--el-color-primary-light-9); border-left-color: var(--el-color-primary); }
.passage-heading { display: flex; gap: 8px; font-size: var(--text-sm); font-weight: 500; margin-bottom: 10px; }
.passage-number { color: var(--el-text-color-secondary); font-variant-numeric: tabular-nums; }
.passage .source-caption { margin-top: 12px; }
.review-item, .difference, .compare-form { padding: 20px; border-bottom: 1px solid var(--el-border-color-lighter); }
.review-item h3 { margin: 0 0 16px; font-size: var(--text-base); }
.review-actions { display: flex; gap: 8px; }
.diff-before { padding: 8px; background: var(--el-color-danger-light-9); }
.diff-after { padding: 8px; background: var(--el-color-success-light-9); }
.object-form { display: flex; align-items: flex-end; gap: 16px; flex-wrap: wrap; border-bottom: 1px solid var(--el-border-color); padding-bottom: 16px; }
.object-form :deep(.el-form-item) { margin-bottom: 0; flex: 1; min-width: 180px; max-width: 320px; }
.object-form :deep(.el-select) { min-width: 0; }
.object-form .el-button { margin-bottom: 1px; }
.setup { margin: auto; padding: 32px; text-align: center; max-width: 420px; }
.setup svg { color: var(--el-text-color-secondary); }
.setup h2 { font-size: var(--text-title); }
.setup p, .el-empty p { color: var(--el-text-color-secondary); font-size: var(--text-sm); line-height: 22px; max-width: 440px; margin: 0 auto 16px; }
.form-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 16px; }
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
.dialog-error { margin-bottom: 16px; }
:global(.episteme-dialog) { max-width: calc(100vw - 32px); }
:global(.episteme-dialog .el-dialog__body) { max-height: min(68vh, calc(100dvh - 180px)); overflow-y: auto; padding-inline: 8px; }
:global(.episteme-dialog .el-select) { width: 100%; }
@container (max-width: 900px) { .reader-columns { grid-template-columns: minmax(0, 1fr); overflow: auto; } .original-pane { min-height: 360px; max-height: 55vh; border-right: 0; border-bottom: 1px solid var(--el-border-color); } .evidence-pane { min-height: 360px; } }
@container (max-width: 600px) { .episteme { flex-direction: column; } .workspace { width: 100%; } .space-bar { flex-wrap: wrap; } .query-input { max-width: none; width: 100%; } .filter-bar .el-select { flex: 1; width: 120px; } .filter-bar .el-checkbox { flex-basis: 100%; } .search-line { flex-wrap: wrap; } .search-line > .el-input { flex-basis: 100%; } }
@media (max-width: 600px) { .object-form :deep(.el-form-item) { max-width: none; flex-basis: 100%; min-width: 0; } .episteme { flex-direction: column; } .form-grid { grid-template-columns: 1fr; gap: 0; } }
</style>
