<script setup lang="ts">
import { computed, ref, useId, watch } from "vue";
import { ChevronDown, FileText, ArrowUpRight } from "lucide-vue-next";
import type { KnowledgeBacklink } from "@ontomato/contracts/episteme";
import { useKnowledgeLabels } from "./knowledge-links";

const props = defineProps<{ link: KnowledgeBacklink; expanded?: boolean; hideTitle?: boolean }>();
const emit = defineEmits<{ open: [value: { documentId: string; passageId: string; versionId: string }] }>();
const { text, stateLabel, locationLabel } = useKnowledgeLabels();
const expandedLocally = ref(false), contextId = useId();
watch(() => [props.expanded, props.link.id], () => { expandedLocally.value = props.expanded ?? false; }, { immediate: true });
const excerpt = computed(() => {
  const { text: source, quote, quoteStart, quoteEnd } = props.link;
  const start = quoteStart !== undefined && quoteEnd !== undefined && source.slice(quoteStart, quoteEnd) === quote
    ? quoteStart : source.indexOf(quote);
  return start < 0 || !quote ? { before: source, quote: "", after: "" }
    : { before: source.slice(0, start), quote, after: source.slice(start + quote.length) };
});
const open = () => emit("open", { documentId: props.link.documentId, passageId: props.link.passageId, versionId: props.link.versionId });
</script>
<template>
  <article class="knowledge-evidence">
    <header v-if="!hideTitle" class="evidence-heading">
      <FileText :size="16" aria-hidden="true" />
      <strong>{{ link.documentTitle }}</strong>
    </header>
    <div class="evidence-meta">
      <el-tag size="small" effect="light" :type="link.documentState === 'active' ? 'success' : 'info'">{{ stateLabel(link.documentState) }}</el-tag>
      <span>v{{ link.versionNo }}</span>
      <span v-if="locationLabel(link.location)">{{ locationLabel(link.location) }}</span>
      <span :class="{ historical: link.historical }">{{ link.historical ? text('历史版本', 'Historical version') : text('当前版本', 'Current version') }}</span>
    </div>
    <blockquote v-if="!expandedLocally">{{ link.quote }}</blockquote>
    <div v-else :id="contextId" class="evidence-context">
      <p v-for="row in link.context.filter(row => row.position === 'before')" :key="row.id" class="neighbor">{{ row.text }}</p>
      <p class="source-paragraph">{{ excerpt.before }}<mark v-if="excerpt.quote">{{ excerpt.quote }}</mark>{{ excerpt.after }}</p>
      <p v-for="row in link.context.filter(row => row.position === 'after')" :key="row.id" class="neighbor">{{ row.text }}</p>
    </div>
    <footer>
      <el-button class="context-toggle" link :aria-expanded="expandedLocally" :aria-controls="contextId" @click="expandedLocally = !expandedLocally">
        <ChevronDown :size="14" :class="{ rotated: expandedLocally }" aria-hidden="true" />{{ expandedLocally ? text('收起上下文', 'Hide context') : text('展开上下文', 'Show context') }}
      </el-button>
      <el-button class="open-source" link type="primary" @click="open">{{ text('打开原文', 'Open source') }}<ArrowUpRight :size="14" aria-hidden="true" /></el-button>
      <slot />
    </footer>
  </article>
</template>
<style scoped>
.knowledge-evidence { padding-block: var(--spacing-lg); border-bottom: 1px solid var(--el-border-color-lighter); min-width: 0; color: var(--el-text-color-primary); }
.evidence-heading, footer { display: flex; align-items: center; flex-wrap: wrap; gap: var(--spacing-sm); }
.evidence-heading > svg { color: var(--el-text-color-secondary); flex: 0 0 auto; }
.evidence-heading strong { overflow-wrap: anywhere; font-size: var(--text-sm); font-weight: var(--font-semibold); min-width: 0; }
.evidence-meta { display: flex; flex-wrap: wrap; gap: var(--spacing-sm); margin-top: var(--spacing-xs); color: var(--el-text-color-secondary); font-size: var(--text-caption); line-height: var(--leading-base); }
.evidence-meta > span + span::before { content: '·'; margin-inline-end: var(--spacing-sm); }
.historical { color: var(--el-color-warning-text, var(--el-color-warning)); }
blockquote { margin: var(--spacing-md) 0; padding-inline-start: var(--spacing-md); border-inline-start: 2px solid var(--el-border-color); white-space: pre-wrap; overflow-wrap: anywhere; font-size: var(--text-base); line-height: var(--leading-reading); }
.evidence-context { margin-block: var(--spacing-md); padding-inline-start: var(--spacing-md); border-inline-start: 2px solid var(--el-border-color); }
p { margin: var(--spacing-sm) 0; white-space: pre-wrap; overflow-wrap: anywhere; font-size: var(--text-sm); line-height: var(--leading-reading); }
.neighbor { color: var(--el-text-color-secondary); }
mark { background: var(--el-color-warning-light-9); color: inherit; border-radius: var(--radius-xs); padding-inline: 2px; }
footer :deep(.el-button + .el-button) { margin-left: 0; }
footer :deep(.el-button > span) { display: inline-flex; align-items: center; gap: var(--spacing-xs); }
.rotated { transform: rotate(180deg); }
</style>
