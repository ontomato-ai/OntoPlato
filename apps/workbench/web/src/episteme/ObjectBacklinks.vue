<script setup lang="ts">
import KnowledgeEmptyState from "./KnowledgeEmptyState.vue";
import { computed, onBeforeUnmount, ref, watch } from "vue";
import { ChevronRight, FileText, Search, RefreshCw } from "lucide-vue-next";
import type { KnowledgeBacklink, KnowledgeBacklinks } from "@ontomato/contracts/episteme";
import { nodeApiPost } from "@ontomato/platform-core/utils/api";
import KnowledgeEvidence from "./KnowledgeEvidence.vue";
import { groupBacklinks, useKnowledgeLabels } from "./knowledge-links";

const props = defineProps<{ spaceId: string; className: string; objectId: string; editable?: boolean }>();
const emit = defineEmits<{
  open: [value: { documentId: string; passageId: string; versionId: string }];
  review: [link: KnowledgeBacklink]; alias: [link: KnowledgeBacklink];
}>();
const { text, typeLabel } = useKnowledgeLabels();
const data = ref<KnowledgeBacklinks>(), error = ref(""), loading = ref(false), tab = ref("confirmed");
const filter = ref(""), type = ref(""), sort = ref("asc"), page = ref(1), showContext = ref(false);
const collapsed = ref(new Set<string>());
const canReview = computed(() => props.editable && data.value?.canReview);
const currentLinks = computed(() => (data.value?.links ?? []).filter(link => link.state === (canReview.value ? tab.value : "confirmed")));
const types = computed(() => [...new Set(currentLinks.value.map(link => link.documentType || ""))]);
const links = computed(() => currentLinks.value.filter(link => (!type.value || (link.documentType || "uncategorized") === type.value) &&
  `${link.documentTitle} ${link.text}`.toLocaleLowerCase().includes(filter.value.trim().toLocaleLowerCase())));
const groups = computed(() => groupBacklinks(links.value, sort.value === "desc"));
const pageGroups = computed(() => groups.value.slice((page.value - 1) * 10, page.value * 10));
const allCollapsed = computed(() => pageGroups.value.length > 0 && pageGroups.value.every(group => collapsed.value.has(group.id)));
const count = (state: string) => data.value?.links.filter(link => link.state === state).length ?? 0;
watch([filter, type, sort, tab], () => { page.value = 1; collapsed.value = new Set(); });
watch(tab, () => { type.value = ""; });
function toggleGroup(id: string) {
  const next = new Set(collapsed.value);
  if (next.has(id)) next.delete(id); else next.add(id);
  collapsed.value = next;
}
function toggleGroups() {
  const next = new Set(collapsed.value), expand = allCollapsed.value;
  for (const group of pageGroups.value) { if (expand) next.delete(group.id); else next.add(group.id); }
  collapsed.value = next;
}
let generation = 0;
async function refresh() {
  const current = ++generation;
  data.value = undefined; error.value = ""; loading.value = true;
  try {
    const result = await nodeApiPost("/episteme/object-backlinks", { space_id: props.spaceId, class_name: props.className, object_id: props.objectId });
    if (current === generation) { data.value = result; page.value = Math.min(page.value, Math.max(1, Math.ceil(groups.value.length / 10))); }
  } catch (reason) { if (current === generation) error.value = reason instanceof Error ? reason.message : String(reason); }
  finally { if (current === generation) loading.value = false; }
}
watch(() => [props.spaceId, props.className, props.objectId], () => {
  tab.value = "confirmed"; filter.value = ""; type.value = ""; page.value = 1; showContext.value = false; collapsed.value = new Set();
  void refresh();
}, { immediate: true });
onBeforeUnmount(() => { generation++; });
defineExpose({ refresh });
</script>
<template>
  <section v-loading="loading" class="object-backlinks" :aria-label="text('反向链接', 'Backlinks')" :aria-busy="loading">
    <div class="section-heading">
      <h3>{{ text('反向链接', 'Backlinks') }}</h3>
      <el-button :icon="RefreshCw" :loading="loading" @click="refresh">{{ text('刷新', 'Refresh') }}</el-button>
    </div>
    <div v-if="data" class="identity">
      <div><strong>{{ data.object.label }}</strong><span class="object-id">{{ className }} / {{ objectId }}</span></div>
      <p v-if="data.object.description">{{ data.object.description }}</p>
    </div>
    <el-alert v-if="error" type="error" :title="error" :closable="false" show-icon />
    <template v-if="data">
      <el-tabs v-model="tab">
        <el-tab-pane name="confirmed" :label="`${text('已确认提及', 'Confirmed mentions')} (${count('confirmed')})`" />
        <el-tab-pane v-if="canReview" name="proposed" :label="`${text('候选提及', 'Candidate mentions')} (${count('proposed')})`" />
      </el-tabs>
      <p v-if="tab === 'proposed' && canReview" class="review-hint">{{ text('先核对原句和对象标识，再确认这次提及。添加别名需单独操作。', 'Verify the quotation and object identity before confirming this mention. Add aliases separately.') }}</p>
      <div class="backlink-filters">
        <el-input v-model="filter" :prefix-icon="Search" clearable :placeholder="text('筛选文档或原文', 'Filter documents or source text')" :aria-label="text('筛选反向链接', 'Filter backlinks')" />
        <el-select v-model="type" clearable :placeholder="text('全部类型', 'All types')" :aria-label="text('文档类型', 'Document type')">
          <el-option v-for="item in types" :key="item" :value="item || 'uncategorized'" :label="typeLabel(item)" />
        </el-select>
        <el-select v-model="sort" :aria-label="text('排序', 'Sort order')">
          <el-option value="asc" :label="text('文档名称 ↑', 'Document name ↑')" /><el-option value="desc" :label="text('文档名称 ↓', 'Document name ↓')" />
        </el-select>
      </div>
      <div class="backlink-toolbar">
        <span role="status">{{ groups.length }} {{ text('份文档', 'documents') }} · {{ links.length }} {{ text('处提及', 'mentions') }}</span>
        <div class="display-controls">
          <el-checkbox v-model="showContext">{{ text('展开上下文', 'Show context') }}</el-checkbox>
          <el-button link :disabled="!groups.length" @click="toggleGroups">{{ allCollapsed ? text('展开分组', 'Expand groups') : text('折叠分组', 'Collapse groups') }}</el-button>
        </div>
      </div>
      <section v-for="group in pageGroups" :key="group.id" class="backlink-group">
        <button type="button" class="group-heading" :aria-expanded="!collapsed.has(group.id)" @click="toggleGroup(group.id)">
          <ChevronRight :size="16" :class="{ expanded: !collapsed.has(group.id) }" aria-hidden="true" /><FileText :size="16" aria-hidden="true" />
          <strong>{{ group.title }}</strong><span>{{ group.links.length }} {{ text('处提及', 'mentions') }}</span>
        </button>
        <div v-if="!collapsed.has(group.id)" class="group-evidence">
          <KnowledgeEvidence v-for="link in group.links" :key="link.id" :link="link" hide-title :expanded="showContext" @open="emit('open', $event)">
            <el-button v-if="canReview" class="review-link" link @click="emit('review', link)">{{ text('核对挂载', 'Review link') }}</el-button>
            <el-button v-if="editable && data.canAddAlias && link.state === 'confirmed'" class="add-alias" link @click="emit('alias', link)">{{ text('加入别名', 'Add alias') }}</el-button>
          </KnowledgeEvidence>
        </div>
      </section>
      <KnowledgeEmptyState v-if="!links.length" :description="filter || type ? text('没有匹配的提及', 'No matching mentions') : text('暂无相关提及', 'No mentions yet')">
        <el-button v-if="filter || type" @click="filter = ''; type = ''">{{ text('清除筛选', 'Clear filters') }}</el-button>
      </KnowledgeEmptyState>
      <el-pagination v-if="groups.length > 10" v-model:current-page="page" :page-size="10" :total="groups.length" layout="prev, pager, next" />
    </template>
  </section>
</template>
<style scoped>
.object-backlinks { min-width: 0; container-type: inline-size; }
.section-heading { display: flex; justify-content: space-between; align-items: center; gap: var(--spacing-md); margin-block: var(--spacing-lg) var(--spacing-md); }
h3 { font-size: var(--text-base); font-weight: var(--font-semibold); margin: 0; }
.identity { padding-bottom: var(--spacing-md); font-size: var(--text-sm); line-height: var(--leading-base); }
.identity > div { display: flex; flex-wrap: wrap; align-items: baseline; gap: var(--spacing-sm); }
.identity p { margin: var(--spacing-xs) 0 0; color: var(--el-text-color-secondary); overflow-wrap: anywhere; }
.object-id { color: var(--el-text-color-secondary); overflow-wrap: anywhere; }
.review-hint { font-size: var(--text-sm); color: var(--el-text-color-secondary); line-height: var(--leading-base); margin: 0 0 var(--spacing-md); }
.backlink-filters { display: flex; flex-wrap: wrap; gap: var(--spacing-sm); }
.backlink-filters > .el-input { flex: 1 1 240px; }
.backlink-filters > .el-select { flex: 0 1 156px; }
.backlink-toolbar, .display-controls { display: flex; align-items: center; flex-wrap: wrap; gap: var(--spacing-md); }
.backlink-toolbar { justify-content: space-between; min-height: var(--control-height-lg); margin-block: var(--spacing-sm); color: var(--el-text-color-secondary); font-size: var(--text-caption); }
.backlink-group { border-top: 1px solid var(--el-border-color-lighter); }
.group-heading { display: flex; align-items: center; gap: var(--spacing-sm); padding: var(--spacing-md) var(--spacing-xs); width: 100%; border: 0; background: transparent; color: var(--el-text-color-primary); text-align: start; cursor: pointer; font: inherit; font-size: var(--text-sm); }
.group-heading:hover { background: var(--el-fill-color-light); }
.group-heading:focus-visible { outline: 2px solid var(--el-color-primary); outline-offset: -2px; }
.group-heading svg { flex: 0 0 auto; color: var(--el-text-color-secondary); }
.group-heading .expanded { transform: rotate(90deg); }
.group-heading strong { flex: 1; min-width: 0; overflow-wrap: anywhere; font-weight: var(--font-medium); }
.group-heading > span { flex: 0 0 auto; color: var(--el-text-color-secondary); font-size: var(--text-caption); }
.group-evidence { padding-inline-start: var(--spacing-xl); }
.group-evidence :deep(.knowledge-evidence:last-child) { border-bottom: 0; }
.el-pagination { justify-content: flex-end; margin-top: var(--spacing-lg); }
@container (max-width: 480px) { .backlink-filters > .el-select { flex: 1 1 130px; } .group-evidence { padding-inline-start: var(--spacing-sm); } }
</style>
