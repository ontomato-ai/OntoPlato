<template>
  <div class="evidence-chain-x6">
    <div
      v-show="hasContent"
      ref="graphContainer"
      class="evidence-chain-graph"
    />
    <div
      v-if="!hasContent"
      class="evidence-chain-empty"
    >
      <p class="inspector-note">
        {{ emptyText }}
      </p>
      <div
        v-if="requirementGroups.length"
        class="evidence-chain-requirements"
      >
        <div
          v-for="group in requirementGroups"
          :key="group.key"
          class="evidence-chain-requirement-row"
        >
          <span class="evidence-chain-requirement-label">{{ group.label }}</span>
          <span class="evidence-chain-requirement-value">{{ group.values.join('、') }}</span>
        </div>
      </div>
    </div>
    <div
      v-if="hasContent"
      class="evidence-chain-summary"
    >
      {{ summaryText }}
    </div>
  </div>
</template>

<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { Graph } from '@antv/x6'
import { t } from '@/i18n'

const props = defineProps({
  nodes: { type: Array, default: () => [] },
  edges: { type: Array, default: () => [] },
  summary: { type: Object, default: () => ({}) },
  emptyText: { type: String, default: '本次验证没有保存可核对的对象、关系、字段或规则依据。' },
  requirements: { type: Array, default: () => [] },
})

const graphContainer = ref(null)
let graph = null

const hasContent = computed(() => (props.nodes || []).some(node => node.kind === 'object'))
const requirementGroups = computed(() => (Array.isArray(props.requirements) ? props.requirements : [])
  .map((group, index) => ({
    key: String(group?.key || `requirement-${index}`),
    label: String(group?.label || '').trim(),
    values: (Array.isArray(group?.values) ? group.values : [])
      .map(value => String(value ?? '').trim()).filter(Boolean),
  }))
  .filter(group => group.label && group.values.length))

const summaryText = computed(() => {
  const parts = []
  if (props.summary?.objectCount) parts.push(t('{0} 个对象', [props.summary.objectCount]))
  if (props.summary?.relationCount) parts.push(t('{0} 条关系', [props.summary.relationCount]))
  if (props.summary?.attributeCount) parts.push(t('{0} 个字段', [props.summary.attributeCount]))
  return parts.length ? t('支撑链路：{0}', [parts.join('、')]) : ''
})

const OBJECT_WIDTH = 168
const OBJECT_HEIGHT = 54
const ATTRIBUTE_WIDTH = 152
const ATTRIBUTE_HEIGHT = 34
const H_GAP = 130
const V_GAP = 18
const ARROW_INSET = 12

function orderObjectNodes() {
  const objectNodes = (props.nodes || []).filter(node => node.kind === 'object')
  const relationEdges = (props.edges || []).filter(edge => edge.kind === 'relationship')
  if (!objectNodes.length || !relationEdges.length) return objectNodes
  const byId = Object.fromEntries(objectNodes.map(node => [node.id, node]))
  const indegree = Object.fromEntries(objectNodes.map(node => [node.id, 0]))
  const adjacency = Object.fromEntries(objectNodes.map(node => [node.id, []]))
  relationEdges.forEach(edge => {
    if (byId[edge.from] && byId[edge.to]) {
      adjacency[edge.from].push(edge.to)
      indegree[edge.to] += 1
    }
  })
  const queue = objectNodes.filter(node => indegree[node.id] === 0).map(node => node.id)
  const ordered = []
  while (queue.length) {
    const id = queue.shift()
    ordered.push(id)
    adjacency[id].forEach(next => {
      indegree[next] -= 1
      if (indegree[next] === 0) queue.push(next)
    })
  }
  objectNodes.forEach(node => {
    if (!ordered.includes(node.id)) ordered.push(node.id)
  })
  return ordered.map(id => byId[id]).filter(Boolean)
}

function buildCells() {
  const objects = orderObjectNodes()
  const attributesByEntity = {}
  ;(props.nodes || []).forEach(node => {
    if (node.kind !== 'attribute') return
    const entity = node.entity || ''
    if (!entity) return
    if (!attributesByEntity[entity]) attributesByEntity[entity] = []
    attributesByEntity[entity].push(node)
  })

  const x6Nodes = []
  const x6Edges = []
  const objectX = Object.fromEntries(objects.map((node, index) => [node.id, index * (OBJECT_WIDTH + H_GAP)]))
  let maxY = 0

  objects.forEach(node => {
    const x = objectX[node.id]
    const y = 0
    const missing = node.status === 'missing'
    x6Nodes.push({
      id: node.id,
      shape: 'rect',
      x,
      y,
      width: OBJECT_WIDTH,
      height: OBJECT_HEIGHT,
      zIndex: 2,
      markup: [
        { tagName: 'rect', selector: 'body' },
        { tagName: 'text', selector: 'typeLabel' },
        { tagName: 'text', selector: 'label' },
      ],
      attrs: {
        body: {
          fill: missing ? '#fef2f2' : '#f8fafc',
          stroke: missing ? '#fca5a5' : '#cbd5e1',
          strokeWidth: 1.5,
          rx: 8,
          ry: 8,
        },
        typeLabel: {
          text: t('对象'),
          fill: '#64748b',
          fontSize: 9,
          fontWeight: 700,
          refX: 10,
          refY: 8,
          textAnchor: 'start',
          textVerticalAnchor: 'top',
        },
        label: {
          text: node.label || node.entity || node.id,
          fill: missing ? '#b91c1c' : '#0f172a',
          fontSize: 12,
          fontWeight: 700,
          refX: 10,
          refY: '60%',
          textAnchor: 'start',
          textVerticalAnchor: 'middle',
          textWrap: { width: OBJECT_WIDTH - 20, height: OBJECT_HEIGHT - 22, ellipsis: true },
        },
      },
    })

    const attrs = attributesByEntity[node.id] || []
    attrs.forEach((attr, attrIndex) => {
      const ax = x
      const ay = y + OBJECT_HEIGHT + V_GAP + attrIndex * (ATTRIBUTE_HEIGHT + 6)
      const attrMissing = attr.status === 'missing'
      x6Nodes.push({
        id: attr.id,
        shape: 'rect',
        x: ax,
        y: ay,
        width: ATTRIBUTE_WIDTH,
        height: ATTRIBUTE_HEIGHT,
        zIndex: 2,
        markup: [
          { tagName: 'rect', selector: 'body' },
          { tagName: 'text', selector: 'typeLabel' },
          { tagName: 'text', selector: 'label' },
        ],
        attrs: {
          body: {
            fill: attrMissing ? '#fee2e2' : '#eef2ff',
            stroke: attrMissing ? '#fca5a5' : '#c7d2fe',
            strokeWidth: 1.2,
            rx: 6,
            ry: 6,
          },
          typeLabel: {
            text: t('字段'),
            fill: '#818cf8',
            fontSize: 9,
            fontWeight: 700,
            refX: 8,
            refY: 4,
            textAnchor: 'start',
            textVerticalAnchor: 'top',
          },
          label: {
            text: attr.label || attr.attribute || attr.id,
            fill: attrMissing ? '#b91c1c' : '#4f46e5',
            fontSize: 11,
            fontWeight: 600,
            refX: 8,
            refY: '58%',
            textAnchor: 'start',
            textVerticalAnchor: 'middle',
            textWrap: { width: ATTRIBUTE_WIDTH - 16, height: ATTRIBUTE_HEIGHT - 14, ellipsis: true },
          },
        },
      })
      x6Edges.push({
        id: `attr-${node.id}-${attr.id}`,
        source: { cell: node.id, anchor: { name: 'bottom' } },
        target: { cell: attr.id, anchor: { name: 'top' } },
        zIndex: 1,
        attrs: { line: { stroke: '#cbd5e1', strokeWidth: 1.4, targetMarker: null } },
        connector: { name: 'smooth' },
        router: { name: 'normal' },
      })
      maxY = Math.max(maxY, ay + ATTRIBUTE_HEIGHT)
    })
    maxY = Math.max(maxY, y + OBJECT_HEIGHT)
  })

  const relationEdges = (props.edges || []).filter(edge => edge.kind === 'relationship')
  relationEdges.forEach((edge, index) => {
    if (!objectX[edge.from] && objectX[edge.from] !== 0) return
    if (!objectX[edge.to] && objectX[edge.to] !== 0) return
    const label = edge.label || edge.relation || ''
    x6Edges.push({
      id: `rel-${edge.from}-${edge.to}-${index}`,
      source: { cell: edge.from, anchor: { name: 'right' } },
      target: { cell: edge.to, anchor: { name: 'left' } },
      zIndex: 1,
      attrs: {
        line: {
          stroke: edge.status === 'missing' ? '#fca5a5' : '#94a3b8',
          strokeWidth: 1.6,
          targetMarker: {
            name: 'block',
            size: 8,
            args: { size: 8 },
          },
        },
      },
      connector: { name: 'smooth', args: { direction: 'H' } },
      router: { name: 'normal' },
      ...(label ? {
        labels: [{
          position: 0.5,
          attrs: {
            body: {
              fill: '#ffffff',
              stroke: '#e2e8f0',
              strokeWidth: 1,
              rx: 8,
              ry: 8,
              refWidth: '140%',
              refHeight: '200%',
              refX: '-20%',
              refY: '-50%',
            },
            label: {
              text: label,
              fill: '#1e293b',
              fontSize: 12,
              fontWeight: 700,
            },
          },
        }],
      } : {}),
    })
  })

  return { x6Nodes, x6Edges }
}

function render() {
  if (!graph || !graphContainer.value) return
  if (!hasContent.value) {
    graph.clearCells()
    return
  }
  const { x6Nodes, x6Edges } = buildCells()
  graph.resetCells([
    ...x6Nodes.map(node => graph.createNode(node)),
    ...x6Edges.map(edge => graph.createEdge(edge)),
  ])
  // 等浏览器完成本次布局后再缩放适配，避免切换问题时容器尺寸尚未稳定导致空白。
  requestAnimationFrame(() => {
    if (!graph) return
    graph.zoomToFit({
      padding: { top: 28, right: 24, bottom: 28, left: 24 },
      maxScale: 0.92,
      minScale: 0.35,
    })
  })
}

onMounted(() => {
  graph = new Graph({
    container: graphContainer.value,
    autoResize: true,
    background: { color: 'transparent' },
    grid: false,
    panning: true,
    interacting: { nodeMovable: true, edgeMovable: false, magnetConnectable: false },
    mousewheel: {
      enabled: true,
      modifiers: [],
      factor: 1.18,
      minScale: 0.3,
      maxScale: 1.4,
      zoomAtMousePosition: true,
    },
  })
  render()
})

watch(() => [props.nodes, props.edges], async () => {
  await nextTick()
  if (graph && hasContent.value) graph.resize()
  render()
}, { deep: true, flush: 'post' })

onBeforeUnmount(() => {
  if (graph) {
    graph.dispose?.()
    graph = null
  }
})
</script>

<style scoped>
.evidence-chain-x6 {
  min-width: 0;
  display: grid;
  gap: 8px;
}

.evidence-chain-graph {
  position: relative;
  width: 100%;
  min-height: 0;
  height: 340px;
  max-height: 340px;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  background:
    radial-gradient(circle, rgba(148, 163, 184, .12) 1px, transparent 1.2px) 0 0 / 16px 16px,
    #fbfcfe;
  overflow: hidden;
}

.evidence-chain-empty {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 10px;
  min-height: 176px;
  padding: 22px 18px;
  border: 1px dashed #cbd5e1;
  border-radius: 8px;
  background: #f8fafc;
  color: #64748b;
  text-align: center;
  box-sizing: border-box;
}

.evidence-chain-empty .inspector-note {
  margin: 0;
  max-width: 560px;
  color: #64748b;
  font-size: 13px;
  line-height: 1.6;
}

.evidence-chain-requirements {
  display: grid;
  gap: 6px;
  width: min(100%, 560px);
  margin-top: 2px;
  text-align: left;
}

.evidence-chain-requirement-row {
  display: grid;
  grid-template-columns: 86px minmax(0, 1fr);
  gap: 10px;
  padding: 7px 10px;
  border-radius: 6px;
  background: #eef2f7;
  font-size: 12px;
  line-height: 1.5;
}

.evidence-chain-requirement-label {
  color: #475569;
  font-weight: 600;
}

.evidence-chain-requirement-value {
  color: #1e293b;
  overflow-wrap: anywhere;
}

.evidence-chain-summary {
  color: #64748b;
  font-size: 12px;
}
</style>
