<script setup lang="ts">
import type { KnowledgeRetrieval } from "@ontomato/contracts/episteme";
import { useKnowledgeLabels } from "./knowledge-links";
withDefaults(defineProps<{ columns?: 2 | 3; showParentContext?: boolean }>(), { columns: 2, showParentContext: true });
const model = defineModel<KnowledgeRetrieval>({ required: true });
const { text } = useKnowledgeLabels();
</script>
<template>
  <div class="retrieval-settings" :style="{ '--retrieval-columns': columns }">
    <label>{{ text('检索方式', 'Retrieval mode') }}
      <el-select v-model="model.mode" :aria-label="text('检索方式', 'Retrieval mode')">
        <el-option value="hybrid" :label="text('混合检索', 'Hybrid')" />
        <el-option value="keyword" :label="text('关键词检索', 'Keyword')" />
        <el-option value="vector" :label="text('语义检索', 'Semantic')" />
      </el-select>
    </label>
    <label>{{ text('返回片段数', 'Result count') }}<el-input-number v-model="model.topK" controls-position="right" :min="1" :max="50" :precision="0" /></label>
    <label>{{ text('候选片段数', 'Candidate count') }}<el-input-number v-model="model.candidateLimit" controls-position="right" :min="model.topK" :max="50" :precision="0" /></label>
    <el-checkbox v-model="model.rerank" :disabled="model.mode === 'keyword'">{{ text('按相关性重排', 'Rerank by relevance') }}</el-checkbox>
    <label v-if="model.rerank && model.mode !== 'keyword'">{{ text('最低相关性', 'Minimum relevance') }}
      <el-input-number v-model="model.minRelevance" controls-position="right" :min="0" :max="1" :step="0.05" :precision="2" />
    </label>
    <el-checkbox v-if="showParentContext" v-model="model.parentContext">{{ text('包含父段落上下文', 'Include parent context') }}</el-checkbox>
  </div>
</template>
<style scoped>
.retrieval-settings { display: grid; grid-template-columns: repeat(var(--retrieval-columns), minmax(0, 1fr)); gap: var(--spacing-sm) var(--spacing-md); align-items: start; }
.retrieval-settings > :deep(.el-checkbox) { grid-column: 1 / -1; display: inline-flex; align-items: center; margin-inline-end: 0; white-space: normal; height: auto; min-height: 32px; }
@container (max-width: 380px) { .retrieval-settings { grid-template-columns: minmax(0, 1fr); } }
@media (max-width: 600px) { .retrieval-settings { grid-template-columns: repeat(2, minmax(0, 1fr)); } }
.retrieval-settings label { display: grid; gap: var(--spacing-xs); font-size: var(--text-sm); }
.retrieval-settings .el-input-number, .retrieval-settings .el-select { width: 100%; }
</style>
