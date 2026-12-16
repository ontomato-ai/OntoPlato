<script setup lang="ts">
import { computed, ref } from "vue";
import { knowledgeChunkingSchema, type KnowledgeChunking } from "@ontomato/contracts/episteme";
import { useKnowledgeLabels } from "./knowledge-links";
const model = defineModel<KnowledgeChunking>({ required: true });
const { text } = useKnowledgeLabels();
const presets = {
  policy: { strategy: "parent-child", maxLength: 500, overlap: 80 },
  manual: { strategy: "parent-child", maxLength: 900, overlap: 120 },
  faq: { strategy: "paragraph", maxLength: 500, overlap: 0 },
  table: { strategy: "paragraph", maxLength: 1600, overlap: 0 },
} as const;
const selectedPreset = ref<keyof typeof presets | "custom">("custom");
const preset = computed(() => {
  if (selectedPreset.value === "custom") return "custom";
  const value = presets[selectedPreset.value];
  return value.strategy === (model.value.strategy ?? "paragraph") && value.maxLength === model.value.maxLength && value.overlap === model.value.overlap ? selectedPreset.value : "custom";
});
function applyPreset(value: string) {
  if (!(value in presets)) return;
  selectedPreset.value = value as keyof typeof presets;
  model.value = knowledgeChunkingSchema.parse({ ...model.value, ...presets[value as keyof typeof presets] });
}
</script>

<template>
  <div class="chunk-settings">
    <div class="chunk-fields">
      <el-form-item :label="text('分段模板', 'Chunking preset')">
        <el-select :model-value="preset" :aria-label="text('分段模板', 'Chunking preset')" @change="applyPreset">
          <el-option value="policy" :label="text('制度与规程', 'Policies and procedures')" />
          <el-option value="manual" :label="text('长篇手册', 'Long manuals')" />
          <el-option value="faq" :label="text('常见问题', 'FAQ')" />
          <el-option value="table" :label="text('表格与登记', 'Tables and registers')" />
          <el-option value="custom" :label="text('自定义', 'Custom')" disabled />
        </el-select>
      </el-form-item>
      <el-form-item :label="text('分段方式', 'Chunking strategy')">
        <el-select v-model="model.strategy" :aria-label="text('分段方式', 'Chunking strategy')">
          <el-option value="paragraph" :label="text('按段落', 'Paragraphs')" />
          <el-option value="parent-child" :label="text('父子分段', 'Parent-child')" />
        </el-select>
      </el-form-item>
      <el-form-item :label="text('切片长度（字符）', 'Chunk length (characters)')">
        <el-input-number v-model="model.maxLength" controls-position="right" :min="200" :max="16000" :step="100" :precision="0" :aria-label="text('切片长度（字符）', 'Chunk length (characters)')" />
      </el-form-item>
      <el-form-item :label="text('重叠长度（字符）', 'Overlap (characters)')">
        <el-input-number v-model="model.overlap" controls-position="right" :min="0" :max="Math.min(2000, (model.maxLength ?? 1600) - 1)" :step="50" :precision="0" :aria-label="text('重叠长度（字符）', 'Overlap (characters)')" />
      </el-form-item>
    </div>
    <p class="chunk-hint">{{ text('保留标题、段落和来源位置。父子分段用较小片段匹配问题，再提供完整段落作为上下文。', 'Retains headings, paragraphs and source locations. Parent-child mode matches smaller chunks and provides their parent as context.') }}</p>
    <el-form-item :label="text('检索文本清理', 'Retrieval text cleanup')">
      <div class="chunk-cleanup">
        <el-checkbox v-model="model.cleanWhitespace">{{ text('合并多余空白', 'Combine extra whitespace') }}</el-checkbox>
        <el-checkbox v-model="model.removeRepeatedHeaders">{{ text('排除重复页眉页脚', 'Exclude repeated headers and footers') }}</el-checkbox>
      </div>
    </el-form-item>
    <p class="chunk-hint">{{ text('清理和校正仅用于检索，原文及引用位置保持不变。设置只应用于本次新版本。', 'Cleanup and corrections affect retrieval; the original text and citations stay intact. Settings apply to this new version.') }}</p>
  </div>
</template>

<style scoped>
.chunk-settings { display: grid; gap: var(--spacing-md); min-width: 0; container-type: inline-size; }
.chunk-fields { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: var(--spacing-md) var(--spacing-lg); }
.chunk-fields :deep(.el-form-item) { min-width: 0; margin: 0; }
.chunk-fields .el-select, .chunk-fields .el-input-number { width: 100%; }
.chunk-cleanup { display: flex; flex-wrap: wrap; gap: var(--spacing-xs) var(--spacing-lg); }
.chunk-cleanup :deep(.el-checkbox) { margin-inline-end: 0; height: auto; min-height: 32px; white-space: normal; }
.chunk-hint { margin: 0; color: var(--el-text-color-secondary); font-size: var(--text-xs); line-height: var(--leading-base); }
@container (max-width: 380px) { .chunk-fields { grid-template-columns: minmax(0, 1fr); } }
</style>
