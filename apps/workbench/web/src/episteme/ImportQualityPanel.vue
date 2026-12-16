<script setup lang="ts">
import { computed, ref, useId, watch } from "vue";
import { ChevronLeft, ChevronRight, FileText } from "lucide-vue-next";
import KnowledgeDisclosure from "./KnowledgeDisclosure.vue";
import { useKnowledgeLabels } from "./knowledge-links";
import type { KnowledgeChunking } from "@ontomato/contracts/episteme";

type Issue = { code: string; page?: number; ordinal?: number };
type Passage = { text: string; kind?: string; retrieval_text?: string; location?: { page?: number; startLine?: number } };
const props = defineProps<{
  quality: { issues: Issue[]; passages: number; coveredPages?: number; pageCount?: number; estimatedTokens: number; truncated?: boolean };
  passages?: Passage[]; corrections?: KnowledgeChunking["corrections"]; editable?: boolean; truncated?: boolean;
}>();
const emit = defineEmits<{ correction: [ordinal: number, patch: { text?: string; exclude?: boolean }] }>();
const { text } = useKnowledgeLabels();
const correctionId = useId();
const options = computed(() => (props.passages ?? []).map((passage, index) => ({ passage, index })).filter(row => row.passage.kind !== "parent"));
const selected = ref(0);
watch(() => props.passages, () => { selected.value = options.value[0]?.index ?? 0; }, { immediate: true });
const position = computed(() => options.value.findIndex(row => row.index === selected.value));
function move(direction: number) {
  const target = options.value[position.value + direction];
  if (target) selected.value = target.index;
}
const current = computed(() => props.passages?.[selected.value]);
const correction = computed(() => props.corrections?.find(row => row.ordinal === selected.value));
const labels = computed<Record<string, string>>(() => ({
  EMPTY_PAGE: text("未提取到可读内容", "No readable content extracted"),
  OCR_REVIEW: text("OCR 文本建议核对", "Review OCR text"),
  LOW_OCR_CONFIDENCE: text("OCR 置信度较低", "Low OCR confidence"),
  GARBLED_TEXT: text("疑似乱码", "Possible encoding artifacts"),
  SHORT_PASSAGE: text("较短的片段", "Short passage"),
  TABLE_REVIEW: text("核对 PDF 表格布局", "Verify PDF table layout"),
  REPEATED_TEXT: text("重复内容", "Repeated content"),
}));
</script>

<template>
  <section class="import-quality" :aria-label="text('切片预览', 'Chunk preview')">
    <div class="quality-metrics">
      <span><strong>{{ quality.passages }}</strong> {{ text('个片段', 'chunks') }}</span>
      <span v-if="quality.pageCount">{{ text('已解析页', 'Pages covered') }} <strong>{{ quality.coveredPages }} / {{ quality.pageCount }}</strong></span>
      <span>{{ text('估计词元', 'Estimated tokens') }} <strong>{{ quality.estimatedTokens }}</strong></span>
    </div>
    <KnowledgeDisclosure v-if="quality.issues.length" :title="text('质量提示', 'Quality findings')" :count="String(quality.issues.length) + (quality.truncated ? '+' : '')">
      <ul class="quality-issues">
        <li v-for="(issue, index) in quality.issues.slice(0, 20)" :key="index">
          <el-button v-if="passages && issue.ordinal !== undefined && issue.ordinal < passages.length" link type="primary" @click="selected = issue.ordinal">
            {{ text('片段', 'Chunk') }} {{ issue.ordinal + 1 }}
          </el-button>
          <span v-if="issue.page" class="issue-location">{{ text('页', 'Page') }} {{ issue.page }}</span>
          <span>{{ labels[issue.code] ?? issue.code }}</span>
        </li>
      </ul>
      <p v-if="quality.issues.length > 20" class="preview-hint">{{ text('此处展示前 20 条提示。', 'Showing the first 20 findings.') }}</p>
    </KnowledgeDisclosure>
    <template v-if="current">
      <div class="preview-toolbar">
        <div class="preview-identity"><FileText :size="16" aria-hidden="true" /><span>{{ text('原文片段', 'Source chunk') }}</span></div>
        <div class="preview-navigation">
          <el-button class="preview-step" :disabled="position <= 0" :aria-label="text('上一个片段', 'Previous chunk')" @click="move(-1)"><ChevronLeft :size="16" /></el-button>
          <el-select v-model="selected" class="preview-select" :aria-label="text('预览片段', 'Preview chunk')">
            <el-option v-for="row in options" :key="row.index" :value="row.index" :label="text('片段', 'Chunk') + ' ' + (row.index + 1) + (row.passage.location?.page ? ' · ' + text('页', 'Page') + ' ' + row.passage.location.page : '')" />
          </el-select>
          <el-button class="preview-step" :disabled="position >= options.length - 1" :aria-label="text('下一个片段', 'Next chunk')" @click="move(1)"><ChevronRight :size="16" /></el-button>
        </div>
      </div>
      <p v-if="truncated" class="preview-hint">{{ text('仅预览前 100 个片段。', 'Preview shows the first 100 chunks.') }}</p>
      <div class="source-excerpt" tabindex="0" role="region" :aria-label="text('原文片段', 'Source chunk')">{{ current.text }}</div>
      <div class="source-location">
        <span v-if="current.location?.startLine">{{ text('起始行', 'Start line') }} {{ current.location.startLine }}</span>
        <span>{{ current.text.length }} {{ text('字符', 'characters') }}</span>
      </div>
      <div v-if="editable" class="correction-fields">
        <el-checkbox :model-value="correction?.exclude ?? false" @update:model-value="(value: unknown) => emit('correction', selected, { exclude: Boolean(value) })">
          {{ text('从检索结果中排除此片段', 'Exclude this chunk from retrieval') }}
        </el-checkbox>
        <label :for="correctionId" class="correction-label">{{ text('校正文本', 'Corrected text') }} <span>{{ text('可选', 'Optional') }}</span></label>
        <el-input
:id="correctionId" type="textarea" :model-value="correction?.text ?? ''" maxlength="16000" :rows="3" resize="vertical" :disabled="correction?.exclude"
          :placeholder="text('修正识别错误，原文仍会保留', 'Correct recognition errors; the original will be retained')" @update:model-value="(value: string) => emit('correction', selected, { text: value || undefined })" />
      </div>
    </template>
  </section>
</template>

<style scoped>
.import-quality { display: grid; gap: var(--spacing-md); min-width: 0; color: var(--el-text-color-regular); container-type: inline-size; }
.quality-metrics { display: flex; flex-wrap: wrap; gap: var(--spacing-xs) var(--spacing-lg); color: var(--el-text-color-secondary); font-size: var(--text-xs); line-height: var(--leading-base); }
.quality-metrics strong { color: var(--el-text-color-primary); font-weight: var(--font-medium); font-variant-numeric: tabular-nums; }
.quality-issues { list-style: none; padding: 0; margin: 0; max-height: 200px; overflow-y: auto; }
.quality-issues li { display: flex; align-items: baseline; flex-wrap: wrap; gap: var(--spacing-sm); padding-block: var(--spacing-xs); font-size: var(--text-sm); }
.quality-issues .el-button { height: auto; padding: 0; font-size: inherit; }
.issue-location, .source-location, .preview-hint { color: var(--el-text-color-secondary); font-size: var(--text-xs); }
.preview-hint { margin: 0; line-height: var(--leading-base); }
.preview-toolbar, .preview-identity, .preview-navigation { display: flex; align-items: center; gap: var(--spacing-sm); min-width: 0; }
.preview-toolbar { justify-content: space-between; flex-wrap: wrap; }
.preview-identity { font-size: var(--text-sm); font-weight: var(--font-medium); }
.preview-identity svg { color: var(--el-text-color-secondary); }
.preview-navigation { flex: 0 1 252px; width: 252px; max-width: 100%; }
.preview-select.el-select { flex: 1 1 0%; width: 0; min-width: 0; }
.preview-step.el-button { width: 32px; padding: 0; flex-shrink: 0; margin: 0; }
.source-excerpt { white-space: pre-wrap; overflow-wrap: anywhere; max-height: 240px; overflow: auto; padding: var(--spacing-md); margin: 0; border: 1px solid var(--el-border-color-light); border-radius: var(--radius-sm); background: var(--el-fill-color-lighter); font-size: var(--text-sm); line-height: var(--leading-reading); }
.source-excerpt:focus-visible { outline: 2px solid var(--el-color-primary); outline-offset: 2px; }
.source-location { display: flex; gap: var(--spacing-md); margin-top: calc(-1 * var(--spacing-sm)); font-variant-numeric: tabular-nums; }
.correction-fields { display: grid; gap: var(--spacing-sm); min-width: 0; }
.correction-fields :deep(.el-checkbox) { margin: 0; height: auto; min-height: 32px; white-space: normal; }
.correction-label { color: var(--el-text-color-regular); font-size: var(--text-sm); }
.correction-label span { color: var(--el-text-color-secondary); font-size: var(--text-xs); margin-inline-start: var(--spacing-xs); }
@container (max-width: 380px) { .preview-navigation { width: 100%; } .preview-select.el-select { flex: 1; width: 0; } }
</style>
