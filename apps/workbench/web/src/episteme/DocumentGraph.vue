<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref, shallowRef, watch } from "vue";
import { FileText, Search, Network, Share2, ZoomIn, ZoomOut, Scan, ArrowUpRight, X } from "lucide-vue-next";
import { PlatformTabs } from "@ontomato/platform-shell";
import { G6GraphCanvas, layoutByForce, type GraphCanvasNode, type GraphCanvasEdge } from "@ontomato/foundation-ui/graph/g6";
import { MarkdownView } from "@ontomato/foundation-ui/markdown";
import type { KnowledgeDocumentGraph } from "@ontomato/contracts/episteme";
import KnowledgeEmptyState from "./KnowledgeEmptyState.vue";
import { useKnowledgeLabels } from "./knowledge-links";
import { documentConnections, graphNeighborhood } from "./document-graph";

const props = defineProps<{ spaceId: string; revision: number; request: (path: string, body?: unknown, signal?: AbortSignal) => Promise<any> }>();
const emit = defineEmits<{ open: [documentId: string, passageId?: string, versionId?: string] }>();
const { text, typeLabel, stateLabel, locationLabel } = useKnowledgeLabels();
const data = shallowRef<KnowledgeDocumentGraph>({ documents: [], objects: [] });
const loading = ref(false), error = ref(""), query = ref(""), type = ref(""), mode = ref("all");
const selected = ref(""), selectedEdge = ref(""), hovered = ref<string | null>(null), local = ref(false), depth = ref(1);
const graph = ref<InstanceType<typeof G6GraphCanvas>>();
const room = ref({ width: 800, height: 650 });
let generation = 0, controller: AbortController | undefined;
async function load() {
  const current = ++generation;
  controller?.abort(); controller = new AbortController();
  loading.value = true; error.value = ""; data.value = { documents: [], objects: [] }; clearSelection();
  try {
    const result = await props.request("/document-graph", { space_id: props.spaceId }, controller.signal);
    if (current === generation) data.value = result;
  } catch (reason) { if (current === generation && !controller.signal.aborted) error.value = reason instanceof Error ? reason.message : String(reason); }
  finally { if (current === generation) loading.value = false; }
}
watch(() => [props.spaceId, props.revision], load, { immediate: true });
const connections = computed(() => documentConnections(data.value));
const byId = computed(() => new Map(data.value.documents.map(row => [row.id, row])));
const degree = computed(() => {
  const counts = new Map<string, number>();
  for (const edge of connections.value) for (const id of [edge.source, edge.target]) counts.set(id, (counts.get(id) ?? 0) + 1);
  return counts;
});
const types = computed(() => [...new Set(data.value.documents.map(row => row.documentType || ""))].sort());
const neighborhood = computed(() => local.value && selected.value ? graphNeighborhood(selected.value, connections.value, depth.value) : null);
const documents = computed(() => data.value.documents.filter(row => (!query.value || row.title.toLocaleLowerCase().includes(query.value.toLocaleLowerCase()))
  && (!type.value || row.documentType === type.value) && (mode.value === "all" || (mode.value === "linked") === !!degree.value.get(row.id))
  && (!neighborhood.value || neighborhood.value.has(row.id))).sort((a, b) => (degree.value.get(b.id) ?? 0) - (degree.value.get(a.id) ?? 0) || a.title.localeCompare(b.title)));
const visibleIds = computed(() => new Set(documents.value.map(row => row.id)));
const visibleEdges = computed(() => connections.value.filter(edge => visibleIds.value.has(edge.source) && visibleIds.value.has(edge.target)));
const activeEdge = computed(() => visibleEdges.value.find(edge => edge.id === selectedEdge.value));
const activeDocument = computed(() => byId.value.get(selected.value));
const nearby = computed(() => visibleEdges.value.filter(edge => edge.source === selected.value || edge.target === selected.value));
const focusIds = computed(() => {
  if (activeEdge.value) return new Set([activeEdge.value.source, activeEdge.value.target]);
  return hovered.value || selected.value ? graphNeighborhood(hovered.value || selected.value, visibleEdges.value, 1) : null;
});
const baseNodes = computed<GraphCanvasNode[]>(() => documents.value.map(row => ({ id: row.id, label: row.title.replace(/\.(md|markdown|pdf|docx?|txt|pptx?|xlsx?)$/i, ""), title: row.title, category: row.documentType || "", tone: focusIds.value ? focusIds.value.has(row.id) ? "neighbor" : "muted" : "default" })));
const positions = computed(() => documents.value.length <= 200 ? layoutByForce(documents.value.map(row => ({ id: row.id, label: row.title })), visibleEdges.value, room.value, { nodeSize: 30, labelSize: 12 }).positions : null);
const nodes = computed(() => baseNodes.value.map(node => ({ ...node, ...positions.value?.get(node.id) })));
const edges = computed<GraphCanvasEdge[]>(() => visibleEdges.value.slice(0, 5000).map(edge => ({ id: edge.id, source: edge.source, target: edge.target, directed: false, tone: focusIds.value ? focusIds.value.has(edge.source) && focusIds.value.has(edge.target) ? "neighbor" : "muted" : "default" })));
function clearSelection() { selected.value = ""; selectedEdge.value = ""; local.value = false; }
function chooseDocument(id: string) { selected.value = id; selectedEdge.value = ""; }
function chooseEdge(id: string) { selectedEdge.value = id; }
watch([query, type, mode], () => { if (selected.value && !visibleIds.value.has(selected.value)) clearSelection(); if (!activeEdge.value) selectedEdge.value = ""; });
async function fit() { await nextTick(); await graph.value?.fit({ maxZoom: 1, padding: 40 }); }
watch([documents, visibleEdges], fit, { flush: "post" });
function resized(width: number, height: number) { room.value = { width, height }; void fit(); }

interface Source { documentId: string; versionId: string; passageId: string; text: string; location: unknown; markdown: boolean }
const sources = shallowRef<Source[]>([]), sourceLoading = ref(false), sourceError = ref(""), objectKey = ref("");
const chosenObject = computed(() => activeEdge.value?.objects.find(row => JSON.stringify([row.className, row.objectId]) === objectKey.value));
watch(activeEdge, edge => { objectKey.value = edge?.objects[0] ? JSON.stringify([edge.objects[0].className, edge.objects[0].objectId]) : ""; });
watch([activeEdge, chosenObject], async ([edge, object], _, onCleanup) => {
  sources.value = []; sourceError.value = ""; sourceLoading.value = false;
  if (!edge || !object) return;
  const abort = new AbortController(); onCleanup(() => abort.abort()); sourceLoading.value = true;
  try {
    const result = await Promise.all([edge.source, edge.target].map(async id => {
      const doc = await props.request(`/documents/${encodeURIComponent(id)}`, undefined, abort.signal);
      const refs = object.mentions.filter(row => row.documentId === id);
      return refs.flatMap(ref => {
        const version = doc.versions.find((row: any) => row.id === ref.versionId);
        const passage = doc.passages.find((row: any) => row.id === ref.passageId && row.version_id === ref.versionId && row.parse_revision === version?.parse_revision);
        return passage ? [{ ...ref, text: passage.text, location: passage.location, markdown: /\.(md|markdown)$/i.test(version?.filename ?? "") }] : [];
      });
    }));
    if (!abort.signal.aborted) sources.value = result.flat();
  } catch (reason) { if (!abort.signal.aborted) sourceError.value = reason instanceof Error ? reason.message : String(reason); }
  finally { if (!abort.signal.aborted) sourceLoading.value = false; }
});
onBeforeUnmount(() => { generation++; controller?.abort(); });
defineExpose({ refresh: load });
</script>

<template>
  <section v-loading="loading" class="document-graph" :aria-label="text('文档图谱', 'Document graph')">
    <el-alert v-if="error" :title="error" type="error" :closable="false"><el-button link @click="load">{{ text('重试', 'Retry') }}</el-button></el-alert>
    <KnowledgeEmptyState v-else-if="!loading && !data.documents.length" :description="text('还没有可展示的文档', 'No documents to show yet')" :hint="text('上传文档并完成处理后，即可探索文档之间的关联。', 'Upload and process documents to explore their connections.')" />
    <template v-else>
      <aside class="graph-explorer">
        <div class="explorer-filters">
          <el-input v-model="query" clearable :aria-label="text('搜索图谱文档', 'Search graph documents')" :placeholder="text('搜索文档', 'Search documents')"><template #prefix><Search :size="15" /></template></el-input>
          <el-select v-model="type" clearable :aria-label="text('文档类型', 'Document type')" :placeholder="text('全部类型', 'All types')"><el-option v-for="item in types" :key="item" :value="item" :label="typeLabel(item)" /></el-select>
          <PlatformTabs :active-id="mode" :label="text('关联筛选', 'Connection filter')" variant="segmented" :tabs="[{ id: 'all', label: text('全部', 'All') }, { id: 'linked', label: text('有关联', 'Linked') }, { id: 'isolated', label: text('未关联', 'Isolated') }]" @select="mode = $event" />
        </div>
        <div class="explorer-caption">{{ documents.length }} {{ text('份文档', 'documents') }}<span>{{ text('关联数', 'Links') }}</span></div>
        <div class="document-list">
          <button v-for="doc in documents" :key="doc.id" class="document-row" :class="{ active: selected === doc.id }" :aria-pressed="selected === doc.id" :data-tooltip="doc.title" @click="chooseDocument(doc.id); graph?.focus(doc.id)">
            <FileText :size="15" /><span>{{ doc.title }}</span><small>{{ degree.get(doc.id) ?? 0 }}</small>
          </button>
          <p v-if="!documents.length" class="quiet empty-filter">{{ text('没有匹配的文档', 'No matching documents') }}</p>
        </div>
      </aside>
      <div class="graph-stage">
        <header class="graph-toolbar"><span>{{ documents.length }} {{ text('文档', 'documents') }} · {{ visibleEdges.length }} {{ text('关联', 'connections') }}</span><div class="graph-tools">
          <el-button text :aria-label="text('缩小', 'Zoom out')" @click="graph?.zoomBy(0.8)"><ZoomOut :size="16" /></el-button>
          <el-button text :aria-label="text('放大', 'Zoom in')" @click="graph?.zoomBy(1.25)"><ZoomIn :size="16" /></el-button>
          <el-button text :aria-label="text('适应画布', 'Fit graph')" @click="fit"><Scan :size="16" /></el-button>
        </div></header>
        <div class="canvas-area">
          <G6GraphCanvas v-if="documents.length" ref="graph" :label="text('文档关联网络', 'Document connection network')" :nodes="nodes" :edges="edges" :categories="types" :selected="selected ? [selected] : []" :selected-edges="selectedEdge ? [selectedEdge] : []" :layout="{ type: positions ? 'preset' : 'grid' }" :node-size="30" :label-size="12" :label-width="200" readable-labels :style-overrides="{ nodeLineWidth: 2, highlightedNodeLineWidth: 3, selectedNodeLineWidth: 3, edgeLineWidth: 1, edgeColor: 'secondary', edgeOpacity: 0.55, highlightedEdgeLineWidth: 1.2, highlightedEdgeOpacity: 0.65, selectedEdgeLineWidth: 1.6, mutedEdgeOpacity: 0.14 }" @update:selected="chooseDocument($event[0] ?? '')" @update:selected-edges="chooseEdge($event[0] ?? '')" @hover-node="hovered = $event" @blank="clearSelection" @resized="resized" @activate="$event.kind === 'node' && emit('open', $event.id)" />
          <KnowledgeEmptyState v-else :description="text('没有匹配的文档', 'No matching documents')" />
        </div>
        <footer class="graph-legend"><span v-for="(item, index) in types" :key="item"><i :style="{ background: `var(--chart-${index % 8 + 1})` }" />{{ typeLabel(item) }}</span><span class="legend-explanation">{{ text('连线：手动关系或共同提及', 'Lines: manual relationships or shared objects') }}</span></footer>
        <p v-if="visibleEdges.length > 5000" class="graph-limit">{{ text('关联较多，画布展示最强的 5000 条；请筛选文档缩小范围。', 'Showing the strongest 5,000 connections. Filter documents to narrow the graph.') }}</p>
      </div>
      <aside class="graph-inspector">
        <template v-if="activeEdge">
          <header class="inspector-title"><strong>{{ text('关联依据', 'Connection evidence') }}</strong><el-button text :aria-label="text('关闭详情', 'Close details')" @click="selectedEdge = ''"><X :size="16" /></el-button></header>
          <div class="edge-documents"><button v-for="id in [activeEdge.source, activeEdge.target]" :key="id" @click="emit('open', id)"><FileText :size="16" /><span>{{ byId.get(id)?.title }}</span><ArrowUpRight :size="14" /></button></div>
          <div v-if="activeEdge.relations?.length" class="manual-evidence"><p class="quiet">{{ text('手动文档关系', 'Manual relationships') }}</p><article v-for="relation in activeEdge.relations" :key="relation.id"><strong>{{ byId.get(relation.sourceId)?.title }} → {{ byId.get(relation.targetId)?.title }}</strong><p>{{ ({ related: text('相关', 'Related'), references: text('引用', 'References'), supplements: text('补充', 'Supplements'), supersedes: text('替代', 'Supersedes') })[relation.kind] }}</p><p v-if="relation.note">{{ relation.note }}</p></article></div>
          <p v-if="activeEdge.objects.length" class="quiet">{{ text('共同提及', 'Shared objects') }} · {{ activeEdge.objects.length }}</p>
          <div class="object-choices"><button v-for="object in activeEdge.objects" :key="JSON.stringify([object.className, object.objectId])" :class="{ active: object === chosenObject }" @click="objectKey = JSON.stringify([object.className, object.objectId])">{{ object.label }}<small>{{ object.className }} · {{ object.objectId }}</small></button></div>
          <div v-loading="sourceLoading" class="source-evidence"><el-alert v-if="sourceError" :title="sourceError" type="error" :closable="false" />
            <article v-for="source in sources" :key="source.passageId"><strong>{{ byId.get(source.documentId)?.title }}</strong><MarkdownView v-if="source.markdown" :content="source.text" /><p v-else>{{ source.text }}</p><button class="source-link" @click="emit('open', source.documentId, source.passageId, source.versionId)">{{ locationLabel(source.location) }} · {{ text('查看原文', 'Open source') }}<ArrowUpRight :size="13" /></button></article>
            <p v-if="activeEdge.objects.length && !sourceLoading && !sourceError && !sources.length" class="quiet">{{ text('原文已变更，请刷新图谱后重试。', 'Source changed. Refresh the graph to try again.') }}</p>
          </div>
        </template>
        <template v-else-if="activeDocument">
          <header class="inspector-title"><strong>{{ text('文档详情', 'Document details') }}</strong><el-button text :aria-label="text('关闭详情', 'Close details')" @click="clearSelection"><X :size="16" /></el-button></header>
          <h2>{{ activeDocument.title }}</h2><p class="quiet">{{ typeLabel(activeDocument.documentType) }} · {{ stateLabel(activeDocument.state) }}</p>
          <el-button @click="emit('open', activeDocument.id)">{{ text('打开文档', 'Open document') }}<ArrowUpRight :size="14" /></el-button>
          <div class="local-controls"><el-checkbox v-model="local">{{ text('只看邻近文档', 'Only nearby documents') }}</el-checkbox><el-select v-if="local" v-model="depth" :aria-label="text('关联层数', 'Connection depth')"><el-option :value="1" :label="text('一层关联', '1 hop')" /><el-option :value="2" :label="text('两层关联', '2 hops')" /></el-select></div>
          <h3>{{ text('关联文档', 'Connected documents') }} · {{ nearby.length }}</h3>
          <button v-for="edge in nearby" :key="edge.id" class="neighbor-row" @click="chooseEdge(edge.id)"><span>{{ byId.get(edge.source === selected ? edge.target : edge.source)?.title }}</span><small>{{ (edge.objects.length + (edge.relations?.length ?? 0)) }} {{ text('项关联', 'connections') }}</small></button>
          <p v-if="!nearby.length" class="quiet">{{ text('暂无手动关系或已确认的共同提及。', 'No manual relationships or confirmed shared mentions.') }}</p>
        </template>
        <div v-else class="inspector-empty">
          <div class="inspector-intro"><span class="inspector-symbol"><Network :size="24" /></span><h2>{{ text('探索文档之间的联系', 'Explore document connections') }}</h2><p>{{ text('从一个文档，或一条连线开始', 'Start with a document or a connection') }}</p></div>
          <div class="inspector-guide">
            <div><FileText :size="17" /><span><strong>{{ text('选择文档', 'Select a document') }}</strong><small>{{ text('查看关联文档与局部图谱', 'Explore its neighbors and local graph') }}</small></span></div>
            <div><Share2 :size="17" /><span><strong>{{ text('选择连线', 'Select a connection') }}</strong><small>{{ text('查看文档关系与原文依据', 'Inspect document relationships and evidence') }}</small></span></div>
          </div>
          <p class="inspector-gesture">{{ text('拖动平移 · 滚轮缩放 · 双击打开文档', 'Drag to pan · Scroll to zoom · Double-click to open') }}</p>
          <p class="inspector-note">{{ text('手动关系与共同提及分别显示依据，均不直接改变业务事实或文档状态。', 'Manual relationships and shared mentions show separate evidence; neither changes business facts or document state.') }}</p>
        </div>
      </aside>
    </template>
  </section>
</template>

<style scoped>
.manual-evidence article { padding: 12px; margin-block: 8px; border: 1px solid var(--el-border-color-lighter); border-radius: var(--radius-md); font-size: var(--text-sm); overflow-wrap: anywhere; }
.document-graph { position: relative; display: flex; flex: 1; min-height: 0; min-width: 0; margin: var(--spacing-lg) var(--page-gutter) var(--page-content-gap); border: 1px solid var(--el-border-color); border-radius: var(--radius-md); overflow: hidden; container-type: inline-size; }
.graph-explorer { width: 232px; flex: 0 0 232px; display: flex; flex-direction: column; min-height: 0; border-inline-end: 1px solid var(--el-border-color); }
.explorer-filters { display: grid; grid-template-columns: minmax(0, 1fr); gap: var(--spacing-sm); padding: var(--spacing-md); }
.explorer-filters > * { min-width: 0; max-width: 100%; }
.explorer-filters .el-select { width: 100%; }
.explorer-filters :deep(.page-tabs-bar) { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); width: 100%; box-sizing: border-box; }
.explorer-filters :deep(.page-tab) { min-width: 0; padding-inline: var(--spacing-xs); justify-content: center; }
.explorer-caption { display: flex; justify-content: space-between; padding: var(--spacing-sm) var(--spacing-md); color: var(--el-text-color-secondary); font-size: var(--text-xs); border-block: 1px solid var(--el-border-color-lighter); }
.document-list { overflow: auto; flex: 1; }
.document-row { display: flex; align-items: center; gap: var(--spacing-sm); width: 100%; padding: var(--spacing-md); border: 0; background: transparent; color: var(--el-text-color-regular); text-align: start; cursor: pointer; }
.document-row span { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.document-row small { color: var(--el-text-color-secondary); font-variant-numeric: tabular-nums; }
.document-row.active, .document-row:hover { background: var(--el-fill-color-light); }
.graph-stage { display: flex; flex: 1; flex-direction: column; min-width: 280px; min-height: 0; background: var(--el-bg-color); }
.graph-toolbar { display: flex; justify-content: space-between; align-items: center; padding: var(--spacing-sm) var(--spacing-md); border-bottom: 1px solid var(--el-border-color-lighter); font-size: var(--text-xs); color: var(--el-text-color-secondary); }
.graph-tools { display: flex; gap: var(--spacing-xs); }
.graph-tools .el-button + .el-button { margin-left: 0; }
.canvas-area { flex: 1; min-height: 240px; position: relative; }
.canvas-area > * { height: 100%; }
.graph-legend { display: flex; align-items: center; flex-wrap: wrap; gap: var(--spacing-sm) var(--spacing-md); padding: var(--spacing-md); font-size: var(--text-xs); color: var(--el-text-color-secondary); border-top: 1px solid var(--el-border-color-lighter); }
.graph-legend span { display: inline-flex; align-items: center; gap: var(--spacing-xs); }
.graph-legend i { width: 7px; height: 7px; border-radius: 50%; }
.legend-explanation { margin-inline-start: auto; }
.graph-inspector { width: 300px; flex: 0 0 300px; box-sizing: border-box; padding: var(--spacing-lg); border-inline-start: 1px solid var(--el-border-color); overflow: auto; }
.inspector-title { display: flex; justify-content: space-between; align-items: center; margin-bottom: var(--spacing-lg); font-size: var(--text-sm); }
h2 { font-size: var(--text-base); line-height: 1.6; overflow-wrap: anywhere; margin: 0 0 var(--spacing-sm); }
h3 { font-size: var(--text-sm); margin: var(--spacing-lg) 0 var(--spacing-sm); }
p { line-height: 1.65; overflow-wrap: anywhere; }
.quiet, .inspector-empty p { font-size: var(--text-sm); color: var(--el-text-color-secondary); }
.inspector-empty { display: flex; flex-direction: column; gap: var(--spacing-xl); padding-block: var(--spacing-xl); }
.inspector-intro { display: flex; flex-direction: column; align-items: center; text-align: center; gap: var(--spacing-sm); }
.inspector-symbol { display: grid; place-items: center; width: 48px; height: 48px; margin-bottom: var(--spacing-sm); border-radius: var(--radius-lg); background: var(--el-fill-color-light); color: var(--el-text-color-secondary); }
.inspector-empty h2, .inspector-empty p { margin: 0; }
.inspector-intro h2 { font-size: var(--text-sm); }
.inspector-intro p { font-size: var(--text-xs); }
.inspector-guide { display: grid; gap: var(--spacing-lg); }
.inspector-guide > div { display: flex; align-items: flex-start; gap: var(--spacing-md); }
.inspector-guide svg { flex-shrink: 0; margin-top: 3px; color: var(--el-text-color-secondary); }
.inspector-guide span { display: grid; gap: var(--spacing-xs); }
.inspector-guide strong { font-size: var(--text-sm); font-weight: var(--font-medium); }
.inspector-guide small { color: var(--el-text-color-secondary); font-size: var(--text-xs); line-height: 1.6; }
.inspector-empty .inspector-gesture { font-size: var(--text-xs); line-height: 1.8; }
.inspector-empty .inspector-note { padding-top: var(--spacing-lg); border-top: 1px solid var(--el-border-color-lighter); font-size: var(--text-xs); color: var(--el-text-color-placeholder); line-height: 1.8; }
.local-controls { display: flex; flex-direction: column; gap: var(--spacing-sm); margin-top: var(--spacing-lg); }
.neighbor-row, .edge-documents button, .object-choices button { display: flex; flex-direction: column; gap: var(--spacing-xs); padding: var(--spacing-sm); width: 100%; text-align: start; border: 0; border-radius: var(--radius-sm); background: transparent; color: var(--el-text-color-regular); font: inherit; font-size: var(--text-sm); cursor: pointer; overflow-wrap: anywhere; }
.neighbor-row:hover, .object-choices button:hover, .object-choices button.active { background: var(--el-fill-color-light); }
.neighbor-row small, .object-choices small { color: var(--el-text-color-secondary); font-size: var(--text-xs); }
.edge-documents { display: grid; gap: var(--spacing-sm); }
.edge-documents button { flex-direction: row; align-items: flex-start; padding-inline: 0; }
.edge-documents svg { flex-shrink: 0; margin-top: 3px; }
.edge-documents span { flex: 1; }
.source-evidence { margin-top: var(--spacing-lg); min-height: 48px; }
.source-evidence article { border-top: 1px solid var(--el-border-color-lighter); padding-block: var(--spacing-md); font-size: var(--text-sm); }
.source-evidence strong { display: block; font-size: var(--text-xs); color: var(--el-text-color-secondary); overflow-wrap: anywhere; margin-bottom: var(--spacing-sm); }
.source-evidence :deep(.markdown-view) { --ms-text-body: var(--text-sm); --ms-leading-body: 1.65; --ms-flow-paragraph-y: 6px; --ms-flow-list-y: 6px; }
.source-link { display: inline-flex; align-items: center; gap: var(--spacing-xs); padding: 0; border: 0; background: none; color: var(--el-color-primary); font: inherit; font-size: var(--text-xs); cursor: pointer; }
.graph-limit, .empty-filter { padding: var(--spacing-md); margin: 0; font-size: var(--text-xs); }
@container (max-width: 1000px) { .graph-explorer { flex-basis: 200px; width: 200px; } .graph-inspector { flex-basis: 260px; width: 260px; } }
@container (max-width: 760px) { .graph-explorer { flex-basis: 170px; width: 170px; } .graph-inspector { position: absolute; z-index: 2; inset-block: 0; inset-inline-end: 0; background: var(--el-bg-color); box-shadow: var(--elevation-panel); } .graph-inspector:has(.inspector-empty) { display: none; } .document-graph { position: relative; } }
</style>
