<script setup lang="ts">
import { inject } from "vue";
import { shellContextKey } from "../context";
import type { ArtifactRendererProps } from "../types";
import FileRenderer from "./FileRenderer.vue";

/** The legacy binary .xls format is not previewed: the file card says so and leaves the file to the download. */
const props = defineProps<ArtifactRendererProps>();
const shell = inject(shellContextKey)!;
</script>

<template>
  <div class="xls-artifact">
    <p class="note" role="note">{{ shell.labels.value.previewXlsUnsupported }}</p>
    <FileRenderer v-bind="props" />
  </div>
</template>

<style scoped>
.note {
  margin: 0 0 8px;
  color: var(--el-text-color-secondary);
  font-size: var(--text-sm, 13px);
}
</style>
