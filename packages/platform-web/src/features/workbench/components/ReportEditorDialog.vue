<script setup lang="ts">
import { onMounted, ref } from "vue";
import { useI18n } from "vue-i18n";
import { z } from "zod";
import { ApiRequestError, nodeApiRequest } from "@ontomato/platform-core";
import type { RuntimeArtifact } from "@ontomato/contracts/agent-runtime-artifacts";
import FileSandboxEditor from "../../../file-editor/FileSandboxEditor.vue";

const props = defineProps<{ artifact: RuntimeArtifact }>();
const emit = defineEmits<{ close: []; saved: [] }>();
const { locale } = useI18n();
const zh = () => locale.value.startsWith("zh");
const dialog = ref<HTMLDialogElement>();
const editor = ref<InstanceType<typeof FileSandboxEditor>>();
const context = z.object({ revision: z.number().int().nonnegative(), content: z.string(), component: z.unknown() });
let revision = 0;
const path = () => `/assistant/sessions/${encodeURIComponent(props.artifact.sessionId)}/artifacts/${encodeURIComponent(props.artifact.id)}/report-editor`;

async function loadFile(signal: AbortSignal) {
  const response = await nodeApiRequest(path(), { signal });
  const data = context.parse(await response.json());
  revision = data.revision;
  return { filename: "report.md", source: new Blob([data.content], { type: "text/markdown" }), component: data.component };
}
async function saveFile(file: File, signal: AbortSignal) {
  try {
    await nodeApiRequest(path(), {
      method: "PUT",
      headers: { "Content-Type": "text/markdown; charset=utf-8", "X-Report-Revision": String(revision) },
      body: file, signal,
    });
  } catch (error) {
    if (error instanceof ApiRequestError && error.status === 409)
      throw new Error(zh() ? "报告已有更新。请下载编辑副本后重新打开报告。" : "The report changed. Download your edited copy before reopening it.", { cause: error });
    throw error;
  }
}
async function close() {
  if (await editor.value?.beforeLeave()) emit("close");
}
onMounted(() => dialog.value?.showModal());
</script>

<template>
  <Teleport to="body">
    <dialog ref="dialog" class="report-editor-dialog" :aria-label="zh() ? '编辑报告' : 'Edit report'" @cancel.prevent="close">
      <FileSandboxEditor
        ref="editor"
        :load-file="loadFile"
        :save-file="saveFile"
        :save-label="zh() ? '保存报告' : 'Save report'"
        :hint="zh() ? '保存后会更新当前报告预览。' : 'Saving updates the current report preview.'"
        @saved="emit('saved')"
        @close="close"
      />
    </dialog>
  </Teleport>
</template>

<style scoped>
.report-editor-dialog {
  box-sizing: border-box;
  width: min(1100px, 94vw);
  height: 90dvh;
  max-width: none;
  max-height: none;
  padding: var(--spacing-lg);
  color: var(--el-text-color-primary);
  background: var(--el-bg-color-overlay);
  border: 1px solid var(--el-border-color-light);
  border-radius: var(--radius-lg);
  box-shadow: var(--elevation-modal);
}
.report-editor-dialog::backdrop { background: var(--el-overlay-color-lighter); }
</style>
