<script setup>
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue'
import { Graph } from '@antv/x6'
import WorkbenchCanvasHeader from './components/WorkbenchCanvasHeader.vue'
import WorkbenchCanvasZoom from './components/WorkbenchCanvasZoom.vue'
import WorkbenchEmptyActions from './components/WorkbenchEmptyActions.vue'
import { t } from '@/i18n'

const props = defineProps({
  assets: { type: Array, default: () => [] },
  selectedAssetKey: { type: String, default: '' },
})

const emit = defineEmits([
  'select-asset',
  'create-asset',
  'extract-assets',
  'primary-action',
])

const semanticX6Ref = ref(null)
const semanticZoom = ref(1)
const selectedNodeId = ref('')
const collapsedNodeIds = ref(new Set())
let semanticGraph = null

const DEFAULT_ZOOM = 1
const MIN_ZOOM = 0.5
const MAX_ZOOM = 1.6
const ROOT_X = 64
const ROOT_Y = 260
const LAYER_GAP = 64
const SIBLING_GAP = 18

const typeGroups = [
  { value: 'term', label: t('业务术语'), tone: 'blue', color: '#2563eb' },
  { value: 'rule', label: t('业务规则'), tone: 'violet', color: '#7c3aed' },
  { value: 'metric', label: t('指标卡片'), tone: 'amber', color: '#b45309' },
]

function assetTypeLabel(type = '') {
  return typeGroups.find(item => item.value === type)?.label || t('问数资产')
}

function assetKey(asset = {}) {
  return `analytics-semantic-${asset.assetType || asset.asset_type}-${asset.id || asset.name || ''}`
}

const normalizedAssets = computed(() => (props.assets || []).map(item => ({
  ...item,
  assetType: item.assetType || item.asset_type || '',
  name: item.name || item.term || item.title || '',
  description: item.description || item.definition || '',
  aliases: Array.isArray(item.aliases) ? item.aliases : [],
  ontologyRefs: item.ontologyRefs || item.ontology_refs || [],
  fieldRefs: item.fieldRefs || item.field_refs || [],
  questionRefs: item.questionRefs || item.question_refs || [],
  evidenceRefs: item.evidenceRefs || item.evidence_refs || [],
  metadata: item.metadata || item.metadata_json || {},
  expression: item.expression || '',
  conditions: Array.isArray(item.conditions) ? item.conditions : [],
  termExample: item.termExample || item.metadata?.smartqa?.termExample || item.metadata?.smartqa?.term_example || item.metadata_json?.smartqa?.termExample || '',
  knowledgeTags: item.knowledgeTags || item.metadata?.smartqa?.knowledgeTags || item.metadata?.smartqa?.knowledge_tags || item.metadata?.tags || item.metadata_json?.tags || [],
})))

const semanticMindmapStats = computed(() => typeGroups
  .map(group => ({
    key: group.value,
    label: group.label,
    value: normalizedAssets.value.filter(item => item.assetType === group.value).length,
  }))
  .filter(item => item.value > 0))
const mindmapTree = computed(() => buildMindmapTree(normalizedAssets.value))
const mindmapModel = computed(() => buildMindmapModel(mindmapTree.value))

watch(() => props.selectedAssetKey, (value) => {
  ensureSelectedAssetVisible(value)
}, { immediate: true })

watch([mindmapModel, () => props.selectedAssetKey], async () => {
  await nextTick()
  renderMindmap({ focusNodeId: props.selectedAssetKey })
}, { immediate: true, deep: true })

onBeforeUnmount(() => {
  destroyGraph()
})

function relationCount(asset = {}) {
  return [
    ...(asset.questionRefs || []),
    ...(asset.ontologyRefs || []),
    ...(asset.fieldRefs || []),
    ...(asset.evidenceRefs || []),
  ].length
}

function assetMetaText(asset = {}) {
  if (asset.assetType === 'term') {
    const aliases = Array.isArray(asset.aliases) && asset.aliases.length ? t('别名 {0}', [asset.aliases.join('、')]) : ''
    const example = asset.termExample ? t('示例 {0}', [asset.termExample]) : ''
    return [aliases, example].filter(Boolean).join(' · ') || t('业务术语')
  }
  if (asset.assetType === 'metric') {
    const expression = asset.expression ? t('口径 {0}', [String(asset.expression).slice(0, 42)]) : ''
    const dimensions = Array.isArray(asset.conditions)
      ? asset.conditions.filter(item => item?.kind === 'dimension').length
      : 0
    return [expression, dimensions ? t('{0} 个维度', [dimensions]) : ''].filter(Boolean).join(' · ') || t('集合级聚合指标')
  }
  const tags = Array.isArray(asset.knowledgeTags) && asset.knowledgeTags.length ? asset.knowledgeTags.join('、') : ''
  return tags ? t('标签 {0}', [tags]) : t('业务规则')
}

function selectAsset(asset = {}) {
  const key = assetKey(asset)
  selectedNodeId.value = key
  ensureSelectedAssetVisible(key)
  emit('select-asset', {
    key,
    title: asset.name || t('未命名语义'),
    kind: assetTypeLabel(asset.assetType),
    summary: asset.description || '',
    nodeType: 'analytics-semantic-asset',
    analyticsSemanticType: asset.assetType,
    payload: asset,
    defaultDrawerTab: 'detail',
  })
}

function ensureSelectedAssetVisible(assetNodeKey = '') {
  if (!assetNodeKey) return
  const asset = normalizedAssets.value.find(item => assetKey(item) === assetNodeKey)
  if (!asset?.assetType) return
  const groupNodeId = `analytics-semantic-group-${asset.assetType}`
  if (!collapsedNodeIds.value.has(groupNodeId)) return
  const next = new Set(collapsedNodeIds.value)
  next.delete(groupNodeId)
  collapsedNodeIds.value = next
}

function selectGroup(group = {}) {
  selectedNodeId.value = group.id
  emit('select-asset', {
    key: group.id,
    title: group.label,
    kind: '问数语义分类',
    summary: t('{0} 条', [group.childrenCount || 0]),
    nodeType: 'analytics-semantic-group',
    analyticsSemanticType: group.assetType,
    payload: {
      assetType: group.assetType,
      rows: normalizedAssets.value.filter(asset => asset.assetType === group.assetType),
    },
    defaultDrawerTab: 'detail',
  })
}

function buildMindmapTree(rows = []) {
  const children = typeGroups
    .map(group => {
      const groupRows = rows.filter(asset => asset.assetType === group.value)
      return {
        id: `analytics-semantic-group-${group.value}`,
        type: 'group',
        role: 'group',
        assetType: group.value,
        label: group.label,
        kind: t('{0} 条', [groupRows.length]),
        detail: group.value === 'term'
          ? t('解释问数中的业务词')
          : group.value === 'rule'
            ? t('描述问数时遵守的查询规则')
            : t('沉淀集合级聚合指标的口径、维度与刷新方式'),
        tone: group.tone,
        color: group.color,
        childrenCount: groupRows.length,
        children: groupRows.map(asset => ({
          id: assetKey(asset),
          type: 'asset',
          role: 'asset',
          assetType: asset.assetType,
          label: asset.name || t('未命名语义'),
          kind: assetTypeLabel(asset.assetType),
          detail: asset.description || assetMetaText(asset),
          relationCount: relationCount(asset),
          tone: group.tone,
          color: group.color,
          asset,
          children: [],
        })),
      }
    })
    .filter(group => group.children.length)
  return {
    id: 'analytics-semantic-root',
    type: 'root',
    role: 'root',
    label: t('问数语义'),
    kind: '',
    detail: t('业务术语、业务规则与指标卡片'),
    childrenCount: children.reduce((sum, group) => sum + group.childrenCount, 0),
    children,
  }
}

function buildMindmapModel(tree = null) {
  if (!tree) return { nodes: [], edges: [] }
  const cloned = cloneVisibleTree(tree)
  const totalHeight = measureNode(cloned)
  const nodes = []
  const edges = []
  layoutNode(cloned, ROOT_X, Math.max(ROOT_Y, totalHeight / 2 + 72), 0, nodes, edges)
  return { nodes, edges }
}

function cloneVisibleTree(node = {}) {
  const collapsed = collapsedNodeIds.value.has(node.id)
  const children = collapsed ? [] : (node.children || []).map(child => cloneVisibleTree(child))
  return {
    ...node,
    collapsed,
    originalChildrenCount: Number(node.children?.length || 0),
    children,
  }
}

function nodeSize(node = {}) {
  if (node.type === 'root') return { width: 150, height: 48 }
  if (node.type === 'group') return { width: 172, height: 44 }
  if (node.type === 'asset') return { width: 340, height: String(node.label || '').length > 24 ? 64 : 50 }
  return { width: 180, height: 40 }
}

function measureNode(node = {}) {
  const size = nodeSize(node)
  if (!node.children?.length) return size.height
  const childrenHeight = node.children.reduce((sum, child) => sum + measureNode(child), 0)
    + Math.max(0, node.children.length - 1) * SIBLING_GAP
  return Math.max(size.height, childrenHeight)
}

function layoutNode(node = {}, x = ROOT_X, y = ROOT_Y, depth = 0, nodes = [], edges = []) {
  const size = nodeSize(node)
  const subtreeHeight = measureNode(node)
  nodes.push({
    id: node.id,
    type: node.type,
    x,
    y: y - size.height / 2,
    width: size.width,
    height: size.height,
    data: node,
  })
  if (!node.children?.length) return
  let cursor = y - subtreeHeight / 2
  for (const child of node.children) {
    const childHeight = measureNode(child)
    const childSize = nodeSize(child)
    const childY = cursor + childHeight / 2
    layoutNode(child, x + size.width + LAYER_GAP, childY, depth + 1, nodes, edges)
    edges.push({
      id: `${node.id}->${child.id}`,
      source: node.id,
      target: child.id,
      sourcePoint: { x: x + size.width, y },
      targetPoint: { x: x + size.width + LAYER_GAP, y: childY },
      color: child.color || '#cbd5e1',
    })
    cursor += childHeight + SIBLING_GAP
  }
}

function renderMindmap({ focusNodeId = '' } = {}) {
  if (!semanticX6Ref.value || !mindmapModel.value.nodes.length) {
    destroyGraph()
    return
  }
  if (!semanticGraph) semanticGraph = createGraph()
  semanticGraph.resetCells([
    ...mindmapModel.value.nodes.map(node => semanticGraph.createNode(createX6Node(node))),
    ...mindmapModel.value.edges.map(edge => semanticGraph.createEdge(createX6Edge(edge))),
  ])
  nextTick(() => {
    semanticGraph?.resize?.()
    setZoom(DEFAULT_ZOOM)
    if (focusNodeId && semanticGraph?.getCellById?.(focusNodeId)) {
      focusNode(focusNodeId)
    } else {
      fitView()
    }
  })
}

function createGraph() {
  const graph = new Graph({
    container: semanticX6Ref.value,
    autoResize: true,
    background: { color: 'transparent' },
    grid: false,
    panning: true,
    mousewheel: {
      enabled: true,
      modifiers: [],
      factor: 1.18,
      minScale: MIN_ZOOM,
      maxScale: MAX_ZOOM,
      zoomAtMousePosition: true,
    },
    interacting: {
      nodeMovable: false,
      edgeMovable: false,
      magnetConnectable: false,
    },
  })
  graph.on('node:click', ({ node, e }) => {
    const data = node.getData()?.bizPayload || {}
    const action = e?.target?.closest?.('[data-action]')?.getAttribute?.('data-action')
      || e?.target?.getAttribute?.('data-action')
    if (action === 'toggle') {
      toggleNode(node.id)
      return
    }
    if (data.role === 'asset') selectAsset(data.asset)
    else if (data.role === 'group') selectGroup(data)
    else selectedNodeId.value = node.id
    renderMindmap({ focusNodeId: node.id })
  })
  graph.on('blank:click', () => {
    selectedNodeId.value = ''
    renderMindmap()
  })
  return graph
}

function createX6Node(node = {}) {
  const data = node.data || {}
  const isSelected = props.selectedAssetKey === node.id || selectedNodeId.value === node.id
  const style = semanticMindmapNodeStyle(node, isSelected)
  const hasChildren = Number(data.originalChildrenCount || 0) > 0
  const collapsed = data.collapsed === true
  const toggleX = node.width - 18
  const toggleLabelText = collapsed ? String(data.originalChildrenCount || '') : ''
  const labelText = compactText(data.label || t('未命名'), data.role === 'asset' ? 34 : 16)
  const relationText = data.role === 'asset' && Number(data.relationCount || 0) > 0 ? t('{0} 关联', [Number(data.relationCount)]) : ''
  const attrs = {
    body: {
      rx: style.radius,
      ry: style.radius,
      fill: style.fill,
      stroke: style.stroke,
      strokeWidth: style.strokeWidth,
      filter: style.filter,
    },
    label: {
      text: labelText,
      fill: style.color,
      fontSize: style.fontSize,
      fontWeight: style.fontWeight,
      refX: style.labelX,
      refY: '50%',
      textAnchor: 'start',
      textVerticalAnchor: 'middle',
      lineHeight: 20,
      textWrap: {
        width: Math.max(92, node.width - (relationText ? 92 : hasChildren ? 56 : 30)),
        height: node.height - 8,
      },
    },
  }
  const markup = [
    { tagName: 'rect', selector: 'body' },
    { tagName: 'text', selector: 'label' },
  ]
  if (hasChildren) {
    attrs.toggleBackground = {
      cx: toggleX,
      cy: node.height / 2,
      r: 12,
      fill: '#ffffff',
      stroke: style.toggleStroke,
      strokeWidth: 1.5,
      cursor: 'pointer',
      'data-action': 'toggle',
    }
    attrs.toggleHorizontal = {
      x1: toggleX - 5.5,
      y1: node.height / 2,
      x2: toggleX + 5.5,
      y2: node.height / 2,
      stroke: toggleLabelText ? 'transparent' : style.toggleColor,
      strokeWidth: 1.9,
      strokeLinecap: 'round',
      cursor: 'pointer',
      'data-action': 'toggle',
    }
    attrs.toggleVertical = {
      x1: toggleX,
      y1: node.height / 2 - 5.5,
      x2: toggleX,
      y2: node.height / 2 + 5.5,
      stroke: 'transparent',
      strokeWidth: 1.9,
      strokeLinecap: 'round',
      cursor: 'pointer',
      'data-action': 'toggle',
    }
    attrs.toggleLabel = {
      text: toggleLabelText,
      refX: toggleX,
      refY: node.height / 2,
      fill: style.toggleColor,
      fontSize: Number(data.originalChildrenCount || 0) > 9 ? 9 : 10,
      fontWeight: 700,
      textAnchor: 'middle',
      textVerticalAnchor: 'middle',
      cursor: 'pointer',
      'data-action': 'toggle',
    }
    markup.push(
      { tagName: 'circle', selector: 'toggleBackground' },
      { tagName: 'line', selector: 'toggleHorizontal' },
      { tagName: 'line', selector: 'toggleVertical' },
      { tagName: 'text', selector: 'toggleLabel' },
    )
  }
  if (relationText) {
    attrs.relationPill = {
      text: relationText,
      refX: node.width - 14,
      refY: node.height / 2,
      fill: '#64748b',
      fontSize: 12,
      fontWeight: 600,
      textAnchor: 'end',
      textVerticalAnchor: 'middle',
    }
    markup.push({ tagName: 'text', selector: 'relationPill' })
  }
  return {
    id: node.id,
    shape: 'rect',
    x: node.x,
    y: node.y,
    width: node.width,
    height: node.height,
    markup,
    attrs,
    data: { bizPayload: data },
    zIndex: data.role === 'root' ? 10 : data.role === 'group' ? 8 : 6,
  }
}

function createX6Edge(edge = {}) {
  return {
    id: edge.id,
    shape: 'edge',
    source: { cell: edge.source, anchor: { name: 'right' }, connectionPoint: 'boundary' },
    target: { cell: edge.target, anchor: { name: 'left' }, connectionPoint: 'boundary' },
    router: { name: 'normal' },
    connector: {
      name: 'smooth',
      args: { direction: 'H' },
    },
    attrs: {
      line: {
        stroke: '#a5b4fc',
        strokeWidth: 1.4,
        targetMarker: null,
      },
    },
    zIndex: 1,
  }
}

function semanticMindmapNodeStyle(node = {}, isSelected = false) {
  const nodeType = node.type || node.data?.type
  if (nodeType === 'root') {
    return {
      fill: isSelected ? '#4338ca' : '#4f46e5',
      color: '#ffffff',
      stroke: isSelected ? '#818cf8' : '#4f46e5',
      strokeWidth: isSelected ? 2.2 : 1,
      radius: 8,
      fontSize: 18,
      fontWeight: 'bold',
      labelX: 18,
      toggleStroke: '#c7d2fe',
      toggleColor: '#1f2937',
      filter: isSelected
        ? 'drop-shadow(0 0 0 4px rgba(129, 140, 248, 0.22)) drop-shadow(0 12px 24px rgba(79, 70, 229, 0.22))'
        : 'drop-shadow(0 10px 22px rgba(79, 70, 229, 0.2))',
    }
  }
  if (nodeType === 'group') {
    return {
      fill: isSelected ? '#eef2ff' : '#f8faff',
      color: '#4338ca',
      stroke: isSelected ? '#818cf8' : '#c7d2fe',
      strokeWidth: isSelected ? 2.2 : 1.2,
      radius: 8,
      fontSize: 15,
      fontWeight: 'bold',
      labelX: 14,
      toggleStroke: '#334155',
      toggleColor: '#1f2937',
      filter: isSelected ? 'drop-shadow(0 0 0 4px rgba(129, 140, 248, 0.2))' : undefined,
    }
  }
  return {
    fill: isSelected ? '#eef2ff' : '#ffffff',
    color: '#1f2937',
    stroke: isSelected ? '#818cf8' : '#c7d2fe',
    strokeWidth: isSelected ? 2.2 : 1,
    radius: 8,
    fontSize: 13,
    fontWeight: 'bold',
    labelX: 14,
    toggleStroke: '#334155',
    toggleColor: '#1f2937',
    filter: isSelected ? 'drop-shadow(0 0 0 4px rgba(129, 140, 248, 0.2)) drop-shadow(0 12px 24px rgba(79, 70, 229, 0.16))' : undefined,
  }
}

function toggleNode(nodeId = '') {
  if (!nodeId) return
  const next = new Set(collapsedNodeIds.value)
  if (next.has(nodeId)) next.delete(nodeId)
  else next.add(nodeId)
  collapsedNodeIds.value = next
  renderMindmap({ focusNodeId: nodeId })
}

function setZoom(value) {
  const nextZoom = Math.max(MIN_ZOOM, Math.min(MAX_ZOOM, Number(value) || DEFAULT_ZOOM))
  semanticZoom.value = nextZoom
  semanticGraph?.zoomTo(nextZoom, { absolute: true })
}

function zoomMindmap(delta = 0) {
  setZoom(Number((semanticZoom.value + delta).toFixed(2)))
}

function resetZoom() {
  setZoom(DEFAULT_ZOOM)
  fitView()
}

function focusNode(nodeId = '') {
  const node = semanticGraph?.getCellById?.(nodeId)
  if (!node) return false
  semanticGraph?.centerCell?.(node)
  return true
}

function fitView() {
  semanticGraph?.centerContent()
  semanticGraph?.positionContent('left', { padding: { left: 64, right: 80, top: 72, bottom: 72 } })
  semanticGraph?.translateBy(48, 0)
}

function destroyGraph() {
  semanticGraph?.dispose?.()
  semanticGraph = null
}

function compactText(value = '', max = 24) {
  const text = String(value || '').replace(/\s+/g, ' ').trim()
  if (!text) return ''
  return text.length > max ? `${text.slice(0, max)}...` : text
}
</script>

<template>
  <section
    class="analytics-semantic-workspace question-graph-mindmap"
    data-onboarding="analytics-workspace"
    data-ai-guide="analytics-workspace"
  >
    <!-- 顶栏不再重复显示模块名（左侧 rail 与资源 TAB 已标明），只保留资产统计 -->
    <WorkbenchCanvasHeader>
      <template #meta>
        <span
          v-for="item in semanticMindmapStats"
          :key="item.key"
          class="question-mindmap-stat"
        >
          {{ item.label }} {{ item.value }}
        </span>
      </template>
    </WorkbenchCanvasHeader>
    <WorkbenchCanvasZoom
      :value="semanticZoom"
      :disabled="!normalizedAssets.length"
      :top="68"
      floating
      @zoom-out="zoomMindmap(-0.1)"
      @reset="resetZoom"
      @zoom-in="zoomMindmap(0.1)"
    />

    <div
      v-if="normalizedAssets.length"
      ref="semanticX6Ref"
      class="question-x6-mindmap"
    />

    <div
      v-else
      class="question-graph-empty"
    >
      <!-- 空占位极简（用户 2026-09-25）：一句现状 + 一句下一步 + 必要入口，不要徽标/卡片 -->
      <div class="semantic-empty-body">
        <h3>{{ $t('还没有问数语义') }}</h3>
        <p>{{ $t('问数语义是问数时用到的术语、规则和指标。点「一键提取」，AI 会从业务问题、知识资产和源结构中生成。') }}</p>
        <WorkbenchEmptyActions
          tab="analyticsSemantics"
          @action="action => emit('primary-action', action)"
        />
      </div>
    </div>
  </section>
</template>

<style scoped>
.analytics-semantic-workspace {
  position: relative;
  min-width: 0;
  min-height: 0;
  height: 100%;
  display: flex;
  flex-direction: column;
  overflow: hidden;
  background:
    linear-gradient(#eef2f7 1px, transparent 1px),
    linear-gradient(90deg, #eef2f7 1px, transparent 1px),
    #fbfcff;
  background-size: 28px 28px;
}

.question-x6-mindmap {
  width: 100%;
  min-height: 0;
  flex: 1;
  cursor: grab;
}

.question-x6-mindmap:active {
  cursor: grabbing;
}

.question-x6-mindmap :deep(.x6-node) {
  cursor: pointer;
}

.question-x6-mindmap :deep([data-action='toggle']) {
  pointer-events: visiblePainted;
}

.question-mindmap-stat {
  flex: 0 0 auto;
  color: #64748b;
  font-size: 11px;
  line-height: 18px;
  white-space: nowrap;
}

.question-mindmap-stat::before {
  content: '';
  display: inline-block;
  width: 1px;
  height: 10px;
  margin-right: 8px;
  vertical-align: -1px;
  background: #e2e8f0;
}

.question-graph-empty {
  height: 100%;
  min-height: 420px;
  display: grid;
  place-items: center;
  padding: 24px;
}

.semantic-empty-body {
  max-width: 460px;
  display: grid;
  justify-items: center;
  gap: 4px;
  text-align: center;
}

.semantic-empty-body h3 {
  margin: 0;
  color: #334155;
  font-size: 15px;
  font-weight: 600;
  line-height: 22px;
}

.semantic-empty-body p {
  margin: 0;
  color: #94a3b8;
  font-size: 13px;
  line-height: 20px;
}

.semantic-empty-body :deep(.workbench-empty-actions) {
  justify-content: center;
  margin-top: 12px;
}

</style>
