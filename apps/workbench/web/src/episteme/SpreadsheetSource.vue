<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { TablePreview } from "@ontomato/foundation-ui/preview";
import { useEpistemeText } from "./text";

type Passage = { id: string; text: string; kind?: string; location?: unknown; heading_path?: unknown; structure_json?: unknown };
const props = defineProps<{ passages: Passage[]; activeId?: string }>();
const t = useEpistemeText();
const selected = ref("");
function json(value: unknown): any {
  if (typeof value !== "string") return value;
  try { return JSON.parse(value); } catch { return undefined; }
}
function sheetPath(passage: Passage) {
  return String(json(passage.location)?.path ?? "").split("/row/")[0];
}
const sheets = computed(() => {
  const groups = new Map<string, { id: string; label: string; tables: { id: string; columns: string[]; rows: string[][] }[]; paragraphs: Passage[] }>();
  for (const passage of props.passages) {
    if (!["text", "table"].includes(passage.kind ?? "text")) continue;
    const id = sheetPath(passage);
    if (!id) continue;
    let group = groups.get(id);
    if (!group) {
      const headings = json(passage.heading_path);
      const name = Array.isArray(headings) ? String(headings[0] ?? "") : "";
      group = { id, label: name && !/^xl\/worksheets\//.test(name) ? name : `${t("worksheet")} ${groups.size + 1}`, tables: [], paragraphs: [] };
      groups.set(id, group);
    }
    const data = json(passage.structure_json);
    if (passage.kind === "table" && Array.isArray(data?.headers) && Array.isArray(data?.rows)) {
      group.tables.push({ id: passage.id, columns: data.headers, rows: data.rows });
    } else if (passage.kind === "text") group.paragraphs.push(passage);
  }
  return [...groups.values()];
});
watch([sheets, () => props.activeId], () => {
  const active = props.passages.find(passage => passage.id === props.activeId);
  const path = active && sheetPath(active);
  if (path && sheets.value.some(sheet => sheet.id === path)) selected.value = path;
  else if (!sheets.value.some(sheet => sheet.id === selected.value)) selected.value = sheets.value[0]?.id ?? "";
}, { immediate: true });
const sheet = computed(() => sheets.value.find(item => item.id === selected.value));
</script>

<template>
  <div class="spreadsheet-source">
    <el-select v-model="selected" :aria-label="t('worksheet')">
      <el-option v-for="item in sheets" :key="item.id" :value="item.id" :label="item.label" />
    </el-select>
    <template v-if="sheet">
      <p v-for="passage in sheet.paragraphs" :key="passage.id" class="reading-text">{{ passage.text }}</p>
      <TablePreview v-for="table in sheet.tables" :key="table.id" :table="table" :page-size="20" wrap />
    </template>
    <p v-else>{{ t('noPassages') }}</p>
  </div>
</template>

<style scoped>
.spreadsheet-source { min-width: 0; padding: var(--spacing-md); display: grid; gap: var(--spacing-md); }
.el-select { max-width: 320px; }
:deep(.table-preview-th), :deep(.table-preview-td) { min-width: 140px; }
</style>
