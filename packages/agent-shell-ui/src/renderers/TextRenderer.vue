<script setup lang="ts">
import { computed, inject } from "vue";
import { shellContextKey } from "../context";
import type { ArtifactRendererProps } from "../types";
import { formatSize } from "../artifacts";
import { useArtifactBytes } from "./useArtifactBlob";
import { decodePlainText, TEXT_PREVIEW_LIMIT_BYTES } from "./text-preview";

/** Plain text (.txt, .log) as written, in a monospace font; a long file shows its beginning and says so. */
const props = defineProps<ArtifactRendererProps>();
const shell = inject(shellContextKey)!;
const labels = computed(() => shell.labels.value);
const { bytes, error } = useArtifactBytes(props);
const decoded = computed(() => (bytes.value ? decodePlainText(new Uint8Array(bytes.value)) : null));
</script>

<template>
  <div class="text-artifact" :class="presentation">
    <div v-if="error" class="state error">{{ error }}</div>
    <div v-else-if="!decoded" class="state">{{ labels.loading }}</div>
    <div v-else-if="decoded.text.trim() === ''" class="state">{{ labels.emptyFile }}</div>
    <template v-else>
      <p v-if="decoded.truncated" class="partial" role="note">{{ labels.previewTruncatedText(formatSize(TEXT_PREVIEW_LIMIT_BYTES)) }}</p>
      <pre class="text">{{ decoded.text }}</pre>
    </template>
  </div>
</template>

<style scoped>
.text-artifact {
  min-width: 0;
}
.text {
  margin: 0;
  padding: var(--spacing-sm, 8px) var(--spacing-md, 12px);
  font-family: var(--font-mono, ui-monospace, SFMono-Regular, Menlo, monospace);
  font-size: var(--text-sm, 13px);
  line-height: var(--leading-sm, 1.5);
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  color: var(--el-text-color-primary);
}
.inline .text {
  max-height: 420px;
  overflow: auto;
}
.partial {
  margin: 0;
  padding: var(--spacing-xs, 4px) var(--spacing-md, 12px);
  color: var(--el-color-warning-dark-2, var(--el-text-color-primary));
  font-size: var(--text-sm, 13px);
}
.state {
  padding: 18px;
  color: var(--el-text-color-secondary);
  font-size: var(--text-sm, 13px);
}
.state.error {
  color: var(--el-color-danger);
}
</style>
