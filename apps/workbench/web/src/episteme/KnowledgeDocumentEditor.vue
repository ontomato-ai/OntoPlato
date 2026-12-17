<script setup lang="ts">
import { computed, markRaw, onBeforeUnmount, onMounted, ref, shallowRef, type Component } from "vue";
import { useRoute } from "vue-router";
import { loadDomainComponent } from "@ontomato/panel-runtime";
import { domainComponentRuntimeSchema } from "@ontomato/contracts/domain-component-runtime";
import { knowledgeEditBaseSchema, knowledgeEditorFileLimit, knowledgeEditorStatusSchema, type KnowledgeEditBase } from "@ontomato/contracts/episteme-document-editor";
import { randomId } from "@ontomato/contracts/random-id";
import { confirmDanger, useUnsavedChanges } from "@ontomato/platform-shell";
import { useKnowledgeLabels } from "./knowledge-links";

const props = defineProps<{ documentId: string; versionId: string; api: string; headers: () => Record<string, string> }>();
const emit = defineEmits<{ saved: [result: { results: Array<{ version_id: string; runId?: string; state?: string }> }]; close: [] }>();
const { text } = useKnowledgeLabels();
const route = useRoute();
const editor = shallowRef<Component>();
const file = shallowRef<File>();
const base = ref<KnowledgeEditBase>();
const loading = ref(true), saving = ref(false), ready = ref(false), dirty = ref(false), error = ref("");
const exportRequest = ref("");
const controller = new AbortController();
let disposed = false, exportTimer: ReturnType<typeof setTimeout> | undefined;
const exportedFile = shallowRef<File>();
const saveKey = randomId();
const canSave = computed(() => ready.value && dirty.value && !saving.value && !!file.value);
const sourcePath = () => `${props.api}/episteme/versions/${encodeURIComponent(props.versionId)}/source`;
const documentPath = () => `${props.api}/episteme/documents/${encodeURIComponent(props.documentId)}`;

function message(reason: unknown) { return reason instanceof Error ? reason.message : String(reason); }
async function responseData(response: Response) {
  const data = await response.json();
  if (!response.ok || data.success === false) {
    const code = data.error?.code ?? data.code;
    if (["EPISTEME_DOCUMENT_REVISION_CHANGED", "KNOWLEDGE_EDITOR_CONFLICT"].includes(code) || response.status === 409)
      throw new Error(text("文档已有更新。你的编辑仍保留，请下载副本后重新打开最新版本。", "The document has changed. Your edits are retained; download a copy before reopening the latest version."));
    throw new Error(data.error?.message ?? data.message ?? text("请求失败，请重试。", "The request failed. Try again."));
  }
  return data;
}
async function load() {
  loading.value = true; error.value = "";
  try {
    const context = await responseData(await fetch(`${documentPath()}/editor?version_id=${encodeURIComponent(props.versionId)}`, { headers: props.headers(), signal: controller.signal }));
    const snapshot = knowledgeEditBaseSchema.parse(context.base);
    const limit = knowledgeEditorFileLimit(context.filename);
    if (limit === null) throw new Error(text("此格式暂不支持在线编辑。", "This format cannot be edited online."));
    const runtime = domainComponentRuntimeSchema.parse(context.component);
    const [component, source] = await Promise.all([
      loadDomainComponent(runtime),
      fetch(sourcePath(), { headers: props.headers(), signal: controller.signal }),
    ]);
    if (!source.ok) { await responseData(source); return; }
    const bytes = await source.blob();
    if (bytes.size > limit) throw new Error(text("文件超过在线编辑大小限制。", "The file exceeds the online editor size limit."));
    if (disposed) return;
    base.value = snapshot;
    file.value = new File([bytes], context.filename, { type: bytes.type });
    editor.value = markRaw(component);
  } catch (reason) { if (!disposed) error.value = message(reason); }
  finally { if (!disposed) loading.value = false; }
}
function status(value: unknown) {
  const parsed = knowledgeEditorStatusSchema.safeParse(value);
  if (!parsed.success) return;
  const event = parsed.data;
  if (event.state === "dirty") {
    dirty.value = true; exportedFile.value = undefined;
  }
  if (event.state === "ready") { ready.value = true; dirty.value = false; }
  if (event.state === "preview") {
    ready.value = false;
    error.value = text("此文档只能预览，无法在线保存修改。", "This document is read-only and cannot be saved online.");
  }
  if (event.state === "loading") ready.value = false;
  if (event.state === "error") {
    error.value = event.message || text("编辑器操作失败，内容仍保留。", "The editor operation failed. Your content is retained.");
    if (event.request === exportRequest.value) { clearTimeout(exportTimer); saving.value = false; }
  }
}
function save() {
  if (!canSave.value) return;
  error.value = ""; saving.value = true;
  exportRequest.value = randomId();
  exportTimer = setTimeout(() => {
    saving.value = false; exportRequest.value = "";
    error.value = text("生成文件超时，编辑内容仍保留，请重试。", "File export timed out. Your edits are retained; try again.");
  }, 60000);
}
async function exported(value: unknown, request: unknown) {
  if (!saving.value || request !== exportRequest.value || !(value instanceof File) || !base.value) return;
  clearTimeout(exportTimer);
  if (value.name !== file.value?.name || value.size > (knowledgeEditorFileLimit(value.name) ?? 0)) {
    saving.value = false;
    error.value = text("编辑器返回的文件格式或大小不符合要求。", "The exported file has an unsupported format or size.");
    return;
  }
  exportedFile.value = value;
  await persist(value);
}
async function persist(value: File) {
  if (!base.value) return;
  try {
    const body = new FormData(); body.append("file", value); body.append("base", JSON.stringify(base.value));
    const result = await responseData(await fetch(`${documentPath()}/edited`, {
      method: "POST", headers: { ...props.headers(), "Idempotency-Key": saveKey }, body, signal: controller.signal,
    }));
    if (disposed) return;
    dirty.value = false;
    emit("saved", result);
  } catch (reason) { if (!disposed) error.value = message(reason); }
  finally { if (!disposed) saving.value = false; }
}
function downloadCopy() {
  if (!exportedFile.value) return;
  const url = URL.createObjectURL(exportedFile.value), link = document.createElement("a");
  link.href = url; link.download = exportedFile.value.name; link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
async function beforeLeave() {
  if (saving.value) return false;
  if (dirty.value && !await confirmDanger(
    text("尚有未保存的编辑，关闭后将丢失。", "Unsaved edits will be lost when you close this editor."),
    text("放弃修改？", "Discard changes?"),
    { confirmButtonText: text("放弃修改", "Discard"), cancelButtonText: text("继续编辑", "Keep editing") },
  )) return false;
  return true;
}
const openedPath = route.fullPath;
useUnsavedChanges({ dirty: () => dirty.value || saving.value, paths: () => [route.path], guardSamePath: async fullPath => fullPath === openedPath || await beforeLeave() });
function beforeUnload(event: BeforeUnloadEvent) {
  if (dirty.value || saving.value) { event.preventDefault(); event.returnValue = ""; }
}
onMounted(() => { window.addEventListener("beforeunload", beforeUnload); void load(); });
onBeforeUnmount(() => { disposed = true; controller.abort(); clearTimeout(exportTimer); window.removeEventListener("beforeunload", beforeUnload); });
defineExpose({ beforeLeave });
</script>

<template>
  <section class="knowledge-document-editor" :aria-label="text('在线编辑文档', 'Edit document online')">
    <header class="editor-heading">
      <div><strong>{{ file?.name || text('在线编辑', 'Online editing') }}</strong><span>{{ dirty ? text('未保存', 'Unsaved changes') : text('编辑副本', 'Working copy') }}</span></div>
      <div class="editor-actions">
        <el-button :disabled="saving" @click="emit('close')">{{ text('关闭', 'Close') }}</el-button>
        <el-button type="primary" :loading="saving" :disabled="!canSave" @click="save">{{ text('保存为新版本', 'Save as new version') }}</el-button>
      </div>
    </header>
    <p class="editor-hint">{{ text('保存后进入处理流程，完成后可在文档详情发布；原有效版本保留。', 'Saved changes are processed as a new version. Publish it from the document details when ready; the active version is retained.') }}</p>
    <el-alert v-if="error" :title="error" type="error" :closable="false" show-icon>
      <el-button v-if="exportedFile" link @click="downloadCopy">{{ text('下载编辑副本', 'Download edited copy') }}</el-button>
      <el-button v-if="!editor && !loading" link @click="load">{{ text('重试', 'Retry') }}</el-button>
    </el-alert>
    <div v-loading="loading" class="editor-content" :inert="saving">
      <component :is="editor" v-if="editor && file" :document-file="file" mode="edit" :export-request="exportRequest" @document-status="status" @document-exported="exported" />
    </div>
  </section>
</template>

<style scoped>
.knowledge-document-editor { display:flex; flex-direction:column; height:100%; min-height:0; }
.editor-heading { display:flex; align-items:center; justify-content:space-between; gap:var(--spacing-md); flex-wrap:wrap; }
.editor-heading > div, .editor-actions { display:flex; align-items:center; gap:var(--spacing-sm); }
.editor-heading strong { overflow-wrap:anywhere; }
.editor-heading span, .editor-hint { color:var(--el-text-color-secondary); font-size:var(--text-caption); }
.editor-hint { margin-block:var(--spacing-sm); }
.editor-content { flex:1; min-height:0; margin-top:var(--spacing-sm); }
</style>
