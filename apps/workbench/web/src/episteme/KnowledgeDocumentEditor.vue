<script setup lang="ts">
import { ref } from "vue";
import FileSandboxEditor from "@ontomato/platform-web/file-editor";
import { knowledgeEditBaseSchema, type KnowledgeEditBase } from "@ontomato/contracts/episteme-document-editor";
import { useKnowledgeLabels } from "./knowledge-links";

const props = defineProps<{ documentId: string; versionId: string; api: string; headers: () => Record<string, string> }>();
type SaveResult = { results: Array<{ version_id: string; runId?: string; state?: string }> };
const emit = defineEmits<{ saved: [result: SaveResult]; close: [] }>();
const { text } = useKnowledgeLabels();
const editor = ref<InstanceType<typeof FileSandboxEditor>>();
const documentPath = () => `${props.api}/episteme/documents/${encodeURIComponent(props.documentId)}`;
let base: KnowledgeEditBase;
let result: SaveResult;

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
async function loadFile(signal: AbortSignal) {
  const context = await responseData(await fetch(`${documentPath()}/editor?version_id=${encodeURIComponent(props.versionId)}`, { headers: props.headers(), signal }));
  base = knowledgeEditBaseSchema.parse(context.base);
  const response = await fetch(`${props.api}/episteme/versions/${encodeURIComponent(props.versionId)}/source`, { headers: props.headers(), signal });
  if (!response.ok) await responseData(response);
  return { filename: context.filename, component: context.component, source: await response.blob() };
}
async function saveFile(file: File, signal: AbortSignal, key: string) {
  const body = new FormData();
  body.append("file", file);
  body.append("base", JSON.stringify(base));
  result = await responseData(await fetch(`${documentPath()}/edited`, {
    method: "POST", headers: { ...props.headers(), "Idempotency-Key": key }, body, signal,
  }));
}
defineExpose({ beforeLeave: () => editor.value?.beforeLeave() ?? Promise.resolve(true) });
</script>

<template>
  <FileSandboxEditor
    ref="editor"
    :load-file="loadFile"
    :save-file="saveFile"
    :save-label="text('保存为新版本', 'Save as new version')"
    :hint="text('保存后进入处理流程，完成后可在文档详情发布；原有效版本保留。', 'Saved changes are processed as a new version. Publish it from the document details when ready; the active version is retained.')"
    @saved="emit('saved', result)"
    @close="emit('close')"
  />
</template>
