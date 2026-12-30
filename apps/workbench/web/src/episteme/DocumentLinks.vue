<script setup lang="ts">
import DocumentRelations from "./DocumentRelations.vue";
import { KnowledgeEmptyState } from "./knowledge";
import { PlatformTabs } from "@ontomato/platform-shell";
import { computed, nextTick, onBeforeUnmount, ref, watch } from "vue";
import { ArrowRight, FileText, Network, List, Search, Box, ChevronRight } from "lucide-vue-next";
import { KnowledgeEvidence, groupBacklinks, useKnowledgeLabels } from "./knowledge";
import type { KnowledgeBacklink, KnowledgeBacklinks, KnowledgeLinkedObject } from "@ontomato/contracts/episteme";
import { useEpistemeText } from "./text";

const props = defineProps<{ documentId: string; documentTitle: string; versionId: string; spaceId: string; editable?: boolean; request: (path: string, body?: unknown) => Promise<any> }>();
const emit = defineEmits<{ openDocument: [id: string]; open: [value: { documentId: string; passageId: string; versionId: string }] }>();
const t = useEpistemeText(), { text, typeLabel } = useKnowledgeLabels();
const objects = ref<KnowledgeLinkedObject[]>([]), selected = ref<KnowledgeLinkedObject>();
const related = ref<KnowledgeBacklink[]>([]), target = ref(""), type = ref(""), objectQuery = ref(""), documentQuery = ref("");
const loading = ref(false), expanding = ref(false), error = ref(""), layout = ref("graph");
const objectPage = ref(1), documentPage = ref(1), evidence = ref<HTMLElement>(), hovered = ref("");
let generation = 0, expansion = 0;
const identity = (object: KnowledgeLinkedObject) => JSON.stringify([object.className, object.objectId]);
const filteredObjects = computed(() => objects.value.filter(object => `${object.label} ${object.className} ${object.objectId} ${object.description}`.toLocaleLowerCase().includes(objectQuery.value.trim().toLocaleLowerCase())));
const shownObjects = computed(() => filteredObjects.value.slice((objectPage.value - 1) * 8, objectPage.value * 8));
const documents = computed(() => groupBacklinks(related.value.filter(link => (!type.value || (link.documentType || "uncategorized") === type.value) &&
  `${link.documentTitle} ${link.text}`.toLocaleLowerCase().includes(documentQuery.value.trim().toLocaleLowerCase()))));
const shownDocuments = computed(() => documents.value.slice((documentPage.value - 1) * 8, documentPage.value * 8));
const types = computed(() => [...new Set(related.value.map(link => link.documentType || ""))].sort());
const documentCount = (kind: string) => new Set(related.value.filter(link => (link.documentType || "uncategorized") === kind).map(link => link.documentId)).size;
const selectedLinks = computed(() => documents.value.find(row => row.id === target.value)?.links ?? []);
const height = computed(() => Math.max(240, Math.max(shownObjects.value.length, shownDocuments.value.length) * 76));
const y = (index: number, count: number) => (index + 0.5) * height.value / count;
const selectedY = computed(() => y(shownObjects.value.indexOf(selected.value!), shownObjects.value.length));
const curve = (x1: number, y1: number, x2: number, y2: number) => `M ${x1} ${y1} C ${(x1 + x2) / 2} ${y1}, ${(x1 + x2) / 2} ${y2}, ${x2} ${y2}`;
function clearSelection() { expansion++; selected.value = undefined; related.value = []; target.value = ""; expanding.value = false; }
async function load() {
  const current = ++generation; clearSelection();
  objects.value = []; error.value = ""; objectQuery.value = ""; documentQuery.value = ""; type.value = ""; objectPage.value = 1; documentPage.value = 1; loading.value = true;
  try {
    const result = await props.request("/document-links", { document_id: props.documentId, version_id: props.versionId });
    if (current === generation) objects.value = result.objects;
  } catch (reason) { if (current === generation) error.value = reason instanceof Error ? reason.message : String(reason); }
  finally { if (current === generation) loading.value = false; }
}
watch(() => [props.documentId, props.versionId, props.spaceId], load, { immediate: true });
watch(objectQuery, () => { objectPage.value = 1; });
watch(shownObjects, () => { if (selected.value && !shownObjects.value.includes(selected.value)) clearSelection(); });
watch([type, documentQuery], () => { documentPage.value = 1; });
watch(shownDocuments, () => { if (!shownDocuments.value.some(document => document.id === target.value)) target.value = ""; });
async function expand(object: KnowledgeLinkedObject) {
  const current = ++expansion;
  selected.value = object; related.value = []; target.value = ""; error.value = ""; expanding.value = true; type.value = ""; documentQuery.value = ""; documentPage.value = 1;
  try {
    const result: KnowledgeBacklinks = await props.request("/object-backlinks", { space_id: props.spaceId, class_name: object.className, object_id: object.objectId });
    if (current === expansion) related.value = result.links.filter(link => link.state === "confirmed" && link.documentId !== props.documentId);
  } catch (reason) { if (current === expansion) error.value = reason instanceof Error ? reason.message : String(reason); }
  finally { if (current === expansion) expanding.value = false; }
}
async function selectDocument(id: string, reveal = false) {
  target.value = id;
  if (reveal) { await nextTick(); evidence.value?.scrollIntoView({ block: "nearest", behavior: "smooth" }); }
}
onBeforeUnmount(() => { generation++; expansion++; });
</script>
<template>
  <section v-loading="loading" class="document-links" :aria-busy="loading || expanding">
    <DocumentRelations :document-id="documentId" :space-id="spaceId" :editable="editable" :request="request" @open="emit('openDocument', $event)" />
    <header class="connections-heading">
      <div><h2>{{ text('通过对象发现关联', 'Discover connections through objects') }}</h2><p class="hint">{{ t('localGraphHint') }}</p></div>
      <PlatformTabs class="connection-views" :active-id="layout" :label="text('关系展示方式', 'Connection view')" variant="segmented" :tabs="[{ id: 'graph', label: text('关系图', 'Graph'), icon: Network }, { id: 'list', label: text('列表', 'List'), icon: List }]" @select="layout = $event" />
    </header>
    <el-alert v-if="error" type="error" :title="error" :closable="false" show-icon>
      <el-button link @click="selected ? expand(selected) : load()">{{ text('重试', 'Retry') }}</el-button>
    </el-alert>
    <KnowledgeEmptyState v-if="!loading && !error && !objects.length" :description="t('noConfirmedLinks')" :hint="text('在待审内容中确认对象提及后，即可沿对象发现相关文档。', 'Confirm an object mention in Review to discover documents through that object.')"></KnowledgeEmptyState>
    <template v-if="objects.length">
      <div class="connections-toolbar">
        <el-input v-model="objectQuery" clearable :prefix-icon="Search" :placeholder="text('查找对象名称、类型或标识', 'Find an object by name, type or ID')" :aria-label="text('筛选关联对象', 'Filter linked objects')" />
        <span class="connection-count" role="status">{{ filteredObjects.length }} {{ t('linkedObjects') }}<template v-if="selected"> · {{ documents.length }} {{ t('relatedDocuments') }}</template></span>
      </div>
      <div v-if="selected" class="related-filters">
        <div class="type-filters" :aria-label="text('文档类型', 'Document type')">
          <button type="button" :aria-pressed="type === ''" @click="type = ''">{{ text('全部类型', 'All types') }} <span>{{ new Set(related.map(link => link.documentId)).size }}</span></button>
          <button v-for="kind in types" :key="kind" type="button" :aria-pressed="type === (kind || 'uncategorized')" @click="type = kind || 'uncategorized'">{{ typeLabel(kind) }} <span>{{ documentCount(kind || 'uncategorized') }}</span></button>
        </div>
        <el-input v-model="documentQuery" clearable :prefix-icon="Search" :placeholder="text('筛选相关文档或原文', 'Filter related documents or text')" :aria-label="text('筛选相关文档', 'Filter related documents')" />
      </div>
      <div class="connection-path">
        <FileText :size="15" aria-hidden="true" /><span :data-tooltip="documentTitle">{{ documentTitle }}</span><ArrowRight :size="14" aria-hidden="true" /><Box :size="15" aria-hidden="true" />
        <strong>{{ selected?.label || text('选择一个对象', 'Choose an object') }}</strong>
        <template v-if="target"><ArrowRight :size="14" aria-hidden="true" /><span>{{ documents.find(document => document.id === target)?.title }}</span></template>
      </div>
      <div :class="['connections-content', { 'list-layout': layout === 'list' }]">
        <div v-if="layout === 'graph'" class="graph-scroll">
          <div class="column-labels"><span>{{ t('sourceDocument') }}</span><span>{{ text('已确认提及的对象', 'Confirmed object mentions') }}</span><span>{{ text('相关有效文档', 'Related effective documents') }}</span></div>
          <div class="graph" :style="{ '--graph-height': `${height}px` }">
            <svg :viewBox="`0 0 1000 ${height}`" preserveAspectRatio="none" :aria-label="text('文档与对象之间的提及关系', 'Mentions connecting documents and objects')">
              <g v-for="(object, index) in shownObjects" :key="identity(object)" :class="{ active: selected === object, hovered: hovered === identity(object) }">
                <path class="edge-line" :d="curve(260, height / 2, 370, y(index, shownObjects.length))" />
                <path class="edge-hit" :d="curve(260, height / 2, 370, y(index, shownObjects.length))" role="button" tabindex="0" :aria-label="`${t('connectionEvidence')} · ${object.label}`" @click="expand(object)" @keydown.enter.prevent="expand(object)" @keydown.space.prevent="expand(object)" />
              </g>
              <g v-for="(document, index) in shownDocuments" :key="document.id" :class="{ active: target === document.id, hovered: hovered === document.id }">
                <path class="edge-line" :d="curve(630, selectedY, 740, y(index, shownDocuments.length))" />
                <path class="edge-hit" :d="curve(630, selectedY, 740, y(index, shownDocuments.length))" role="button" tabindex="0" :aria-label="`${t('connectionEvidence')} · ${document.title}`" @click="selectDocument(document.id, true)" @keydown.enter.prevent="selectDocument(document.id, true)" @keydown.space.prevent="selectDocument(document.id, true)" />
              </g>
            </svg>
            <div class="node source" :style="{ top: `${height / 2}px` }"><FileText :size="16" aria-hidden="true" /><div><span>{{ t('sourceDocument') }}</span><strong :data-tooltip="documentTitle">{{ documentTitle }}</strong></div></div>
            <h3 class="mobile-column-heading">{{ text('已确认提及的对象', 'Confirmed object mentions') }}</h3>
            <button v-for="(object, index) in shownObjects" :key="identity(object)" type="button" class="node object" :style="{ top: `${y(index, shownObjects.length)}px` }" :aria-pressed="selected === object" :data-tooltip="object.description" @click="expand(object)" @mouseenter="hovered = identity(object)" @mouseleave="hovered = ''" @focus="hovered = identity(object)" @blur="hovered = ''"><Box :size="16" aria-hidden="true" /><div><strong>{{ object.label }}</strong><span>{{ object.className }} · {{ object.objectId }}</span></div></button>
            <h3 v-if="selected" class="mobile-column-heading">{{ text('相关有效文档', 'Related effective documents') }}</h3>
            <button v-for="(document, index) in shownDocuments" :key="document.id" type="button" class="node document" :style="{ top: `${y(index, shownDocuments.length)}px` }" :aria-pressed="target === document.id" :data-tooltip="document.title" @click="selectDocument(document.id)" @mouseenter="hovered = document.id" @mouseleave="hovered = ''" @focus="hovered = document.id" @blur="hovered = ''"><FileText :size="16" aria-hidden="true" /><div><strong>{{ document.title }}</strong><span>{{ typeLabel(document.type) }} · {{ document.links.length }} {{ text('处提及', 'mentions') }}</span></div></button>
            <div v-if="!selected || !documents.length" v-loading="expanding" class="graph-prompt"><span>{{ !selected ? text('选择对象，展开相关文档', 'Choose an object to discover related documents') : expanding ? text('正在查找关联…', 'Finding connections…') : t('noRelatedDocuments') }}</span></div>
          </div>
          <p class="graph-legend"><span class="legend-line" />{{ text('连线表示原文提及。点击连线核对证据。', 'Lines represent mentions in source text. Select a line to inspect its evidence.') }}</p>
        </div>
        <div v-else class="connection-lists">
          <section><h3>{{ text('已确认提及的对象', 'Confirmed object mentions') }}</h3>
            <button v-for="object in shownObjects" :key="identity(object)" type="button" class="object list-row" :aria-pressed="selected === object" @click="expand(object)"><Box :size="16" aria-hidden="true" /><div><strong>{{ object.label }}</strong><span>{{ object.className }} · {{ object.objectId }}</span><small>{{ object.description }}</small></div><ChevronRight :size="16" aria-hidden="true" /></button>
          </section>
          <section v-loading="expanding"><h3>{{ text('相关有效文档', 'Related effective documents') }}</h3>
            <button v-for="document in shownDocuments" :key="document.id" type="button" class="document list-row" :aria-pressed="target === document.id" @click="selectDocument(document.id)"><FileText :size="16" aria-hidden="true" /><div><strong>{{ document.title }}</strong><span>{{ typeLabel(document.type) }} · {{ document.links.length }} {{ text('处提及', 'mentions') }}</span></div><ChevronRight :size="16" aria-hidden="true" /></button>
            <p v-if="!shownDocuments.length" class="hint">{{ selected ? t('noRelatedDocuments') : text('选择左侧对象查看相关文档', 'Choose an object to see related documents') }}</p>
          </section>
        </div>
        <KnowledgeEmptyState v-if="!filteredObjects.length" :description="text('没有匹配的对象', 'No matching objects')"><el-button @click="objectQuery = ''">{{ text('清除筛选', 'Clear filters') }}</el-button></KnowledgeEmptyState>
        <div v-if="filteredObjects.length > 8 || documents.length > 8" class="connection-pagination">
          <div v-if="filteredObjects.length > 8"><span>{{ t('object') }}</span><el-pagination v-model:current-page="objectPage" :page-size="8" :total="filteredObjects.length" layout="prev, pager, next" :pager-count="5" /></div>
          <div v-if="documents.length > 8"><span>{{ text('相关文档', 'Related documents') }}</span><el-pagination v-model:current-page="documentPage" :page-size="8" :total="documents.length" layout="prev, pager, next" :pager-count="5" /></div>
        </div>
      </div>
      <section v-if="selected" ref="evidence" class="connection-evidence">
        <header><div><h3>{{ t('connectionEvidence') }}</h3><p class="hint">{{ selected.label }} · {{ selected.className }} / {{ selected.objectId }}</p></div><el-button v-if="target" link @click="target = ''">{{ text('清除文档选择', 'Clear document selection') }}</el-button></header>
        <div class="evidence-pair">
          <section><h4>{{ text('当前文档的原文', 'Evidence in this document') }}</h4><KnowledgeEvidence v-for="link in selected.links" :key="link.id" :link="link" @open="emit('open', $event)" /></section>
          <section><h4>{{ text('相关文档的原文', 'Evidence in related document') }}</h4><KnowledgeEvidence v-for="link in selectedLinks" :key="link.id" :link="link" @open="emit('open', $event)" /><p v-if="!target" class="hint evidence-placeholder">{{ text('选择一份相关文档，在这里核对两处原文。', 'Select a related document to compare the two sources here.') }}</p></section>
        </div>
      </section>
    </template>
  </section>
</template>
<style scoped>
.document-links { padding: var(--page-section-padding); min-height: 240px; container-type: inline-size; }
h2, h3, h4, p { margin: 0; }
h2, h3 { font-size: var(--text-base); font-weight: var(--font-semibold); }
h4 { font-size: var(--text-sm); font-weight: var(--font-medium); color: var(--el-text-color-secondary); }
.hint { color: var(--el-text-color-secondary); font-size: var(--text-sm); line-height: var(--leading-base); }
.connections-heading { display: flex; align-items: flex-start; justify-content: space-between; gap: var(--spacing-lg); margin-bottom: var(--spacing-lg); }
.connections-heading .hint { margin-top: var(--spacing-xs); max-width: 64ch; }
.connection-views { flex-shrink: 0; }
.connections-toolbar { display: flex; align-items: center; flex-wrap: wrap; gap: var(--spacing-md); margin-block: var(--spacing-lg) var(--spacing-md); }
.connections-toolbar .el-input { width: min(100%, 360px); }
.connection-count { font-size: var(--text-caption); color: var(--el-text-color-secondary); font-variant-numeric: tabular-nums; }
.related-filters { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: var(--spacing-sm); margin-bottom: var(--spacing-md); }
.related-filters .el-input { width: min(100%, 280px); }
.type-filters { display: flex; flex-wrap: wrap; gap: var(--spacing-xs); }
.type-filters button { font: inherit; font-size: var(--text-caption); color: var(--el-text-color-secondary); background: transparent; border: 1px solid transparent; border-radius: var(--radius-sm); padding: var(--spacing-xs) var(--spacing-sm); cursor: pointer; }
.type-filters button span { margin-left: var(--spacing-xs); font-variant-numeric: tabular-nums; }
.type-filters button[aria-pressed='true'] { border-color: var(--el-border-color); color: var(--el-text-color-primary); background: var(--el-fill-color-light); }
.connection-path { display: flex; align-items: center; gap: var(--spacing-sm); flex-wrap: wrap; font-size: var(--text-sm); padding-block: var(--spacing-md); border-top: 1px solid var(--el-border-color-lighter); }
.connection-path > span { max-width: 38ch; overflow: hidden; white-space: nowrap; text-overflow: ellipsis; }
.connection-path svg { color: var(--el-text-color-secondary); flex-shrink: 0; }
.connections-content { padding: var(--spacing-lg); background: var(--el-fill-color-blank); border: 1px solid var(--el-border-color); border-radius: var(--radius-md); }
.column-labels { display: grid; grid-template-columns: 26% 26% 26%; justify-content: space-between; font-size: var(--text-caption); color: var(--el-text-color-secondary); }
.mobile-column-heading { display: none; }
.graph { position: relative; height: var(--graph-height); }
.graph svg { position: absolute; width: 100%; height: 100%; overflow: visible; }
.edge-line { fill: none; stroke: var(--el-border-color); stroke-width: 1.5; vector-effect: non-scaling-stroke; }
.active .edge-line, .hovered .edge-line, g:focus-within .edge-line { stroke: var(--el-color-primary); stroke-width: 2; }
.edge-hit { fill: none; stroke: transparent; stroke-width: 16; vector-effect: non-scaling-stroke; cursor: pointer; }
g:hover .edge-line { stroke: var(--el-color-primary); }
.node { position: absolute; display: flex; align-items: center; gap: var(--spacing-sm); transform: translateY(-50%); width: 26%; min-height: 56px; padding: var(--spacing-sm) var(--spacing-md); border: 1px solid var(--el-border-color); background: var(--el-bg-color); color: var(--el-text-color-primary); font: inherit; text-align: start; box-sizing: border-box; }
.node > div, .list-row > div { display: flex; flex: 1; flex-direction: column; gap: var(--spacing-xs); min-width: 0; }
.node svg, .list-row > svg { position: static; height: 16px; width: 16px; color: var(--el-text-color-secondary); flex: 0 0 auto; }
.node strong, .node span { display: block; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.node strong, .list-row strong { font-size: var(--text-sm); font-weight: var(--font-medium); }
.node span, .list-row span, .list-row small { font-size: var(--text-caption); color: var(--el-text-color-secondary); }
.source { left: 0; border-radius: var(--radius-sm); }
.node.object { left: 37%; border-radius: var(--radius-lg); cursor: pointer; }
.node.document { left: 74%; border-radius: var(--radius-sm); cursor: pointer; }
button:hover { background: var(--el-fill-color-light); }
button[aria-pressed='true'] { border-color: var(--el-color-primary); background: var(--el-color-primary-light-9); }
button:focus-visible { outline: 2px solid var(--el-color-primary); outline-offset: 2px; }
.graph-prompt { position: absolute; top: 35%; left: 74%; width: 26%; padding-block: var(--spacing-lg); font-size: var(--text-sm); color: var(--el-text-color-secondary); line-height: var(--leading-base); }
.graph-legend { display: flex; align-items: center; gap: var(--spacing-sm); color: var(--el-text-color-secondary); font-size: var(--text-caption); }
.legend-line { width: 24px; border-top: 2px solid var(--el-border-color); flex: 0 0 auto; }
.connection-lists { display: grid; grid-template-columns: 1fr 1fr; gap: var(--spacing-xl); }
.connection-lists h3 { font-size: var(--text-sm); margin-bottom: var(--spacing-md); }
.connection-lists > section { min-width: 0; }
.list-row { display: flex; width: 100%; align-items: center; gap: var(--spacing-sm); padding: var(--spacing-md); border: 1px solid transparent; border-bottom-color: var(--el-border-color-lighter); background: transparent; color: inherit; font: inherit; text-align: start; cursor: pointer; border-radius: var(--radius-sm); }
.list-row strong, .list-row small, .list-row span { overflow-wrap: anywhere; }
.connection-pagination { display: flex; flex-wrap: wrap; justify-content: space-between; gap: var(--spacing-md); padding-top: var(--spacing-md); border-top: 1px solid var(--el-border-color-lighter); margin-top: var(--spacing-md); }
.connection-pagination > div { display: flex; align-items: center; gap: var(--spacing-sm); font-size: var(--text-caption); color: var(--el-text-color-secondary); }
.connection-evidence { margin-top: var(--spacing-xl); }
.connection-evidence > header { display: flex; align-items: start; justify-content: space-between; gap: var(--spacing-md); margin-bottom: var(--spacing-lg); }
.connection-evidence header .hint { margin-top: var(--spacing-xs); overflow-wrap: anywhere; }
.evidence-pair { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1fr); gap: var(--spacing-xl); }
.evidence-pair > section { min-width: 0; }
.evidence-placeholder { padding-block: var(--spacing-lg); }
@container (max-width: 640px) {
  .connections-heading { flex-direction: column; gap: var(--spacing-md); }
  .mobile-column-heading { display: block; font-size: var(--text-caption); color: var(--el-text-color-secondary); margin-top: var(--spacing-sm); }
  .column-labels, .graph > svg { display: none; }
  .graph { display: flex; flex-direction: column; gap: var(--spacing-sm); height: auto; }
  .node, .graph-prompt { position: static; width: 100%; transform: none; }
  .graph-prompt { padding-block: var(--spacing-md); }
  .source { margin-bottom: var(--spacing-md); }
  .node.document:first-of-type { margin-top: var(--spacing-md); }
  .graph-legend { margin-top: var(--spacing-md); }
  .connections-content { padding: var(--spacing-md); }
  .connection-lists, .evidence-pair { grid-template-columns: minmax(0, 1fr); gap: var(--spacing-lg); }
  .related-filters .el-input { width: 100%; }
}
</style>
