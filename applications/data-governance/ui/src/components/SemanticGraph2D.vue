<script setup>
import { nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import ForceGraph2D from 'force-graph'
import { forceCenter, forceCollide, forceRadial, forceX, forceY } from 'd3-force'
import { t } from '@/i18n'

const props = defineProps({
  nodes: { type: Array, default: () => [] },
  links: { type: Array, default: () => [] },
  typeLabelMap: { type: Object, default: () => ({}) },
  height: { type: [Number, String], default: '100%' },
  labelMode: { type: String, default: 'full' },
})

const emit = defineEmits(['node-click'])

const graphRef = ref(null)
const currentZoom = ref(1)
let graph = null
let resizeObserver = null
let mounted = false

const TYPE_COLORS = {
  pack: '#4f46e5',
  community: '#2563eb',
  group: '#64748b',
  object: '#4f46e5',
  attribute: '#16a34a',
  relation: '#0891b2',
  term: '#db2777',
  rule: '#ea580c',
  flow: '#7c3aed',
  metric: '#059669',
  code_set: '#ca8a04',
  quality_constraint: '#dc2626',
  scenario: '#2563eb',
  standard_source: '#475569',
  other: '#64748b',
}

function cloneGraphData() {
  return {
    nodes: props.nodes.map(node => {
      const cloned = { ...node }
      if (Number.isFinite(cloned.targetX) && !Number.isFinite(cloned.x)) cloned.x = cloned.targetX
      if (Number.isFinite(cloned.targetY) && !Number.isFinite(cloned.y)) cloned.y = cloned.targetY
      return cloned
    }),
    links: props.links.map(link => ({ ...link })),
  }
}

function getNodeColor(node) {
  return node.color || TYPE_COLORS[node.type] || TYPE_COLORS.other
}

function getNodeRadius(node) {
  if (node.level === 'center') return 20
  if (node.level === 'category') return 13
  if (node.level === 'leaf') return node.type === 'attribute' ? 4.5 : 6
  if (node.type === 'community') return 16
  if (node.level === 'group') return 14
  if (node.level === 'material_group') return 9
  if (node.level === 'attachment') return 7
  if (node.type === 'object') return 11
  return 9
}

function getNodeLabel(node) {
  return node.title || node.label || node.name || node.id || ''
}

function getNodeTypeLabel(node) {
  if (node.level === 'center') return t('知识素材包')
  if (node.type === 'community') return node.typeLabel || t('业务主题')
  if (node.level === 'group') return props.typeLabelMap[node.type] || node.label || node.type || ''
  return props.typeLabelMap[node.type] || node.type || ''
}

function fitCanvasText(ctx, text, maxWidth, minChars = 4) {
  const raw = String(text || '').trim()
  if (!raw) return ''
  if (ctx.measureText(raw).width <= maxWidth) return raw
  const chars = Array.from(raw)
  while (chars.length > minChars && ctx.measureText(`${chars.join('')}...`).width > maxWidth) {
    chars.pop()
  }
  return `${chars.join('')}...`
}

function getNodeSummary(node) {
  return String(node.summary || node.description || '').replace(/\s+/g, ' ').trim()
}

function formatNodeChildCount(node) {
  const count = Number(node.childCount)
  if (!Number.isFinite(count) || count <= 0) return ''
  if (count > 999) return '999+'
  return String(count)
}

function fitToScreen(duration = 400) {
  if (!graph) return
  graph.zoomToFit(duration, 64)
  window.setTimeout(() => {
    if (!graph) return
    const zoom = graph.zoom()
    if (zoom > 1.15) graph.zoom(1.15, 180)
  }, duration + 40)
}

function zoomIn() {
  if (!graph) return
  graph.zoom(graph.zoom() * 1.25, 240)
}

function zoomOut() {
  if (!graph) return
  graph.zoom(graph.zoom() / 1.25, 240)
}

function drawRoundedRect(ctx, x, y, width, height, radius) {
  const r = Math.min(radius, width / 2, height / 2)
  ctx.beginPath()
  ctx.moveTo(x + r, y)
  ctx.lineTo(x + width - r, y)
  ctx.quadraticCurveTo(x + width, y, x + width, y + r)
  ctx.lineTo(x + width, y + height - r)
  ctx.quadraticCurveTo(x + width, y + height, x + width - r, y + height)
  ctx.lineTo(x + r, y + height)
  ctx.quadraticCurveTo(x, y + height, x, y + height - r)
  ctx.lineTo(x, y + r)
  ctx.quadraticCurveTo(x, y, x + r, y)
  ctx.closePath()
}

function drawNode(node, ctx, globalScale) {
  if (!Number.isFinite(node.x) || !Number.isFinite(node.y)) return

  const radius = getNodeRadius(node)
  const color = getNodeColor(node)
  const isCenter = node.level === 'center'
  const isGroup = node.level === 'group' || node.level === 'category'
  const isLeaf = node.level === 'leaf'

  ctx.beginPath()
  ctx.arc(node.x, node.y, radius, 0, Math.PI * 2)
  ctx.fillStyle = color
  ctx.globalAlpha = isGroup ? 0.88 : 1
  ctx.fill()
  ctx.globalAlpha = 1

  ctx.lineWidth = isCenter ? 3 : 2
  ctx.strokeStyle = isCenter ? 'rgba(79, 70, 229, 0.22)' : 'rgba(255, 255, 255, 0.95)'
  ctx.stroke()

  const childCountLabel = formatNodeChildCount(node)
  if (childCountLabel) {
    ctx.font = `600 ${9 / Math.max(globalScale, 0.82)}px -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif`
    const badgeWidth = Math.max(ctx.measureText(childCountLabel).width + 10 / globalScale, 18 / globalScale)
    const badgeHeight = 16 / globalScale
    const badgeX = node.x + radius * 0.48
    const badgeY = node.y - radius - badgeHeight * 0.48
    drawRoundedRect(ctx, badgeX, badgeY, badgeWidth, badgeHeight, badgeHeight / 2)
    ctx.fillStyle = 'rgba(255, 255, 255, 0.96)'
    ctx.fill()
    ctx.strokeStyle = color
    ctx.lineWidth = 1.1 / globalScale
    ctx.stroke()
    ctx.fillStyle = '#334155'
    ctx.textAlign = 'center'
    ctx.textBaseline = 'middle'
    ctx.fillText(childCountLabel, badgeX + badgeWidth / 2, badgeY + badgeHeight / 2)
  }

  if (isLeaf && props.labelMode === 'compact' && globalScale < 1.85) return

  const title = getNodeLabel(node)
  const typeLabel = getNodeTypeLabel(node)
  const nameOnly = props.labelMode === 'names'
  const compact = props.labelMode === 'compact' || nameOnly
  const titleFontSize = nameOnly ? 10 : isCenter ? 13 : isGroup ? 12 : 10
  const tagFontSize = 9
  const titleY = node.y + radius + 8
  const maxTitleWidth = nameOnly ? 118 : compact ? (isCenter ? 220 : isGroup ? 168 : 132) : (isCenter ? 220 : isGroup ? 168 : 148)

  ctx.font = `600 ${titleFontSize}px -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif`
  const displayTitle = fitCanvasText(ctx, title, maxTitleWidth)

  ctx.font = `500 ${tagFontSize}px -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif`
  const summary = getNodeSummary(node)
  const showSummary = !compact && summary && globalScale >= 0.72
  const displaySummary = showSummary ? fitCanvasText(ctx, summary, maxTitleWidth, 8) : ''

  const titleWidth = Math.min(ctx.measureText(displayTitle).width, maxTitleWidth)
  const tagWidth = compact ? 0 : Math.min(ctx.measureText(typeLabel).width + 14, maxTitleWidth)
  const summaryWidth = displaySummary ? Math.min(ctx.measureText(displaySummary).width + 14, maxTitleWidth) : 0
  const labelWidth = Math.max(titleWidth + 18, tagWidth, summaryWidth, 52)
  const labelHeight = nameOnly ? 24 : compact ? 28 : (displaySummary ? (isCenter ? 53 : 49) : (isCenter ? 38 : 34))
  const labelX = node.x - labelWidth / 2
  const labelY = titleY

  drawRoundedRect(ctx, labelX, labelY, labelWidth, labelHeight, 8 / globalScale)
  ctx.fillStyle = 'rgba(255, 255, 255, 0.94)'
  ctx.fill()
  ctx.strokeStyle = 'rgba(226, 232, 240, 0.9)'
  ctx.lineWidth = 1 / globalScale
  ctx.stroke()

  ctx.fillStyle = '#0f172a'
  ctx.textAlign = 'center'
  ctx.textBaseline = 'top'
  ctx.font = `600 ${titleFontSize}px -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif`
  ctx.fillText(displayTitle, node.x, labelY + (nameOnly ? 6 : compact ? 7 : 5))

  if (compact) return

  ctx.fillStyle = '#64748b'
  ctx.font = `500 ${tagFontSize}px -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif`
  ctx.fillText(typeLabel, node.x, labelY + titleFontSize + 10)

  if (displaySummary) {
    ctx.fillStyle = '#94a3b8'
    ctx.font = `500 ${tagFontSize}px -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif`
    ctx.fillText(displaySummary, node.x, labelY + titleFontSize + 23)
  }
}

function paintNodePointerArea(node, color, ctx, globalScale = 1) {
  if (!Number.isFinite(node.x) || !Number.isFinite(node.y)) return

  const radius = getNodeRadius(node)
  const isCenter = node.level === 'center'
  const isGroup = node.level === 'group' || node.level === 'category'
  const compact = props.labelMode === 'compact'
  const titleFontSize = isCenter ? 13 : isGroup ? 12 : 11
  const titleY = node.y + radius + 8
  const maxTitleWidth = compact ? (isCenter ? 220 : isGroup ? 168 : 132) : (isCenter ? 220 : isGroup ? 168 : 148)

  ctx.font = `600 ${titleFontSize}px -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif`
  const title = fitCanvasText(ctx, getNodeLabel(node), maxTitleWidth)
  const titleWidth = Math.min(ctx.measureText(title).width, maxTitleWidth)
  const labelWidth = Math.max(titleWidth + 22, 56)
  const labelHeight = compact ? 30 : 40

  ctx.fillStyle = color
  ctx.beginPath()
  ctx.arc(node.x, node.y, radius + 5 / globalScale, 0, Math.PI * 2)
  ctx.fill()
  drawRoundedRect(ctx, node.x - labelWidth / 2, titleY, labelWidth, labelHeight, 8 / globalScale)
  ctx.fill()
  const childCountLabel = formatNodeChildCount(node)
  if (childCountLabel) {
    const badgeWidth = Math.max(ctx.measureText(childCountLabel).width + 14, 24)
    drawRoundedRect(ctx, node.x + radius * 0.4, node.y - radius - 12, badgeWidth, 20, 10)
    ctx.fill()
  }
}

function drawLink(link, ctx) {
  const source = link.source
  const target = link.target
  if (!source || !target || !Number.isFinite(source.x) || !Number.isFinite(target.x)) return

  ctx.beginPath()
  ctx.moveTo(source.x, source.y)
  ctx.lineTo(target.x, target.y)
  const isSemanticRelation = link.kind === 'semantic_relation'
  if (link.kind === 'material_context') ctx.setLineDash([4, 6])
  ctx.strokeStyle = link.kind === 'contains'
    ? 'rgba(148, 163, 184, 0.14)'
    : link.kind === 'material_context'
      ? 'rgba(8, 145, 178, 0.18)'
      : 'rgba(79, 70, 229, 0.46)'
  ctx.lineWidth = link.kind === 'contains' ? 0.8 : link.kind === 'material_context' ? 1 : isSemanticRelation ? 1.8 : 1.5
  ctx.stroke()
  if (link.kind === 'material_context') ctx.setLineDash([])

  if (isSemanticRelation && link.label) {
    const midX = (source.x + target.x) / 2
    const midY = (source.y + target.y) / 2
    const text = fitCanvasText(ctx, link.label, 92, 2)
    ctx.font = '600 10px -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif'
    const width = Math.min(ctx.measureText(text).width + 14, 108)
    drawRoundedRect(ctx, midX - width / 2, midY - 10, width, 20, 10)
    ctx.fillStyle = 'rgba(255, 255, 255, 0.96)'
    ctx.fill()
    ctx.strokeStyle = 'rgba(165, 180, 252, 0.72)'
    ctx.lineWidth = 1
    ctx.stroke()
    ctx.fillStyle = '#3730a3'
    ctx.textAlign = 'center'
    ctx.textBaseline = 'middle'
    ctx.fillText(text, midX, midY)
  }
}

function updateGraphData() {
  if (!graph) return
  const data = cloneGraphData()
  const hasCenterNode = data.nodes.some(node => node.level === 'center')
  const hasTargetPositionedNodes = data.nodes.some(node => (
    Number.isFinite(node.targetX) && Number.isFinite(node.targetY)
  ))
  graph.graphData(data)

  graph.d3Force('collision', forceCollide().radius(node => {
    if (node.level === 'leaf') return getNodeRadius(node) + 8
    if (node.level === 'category') return getNodeRadius(node) + 38
    return getNodeRadius(node) + 46
  }).strength(0.86))

  const charge = graph.d3Force('charge')
  if (charge) charge.strength(hasCenterNode ? -62 : -95)

  const linkForce = graph.d3Force('link')
  if (linkForce) {
    linkForce
      .id(node => node.id)
      .distance(link => link.kind === 'contains' ? 120 : link.kind === 'material_context' ? 120 : 138)
      .strength(link => link.kind === 'contains' ? 0.055 : link.kind === 'material_context' ? 0.025 : 0.05)
  }

  graph.d3Force('center', (hasCenterNode || hasTargetPositionedNodes) ? null : forceCenter(0, 0))
  graph.d3Force('x', (hasCenterNode || hasTargetPositionedNodes)
    ? forceX(node => Number.isFinite(node.targetX) ? node.targetX : 0).strength(node => {
      if (node.level === 'center') return 0.95
      if (node.level === 'category') return 0.72
      if (node.level === 'leaf') return hasTargetPositionedNodes ? 0.78 : 0.46
      return 0.28
    })
    : null)
  graph.d3Force('y', (hasCenterNode || hasTargetPositionedNodes)
    ? forceY(node => Number.isFinite(node.targetY) ? node.targetY : 0).strength(node => {
      if (node.level === 'center') return 0.95
      if (node.level === 'category') return 0.72
      if (node.level === 'leaf') return hasTargetPositionedNodes ? 0.78 : 0.46
      return 0.28
    })
    : null)
  graph.d3Force('radial', forceRadial(node => {
    if (hasTargetPositionedNodes && !hasCenterNode) return Math.hypot(node.targetX || 0, node.targetY || 0)
    if (Number.isFinite(node.layerRadius)) return node.layerRadius
    if (!hasCenterNode) {
      if (node.level === 'material_group') return 250
      if (node.level === 'group' || node.type === 'community') return 150
      return 170
    }
    if (node.level === 'center') return 0
    if (node.level === 'category') return 145
    if (node.level === 'leaf') return node.layerRadius || 320
    if (node.level === 'group') return 120
    return 210
  }, 0, 0).strength(node => {
    if (hasTargetPositionedNodes && !hasCenterNode) return 0.08
    if (!hasCenterNode) return node.level === 'material_group' ? 0.34 : node.type === 'community' ? 0.28 : 0.12
    if (node.level === 'leaf') return 0.32
    if (node.level === 'category') return 0.72
    return node.level === 'center' ? 0.95 : 0.38
  }))

  graph.cooldownTicks(120)
  graph.d3ReheatSimulation()
  window.setTimeout(() => fitToScreen(500), 520)
}

function initGraph() {
  if (!graphRef.value || graph) return
  graph = ForceGraph2D()(graphRef.value)
    .backgroundColor('rgba(255,255,255,0)')
    .nodeId('id')
    .nodeLabel(node => `${getNodeLabel(node)}\n${node.summary || ''}`)
    .linkSource('source')
    .linkTarget('target')
    .nodeCanvasObject(drawNode)
    .nodePointerAreaPaint(paintNodePointerArea)
    .linkCanvasObject(drawLink)
    .linkDirectionalParticles(0)
    .enableNodeDrag(true)
    .onNodeClick(node => emit('node-click', node))
    .onZoom(transform => {
      currentZoom.value = transform.k || 1
    })

  resizeObserver = new ResizeObserver(entries => {
    const rect = entries[0]?.contentRect
    if (!rect || !graph) return
    graph.width(rect.width)
    graph.height(rect.height)
    fitToScreen(180)
  })
  resizeObserver.observe(graphRef.value)
  updateGraphData()
}

watch(() => [props.nodes, props.links], () => updateGraphData(), { deep: true })

onMounted(() => {
  mounted = true
  nextTick(() => {
    if (mounted) initGraph()
  })
})

onBeforeUnmount(() => {
  mounted = false
  if (resizeObserver) {
    resizeObserver.disconnect()
    resizeObserver = null
  }
  if (graph) {
    try { graph.pauseAnimation() } catch (_) {}
    try { graph.graphData({ nodes: [], links: [] }) } catch (_) {}
  }
  graph = null
})
</script>

<template>
  <div
    class="semantic-graph"
    :style="{ height: typeof height === 'number' ? `${height}px` : height }"
  >
    <div
      ref="graphRef"
      class="semantic-graph__canvas"
    />
    <div class="semantic-graph__controls">
      <a-tooltip :title="$t('放大')" placement="left">
        <button type="button" @click="zoomIn">+</button>
      </a-tooltip>
      <span>{{ Math.round(currentZoom * 100) }}%</span>
      <a-tooltip :title="$t('缩小')" placement="left">
        <button type="button" @click="zoomOut">-</button>
      </a-tooltip>
      <a-tooltip :title="$t('适应屏幕')" placement="left">
        <button type="button" @click="fitToScreen()">Fit</button>
      </a-tooltip>
    </div>
  </div>
</template>

<style scoped>
.semantic-graph {
  position: relative;
  width: 100%;
  min-height: 360px;
  overflow: hidden;
}

.semantic-graph__canvas {
  position: absolute;
  inset: 0;
}

.semantic-graph__canvas :deep(canvas) {
  cursor: grab;
  outline: none;
}

.semantic-graph__canvas :deep(canvas:active) {
  cursor: grabbing;
}

.semantic-graph__controls {
  position: absolute;
  top: 12px;
  right: 12px;
  z-index: 2;
  display: grid;
  gap: 3px;
  justify-items: center;
  padding: 6px;
  border: 1px solid rgba(226, 232, 240, 0.92);
  border-radius: 8px;
  background: rgba(255, 255, 255, 0.92);
  box-shadow: 0 8px 20px rgba(15, 23, 42, 0.08);
}

.semantic-graph__controls button {
  width: 28px;
  height: 28px;
  border: 0;
  border-radius: 6px;
  background: transparent;
  color: #475569;
  cursor: pointer;
  font-size: 12px;
  line-height: 1;
}

.semantic-graph__controls button:hover {
  background: #f1f5f9;
  color: #4f46e5;
}

.semantic-graph__controls span {
  color: #94a3b8;
  font-size: 11px;
}
</style>
