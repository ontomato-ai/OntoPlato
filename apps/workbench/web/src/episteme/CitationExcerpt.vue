<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { ChevronDown, ArrowUpRight } from "lucide-vue-next";
import { MarkdownView } from "@ontomato/foundation-ui/markdown";
import StructuredTable from "./StructuredTable.vue";
import { useEpistemeText } from "./text";
import { passageDisplayText } from "./passage-display-text";
import { useKnowledgeLabels } from "./knowledge-links";

interface Passage { id: string; text: string; heading_path?: string; kind?: string; structure_json?: string; location?: unknown }
const props = defineProps<{ passages: Passage[]; selectedId: string; markdown: boolean; image?: string; frameLocation?: string }>();
const emit = defineEmits<{ source: [] }>();
const t = useEpistemeText(), { text } = useKnowledgeLabels(), expanded = ref(false);
watch(() => props.selectedId, () => { expanded.value = false; });
const selected = computed(() => props.passages.find(row => row.id === props.selectedId));
const title = computed(() => {
  try { const path = JSON.parse(selected.value?.heading_path || "[]"); return Array.isArray(path) ? path.at(-1) || "" : ""; }
  catch { return ""; }
});
const neighbors = computed(() => {
  const index = props.passages.findIndex(row => row.id === props.selectedId);
  if (index < 0) return [];
  const substantive = (row: Passage) => !props.markdown || !/^#{1,6}\s/.test(row.text.trim());
  const before = props.passages.slice(0, index).filter(substantive).at(-1);
  const after = props.passages.slice(index + 1).find(substantive);
  return [before && { ...before, position: "before" }, after && { ...after, position: "after" }].filter(row => !!row);
});
</script>

<template>
  <div class="citation-excerpt">
    <template v-if="selected">
      <h2 v-if="title" class="excerpt-heading">{{ title }}</h2>
      <article class="passage citation-focus" data-selected="true">
        <figure v-if="image" class="excerpt-frame">
          <img :src="image" class="excerpt-image" :alt="t('source')" />
          <figcaption v-if="frameLocation">{{ text("视频画面", "Video frame") }} · {{ frameLocation }}</figcaption>
        </figure>
        <StructuredTable v-if="selected.kind === 'table' && selected.structure_json && selected.structure_json !== 'null'" :value="selected.structure_json" />
        <MarkdownView v-else-if="markdown" :content="selected.text" />
        <p v-else class="excerpt-text">{{ passageDisplayText(selected) }}</p>
      </article>
      <div class="excerpt-actions">
        <button v-if="neighbors.length" class="excerpt-action" :aria-expanded="expanded" @click="expanded = !expanded"><ChevronDown :size="14" :class="{ expanded }" />{{ expanded ? t('hideContext') : t('showContext') }}</button>
        <button class="excerpt-action" @click="emit('source')">{{ t('openSource') }}<ArrowUpRight :size="14" /></button>
      </div>
      <section v-if="expanded" class="excerpt-context" :aria-label="t('context')">
        <article v-for="row in neighbors" :key="row.id" class="context-passage">
          <span class="context-label">{{ row.position === 'before' ? t('precedingContext') : t('followingContext') }}</span>
          <MarkdownView v-if="markdown" :content="row.text" />
          <p v-else class="excerpt-text">{{ passageDisplayText(row) }}</p>
        </article>
      </section>
    </template>
    <div v-else class="citation-missing"><p>{{ t('citationUnavailable') }}</p><button class="excerpt-action" @click="emit('source')">{{ t('openSource') }}<ArrowUpRight :size="14" /></button></div>
  </div>
</template>

<style scoped>
.citation-excerpt { padding: var(--spacing-lg) var(--page-gutter); min-width: 0; }
.excerpt-heading { margin: 0 0 var(--spacing-md); font-size: var(--text-base); font-weight: var(--font-semibold); line-height: 1.5; }
.citation-focus { padding: var(--spacing-md) var(--spacing-lg); border: 0; border-inline-start: 2px solid var(--el-color-primary); border-radius: 0 var(--radius-sm) var(--radius-sm) 0; background: var(--el-color-primary-light-9); box-sizing: border-box; }
.excerpt-text { white-space: pre-wrap; overflow-wrap: anywhere; margin: 0; font-size: var(--text-reading, 15px); line-height: var(--leading-reading, 26px); }
.excerpt-frame { margin: 0 0 var(--spacing-md); }
.excerpt-image { display: block; max-width: 100%; max-height: 320px; object-fit: contain; }
.excerpt-frame figcaption { margin-top: var(--spacing-xs); color: var(--el-text-color-secondary); font-size: var(--text-xs); }
.excerpt-actions { display: flex; flex-wrap: wrap; gap: var(--spacing-lg); margin-top: var(--spacing-sm); }
.excerpt-action { display: inline-flex; align-items: center; gap: var(--spacing-xs); border: 0; background: transparent; padding: 4px 0; font: inherit; font-size: var(--text-sm); color: var(--el-text-color-secondary); cursor: pointer; }
.excerpt-action:hover { color: var(--el-color-primary); }
.excerpt-action:focus-visible { outline: 2px solid var(--el-color-primary); outline-offset: 2px; }
.expanded { transform: rotate(180deg); }
.excerpt-context { display: grid; gap: var(--spacing-lg); margin-top: var(--spacing-md); padding-top: var(--spacing-md); border-top: 1px solid var(--el-border-color-lighter); }
.context-passage { min-width: 0; }
.context-label, .citation-missing { color: var(--el-text-color-secondary); font-size: var(--text-sm); }
.context-label { display: block; margin-bottom: var(--spacing-sm); }
.citation-excerpt :deep(.markdown-view) { --ms-leading-body: 1.65; --ms-flow-paragraph-y: 6px; --ms-flow-list-y: 6px; --ms-flow-list-item-y: 3px; }
.citation-excerpt :deep(.markdown-view :is(p, ul, ol, blockquote):first-child) { margin-top: 0; }
.citation-excerpt :deep(.markdown-view :is(p, ul, ol, blockquote):last-child) { margin-bottom: 0; }
</style>
