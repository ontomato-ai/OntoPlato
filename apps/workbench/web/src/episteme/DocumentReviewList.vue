<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { ChevronDown, ArrowUpRight } from "lucide-vue-next";
import ObjectPicker, { type KnowledgeObjectType } from "./ObjectPicker.vue";
import KnowledgeEmptyState from "./KnowledgeEmptyState.vue";
import { useEpistemeText, type EpistemeTextKey } from "./text";
import { useKnowledgeLabels } from "./knowledge-links";

type ReviewRow = Record<string, any>;
const props = defineProps<{
  readonly?: boolean;
  rows: ReviewRow[];
  passages: ReviewRow[];
  busy: boolean;
  request: (path: string, body?: unknown, signal?: AbortSignal) => Promise<any>;
}>();
const emit = defineEmits<{ review: [row: ReviewRow, state: "confirmed" | "rejected"]; source: [id: string]; error: [message: string] }>();
const t = useEpistemeText(), { text } = useKnowledgeLabels();
const pageSize = 20, page = ref(1), expanded = ref("");
const types = ref<KnowledgeObjectType[]>([]), typesLoading = ref(false), typesError = ref(""), reload = ref(0);
const body = ref<HTMLElement>();
const passageById = computed(() => new Map(props.passages.map(row => [row.id, row])));
const pages = computed(() => Math.max(1, Math.ceil(props.rows.length / pageSize)));
const shown = computed(() => props.rows.slice((page.value - 1) * pageSize, page.value * pageSize));
const key = (row: ReviewRow) => `${row.kind}:${row.id}`;
const summary = (row: ReviewRow) => row.kind === "mention"
  ? [row.target_class, row.target_id].filter(Boolean).join(" · ") || t("mention")
  : [row.subject_class, row.subject_id, `${row.predicate}: ${row.value_json || row.object_id || ""}`].filter(Boolean).join(" · ");
const sourceText = (row: ReviewRow) => String(passageById.value.get(row.passage_id)?.text ?? "");
watch(pages, count => { page.value = Math.min(page.value, count); });
watch([shown, page], ([rows, currentPage], [, previousPage]) => {
  const changedPage = currentPage !== previousPage;
  if (changedPage || !rows.some(row => key(row) === expanded.value)) expanded.value = rows[0] ? key(rows[0]) : "";
  if (changedPage && body.value) body.value.scrollTop = 0;
}, { immediate: true });
watch([() => props.request, reload], async (_, __, onCleanup) => {
  const abort = new AbortController(); onCleanup(() => abort.abort());
  typesLoading.value = true; typesError.value = "";
  try {
    const result = await props.request("/object-types", undefined, abort.signal);
    if (!abort.signal.aborted) types.value = result;
  } catch (reason) { if (!abort.signal.aborted) typesError.value = reason instanceof Error ? reason.message : String(reason); }
  finally { if (!abort.signal.aborted) typesLoading.value = false; }
}, { immediate: true });
</script>

<template>
  <section class="review-list" :aria-label="t('review')">
    <KnowledgeEmptyState v-if="!rows.length" :description="t('noReview')" :hint="t('noReviewHint')" />
    <template v-else>
      <header class="review-list-toolbar"><span>{{ text(`共 ${rows.length} 项 · 当前 ${(page - 1) * pageSize + 1}–${Math.min(page * pageSize, rows.length)} 项`, `${rows.length} items · Showing ${(page - 1) * pageSize + 1}–${Math.min(page * pageSize, rows.length)}`) }}</span></header>
      <div ref="body" class="review-list-body">
        <article v-for="(row, index) in shown" :key="key(row)" class="review-item" :data-review-id="row.id">
          <button class="review-item-heading" :aria-expanded="expanded === key(row)" :disabled="busy" @click="expanded = expanded === key(row) ? '' : key(row)">
            <span class="review-number">{{ (page - 1) * pageSize + index + 1 }}</span>
            <span class="review-item-title"><strong>{{ t(row.kind === 'mention' ? 'mention' : 'claim') }}</strong><span>{{ summary(row) }}</span></span>
            <el-tag v-if="row.state !== 'proposed'" type="warning" effect="light" size="small">{{ t(row.state as EpistemeTextKey) }}</el-tag>
            <ChevronDown :size="16" :class="{ expanded: expanded === key(row) }" />
          </button>
          <div v-if="expanded === key(row)" class="review-item-editor">
            <div v-if="sourceText(row)" class="review-source"><p>{{ sourceText(row) }}</p><button class="review-source-link" @click="emit('source', row.passage_id)">{{ text('定位原文', 'Locate source') }}<ArrowUpRight :size="13" /></button></div>
            <template v-if="row.kind === 'mention'">
              <el-alert v-if="typesError" :title="typesError" type="error" :closable="false"><el-button link @click="reload++">{{ text('重试', 'Retry') }}</el-button></el-alert>
              <el-form v-loading="typesLoading" label-position="top" :disabled="readonly || busy || typesLoading || !!typesError"><ObjectPicker v-model:class-name="row.target_class" v-model:object-id="row.target_id" v-model:property-name="row.property_name" :object-types="types" lazy show-property @error="emit('error', $event)" /></el-form>
            </template>
            <p v-else class="review-claim">{{ summary(row) }}</p>
            <div v-if="!readonly" class="review-actions"><el-button type="primary" :disabled="busy || ['needs_recheck', 'evidence_lost'].includes(row.state) || row.kind === 'mention' && (!row.target_class || !row.target_id || typesLoading || !!typesError)" @click="emit('review', row, 'confirmed')">{{ t('confirmed') }}</el-button><el-button :disabled="busy" @click="emit('review', row, 'rejected')">{{ t('reject') }}</el-button></div>
          </div>
        </article>
      </div>
      <footer v-if="rows.length > pageSize" class="review-list-pagination"><el-pagination v-model:current-page="page" :disabled="busy" :page-size="pageSize" :total="rows.length" :pager-count="5" layout="prev, pager, next" /></footer>
    </template>
  </section>
</template>

<style scoped>
.review-list { display: flex; flex: 1; flex-direction: column; min-width: 0; min-height: 0; }
.review-list-toolbar { flex-shrink: 0; padding: var(--spacing-md) var(--spacing-lg); color: var(--el-text-color-secondary); font-size: var(--text-xs); border-bottom: 1px solid var(--el-border-color-lighter); }
.review-list-body { flex: 1; min-height: 0; overflow: auto; }
.review-item { border-bottom: 1px solid var(--el-border-color-lighter); }
.review-item-heading { display: flex; align-items: center; gap: var(--spacing-md); width: 100%; padding: var(--spacing-lg); border: 0; background: transparent; color: inherit; font: inherit; text-align: start; cursor: pointer; }
.review-item-heading:hover { background: var(--el-fill-color-light); }
.review-item-heading:focus-visible { outline: 2px solid var(--el-color-primary); outline-offset: -2px; }
.review-item-heading:disabled { cursor: default; }
.review-number { flex-shrink: 0; color: var(--el-text-color-secondary); font-size: var(--text-xs); font-variant-numeric: tabular-nums; }
.review-item-title { display: grid; flex: 1; min-width: 0; gap: var(--spacing-xs); }
.review-item-title strong { font-size: var(--text-sm); font-weight: var(--font-medium); }
.review-item-title > span { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-size: var(--text-xs); color: var(--el-text-color-secondary); }
.review-item-heading > svg { flex-shrink: 0; color: var(--el-text-color-secondary); }
.expanded { transform: rotate(180deg); }
.review-item-editor { padding: 0 var(--spacing-lg) var(--spacing-lg); }
.review-source { margin-bottom: var(--spacing-lg); padding: var(--spacing-md); border-radius: var(--radius-sm); background: var(--el-fill-color-light); }
.review-source p, .review-claim { white-space: pre-wrap; overflow-wrap: anywhere; font-size: var(--text-sm); line-height: var(--leading-reading); margin: 0; }
.review-source p { max-height: 160px; overflow: auto; }
.review-source-link { display: inline-flex; gap: var(--spacing-xs); align-items: center; margin-top: var(--spacing-sm); padding: 0; border: 0; background: none; color: var(--el-color-primary); font: inherit; font-size: var(--text-xs); cursor: pointer; }
.review-actions { display: flex; flex-wrap: wrap; gap: var(--spacing-sm); margin-top: var(--spacing-lg); }
.review-actions > .el-button + .el-button { margin-left: 0; }
.review-list-pagination { display: flex; justify-content: center; flex-shrink: 0; padding: var(--spacing-sm); border-top: 1px solid var(--el-border-color-lighter); }
</style>
