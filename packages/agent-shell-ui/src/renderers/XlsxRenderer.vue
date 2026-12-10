<script setup lang="ts">
import { computed, inject, ref, watch } from "vue";
import { TablePreview, type TableArrangeLabels } from "@ontomato/foundation-ui/preview";
import { shellContextKey } from "../context";
import type { ArtifactRendererProps } from "../types";
import FileRenderer from "./FileRenderer.vue";
import { ARTIFACT_PREVIEW_TOO_LARGE } from "./preview-note";
import { useArtifactBytes } from "./useArtifactBlob";
import { readXlsxSheets, XLSX_PREVIEW_MAX_COLUMNS, XLSX_PREVIEW_MAX_ROWS, XlsxTooLargeError, type XlsxSheet } from "./xlsx-sheets";

/**
 * An .xlsx workbook, one tab per sheet, each in the same table as the CSV preview: the values saved with the file, the
 * first rows and columns of a large sheet with a note. A workbook over the budget falls back to the file card.
 */
const props = defineProps<ArtifactRendererProps>();
const shell = inject(shellContextKey)!;
const labels = computed(() => shell.labels.value);
const arrange = computed<TableArrangeLabels>(() => ({
  filter: labels.value.filterColumn,
  search: labels.value.filterSearch,
  all: labels.value.filterAll,
  empty: labels.value.filterEmpty,
}));
const { bytes, error } = useArtifactBytes(props);
const sheets = ref<XlsxSheet[] | null>(null);
const tooLarge = ref(false);
const parseError = ref<string | null>(null);
const selected = ref(0);
watch(bytes, async (value) => {
  sheets.value = null;
  tooLarge.value = false;
  parseError.value = null;
  selected.value = 0;
  if (!value) return;
  try {
    sheets.value = await readXlsxSheets(value);
  } catch (cause) {
    if (cause instanceof XlsxTooLargeError) tooLarge.value = true;
    else parseError.value = cause instanceof Error ? cause.message : String(cause);
  }
}, { immediate: true });
const sheet = computed(() => sheets.value?.[selected.value] ?? null);
const pageSize = computed(() => (props.presentation === "inline" ? 8 : 50));
</script>

<template>
  <div class="xlsx-artifact" :class="presentation">
    <div v-if="error || parseError" class="state error">{{ error ?? parseError }}</div>
    <template v-else-if="tooLarge">
      <p class="partial">{{ ARTIFACT_PREVIEW_TOO_LARGE }}</p>
      <FileRenderer v-bind="props" />
    </template>
    <div v-else-if="!sheets" class="state">{{ labels.loading }}</div>
    <template v-else>
      <div v-if="sheets.length > 1" class="sheet-tabs" role="tablist" :aria-label="labels.previewSheets">
        <button
          v-for="(item, index) in sheets"
          :key="index"
          type="button"
          role="tab"
          class="sheet-tab"
          :aria-selected="index === selected"
          :class="{ active: index === selected }"
          @click="selected = index"
        >{{ item.name }}</button>
      </div>
      <p v-if="sheet?.truncated" class="partial" role="note">
        {{ labels.previewTruncatedSheet(XLSX_PREVIEW_MAX_ROWS, XLSX_PREVIEW_MAX_COLUMNS) }}
      </p>
      <TablePreview
        v-if="sheet?.table"
        :key="selected"
        :table="sheet.table"
        :page-size="pageSize"
        :max-height="presentation === 'inline' ? 380 : undefined"
        :arrange="arrange"
      />
      <div v-else class="state">{{ labels.emptyFile }}</div>
    </template>
  </div>
</template>

<style scoped>
.xlsx-artifact {
  min-width: 0;
}
.sheet-tabs {
  display: flex;
  gap: 2px;
  padding: var(--spacing-xs, 4px) var(--spacing-md, 12px) 0;
  overflow-x: auto;
  border-bottom: 1px solid var(--el-border-color-lighter);
}
.sheet-tab {
  flex-shrink: 0;
  padding: 4px 10px;
  border: 0;
  border-bottom: 2px solid transparent;
  background: transparent;
  color: var(--el-text-color-secondary);
  font: inherit;
  font-size: var(--text-sm, 13px);
  cursor: pointer;
}
.sheet-tab.active {
  border-bottom-color: var(--el-color-primary);
  color: var(--el-text-color-primary);
  font-weight: var(--font-semibold, 600);
}
.sheet-tab:focus-visible {
  outline: 2px solid var(--el-color-primary);
  outline-offset: -2px;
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
