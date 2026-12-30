<script setup lang="ts">
import { computed, markRaw, onBeforeUnmount, onMounted, ref, shallowRef, type Component } from "vue";
import { useRoute } from "vue-router";
import { useI18n } from "vue-i18n";
import { loadDomainComponent } from "@ontomato/panel-runtime";
import { domainComponentRuntimeSchema } from "@ontomato/contracts/domain-component-runtime";
import { knowledgeEditorFileLimit, knowledgeEditorStatusSchema } from "@ontomato/contracts/episteme-document-editor";
import { randomId } from "@ontomato/contracts/random-id";
import { confirmDanger, useUnsavedChanges } from "@ontomato/platform-shell";

const props = defineProps<{
  loadFile: (signal: AbortSignal) => Promise<{ filename: string; component: unknown; source: Blob }>;
  saveFile: (file: File, signal: AbortSignal, key: string) => Promise<void>;
  saveLabel: string;
  hint?: string;
}>();
const emit = defineEmits<{ saved: []; close: [] }>();
const { locale } = useI18n();
const text = (zh: string, en: string) => locale.value.startsWith("zh") ? zh : en;
const route = useRoute();
const editor = shallowRef<Component>();
const file = shallowRef<File>();
const loading = ref(true), saving = ref(false), ready = ref(false), dirty = ref(false), error = ref("");
const exportRequest = ref("");
const controller = new AbortController();
let disposed = false, exportTimer: ReturnType<typeof setTimeout> | undefined;
const exportedFile = shallowRef<File>();
const saveKey = randomId();
const canSave = computed(() => ready.value && dirty.value && !saving.value && !!file.value);
function message(reason: unknown) { return reason instanceof Error ? reason.message : String(reason); }
async function load() {
  loading.value = true; error.value = "";
  try {
    const { filename, component: specification, source } = await props.loadFile(controller.signal);
    const limit = knowledgeEditorFileLimit(filename);
    if (limit === null) throw new Error(text("此格式暂不支持在线编辑。", "This format cannot be edited online."));
    if (source.size > limit) throw new Error(text("文件超过在线编辑大小限制。", "The file exceeds the online editor size limit."));
    const component = await loadDomainComponent(domainComponentRuntimeSchema.parse(specification));
    if (disposed) return;
    file.value = new File([source], filename, { type: source.type });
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
  if (!saving.value || request !== exportRequest.value || !(value instanceof File)) return;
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
  try {
    await props.saveFile(value, controller.signal, saveKey);
    if (disposed) return;
    dirty.value = false;
    emit("saved");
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
  <section class="file-sandbox-editor" :aria-label="text('在线编辑文档', 'Edit document online')">
    <header class="editor-heading">
      <div><strong>{{ file?.name || text('在线编辑', 'Online editing') }}</strong><span>{{ dirty ? text('未保存', 'Unsaved changes') : text('编辑副本', 'Working copy') }}</span></div>
      <div class="editor-actions">
        <el-button :disabled="saving" @click="emit('close')">{{ text('关闭', 'Close') }}</el-button>
        <el-button type="primary" :loading="saving" :disabled="!canSave" @click="save">{{ saveLabel }}</el-button>
      </div>
    </header>
    <p v-if="hint" class="editor-hint">{{ hint }}</p>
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
.file-sandbox-editor { display:flex; flex-direction:column; height:100%; min-height:0; }
.editor-heading { display:flex; align-items:center; justify-content:space-between; gap:var(--spacing-md); flex-wrap:wrap; }
.editor-heading > div, .editor-actions { display:flex; align-items:center; gap:var(--spacing-sm); }
.editor-heading strong { overflow-wrap:anywhere; }
.editor-heading span, .editor-hint { color:var(--el-text-color-secondary); font-size:var(--text-caption); }
.editor-hint { margin-block:var(--spacing-sm); }
.editor-content { flex:1; min-height:0; margin-top:var(--spacing-sm); }
</style>
