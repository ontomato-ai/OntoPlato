<template>
  <div class="knowledge-flow-diagram">
    <div
      v-if="orderedNodes.length"
      class="flow-diagram-canvas"
    >
      <template
        v-for="(node, index) in orderedNodes"
        :key="node.id"
      >
        <div
          class="flow-diagram-node"
          :class="`flow-diagram-node--${node.kindKey}`"
        >
          <div class="flow-diagram-node-head">
            <span class="flow-diagram-kind">{{ node.kindLabel }}</span>
            <em v-if="node.actor">{{ node.actor }}</em>
          </div>
          <strong class="flow-diagram-name">{{ node.name }}</strong>
          <p
            v-if="node.description"
            class="flow-diagram-desc"
          >
            {{ node.description }}
          </p>
          <div
            v-if="branchChipsFor(node.id).length"
            class="flow-diagram-branches"
          >
            <span
              v-for="(chip, chipIndex) in branchChipsFor(node.id)"
              :key="`${node.id}-branch-${chipIndex}`"
            >
              {{ chip }}
            </span>
          </div>
        </div>
        <div
          v-if="index < orderedNodes.length - 1"
          class="flow-diagram-connector"
        >
          <span
            v-if="connectorLabels[index]"
            class="flow-diagram-edge-label"
          >
            {{ connectorLabels[index] }}
          </span>
          <svg
            viewBox="0 0 12 22"
            aria-hidden="true"
          >
            <line
              x1="6"
              y1="1"
              x2="6"
              y2="15"
            />
            <polygon points="6,22 1,13 11,13" />
          </svg>
        </div>
      </template>
    </div>
    <p
      v-if="!orderedNodes.length"
      class="inspector-note"
    > {{ $t('该流程还没有可展示的节点。') }} </p>
    <div
      v-if="participants.length"
      class="flow-diagram-participants"
    >
      <span class="flow-diagram-participants-title">{{ $t('参与者') }}</span>
      <span
        v-for="(participant, index) in participants"
        :key="`participant-${participant}-${index}`"
        class="flow-diagram-participant"
      >
        {{ participant }}
      </span>
    </div>
  </div>
</template>

<script setup>
import { computed } from 'vue'
import { t } from '@/i18n'

const props = defineProps({
  nodes: { type: Array, default: () => [] },
  edges: { type: Array, default: () => [] },
  participants: { type: Array, default: () => [] },
})

const FLOW_NODE_KINDS = {
  activity: { label: t('活动'), tone: 'activity' },
  state: { label: t('状态'), tone: 'state' },
  event: { label: t('事件'), tone: 'event' },
  participant: { label: t('对象'), tone: 'participant' },
  gateway: { label: t('判断'), tone: 'gateway' },
  decision: { label: t('判断'), tone: 'gateway' },
  start: { label: t('开始'), tone: 'gateway' },
  end: { label: t('结束'), tone: 'gateway' },
}

function normalizeNode(rawNode = {}, index = 0) {
  if (typeof rawNode === 'string') {
    const name = rawNode.trim()
    return {
      id: `step_${index + 1}`,
      name: name || t('节点{0}', [index + 1]),
      kindKey: 'activity',
      kindLabel: t('活动'),
      actor: '',
      description: '',
    }
  }
  const name = String(
    rawNode.name || rawNode.action || rawNode.label || rawNode.title
      || rawNode.step_name || rawNode.step || '',
  ).trim()
  const rawKind = String(rawNode.kind || rawNode.node_type || rawNode.type || rawNode.role || 'activity').toLowerCase()
  const kind = FLOW_NODE_KINDS[rawKind] || FLOW_NODE_KINDS.activity
  return {
    id: String(rawNode.id || rawNode.node_id || rawNode.key || `step_${index + 1}`),
    name: name || t('节点{0}', [index + 1]),
    kindKey: kind.tone,
    kindLabel: kind.label,
    actor: String(rawNode.actor || rawNode.owner || rawNode.participant || rawNode.responsible || '').trim(),
    description: String(rawNode.description || rawNode.definition || rawNode.output || rawNode.result || '').trim(),
  }
}

function normalizeEdges() {
  const rawEdges = Array.isArray(props.edges) ? props.edges : []
  return rawEdges.map(rawEdge => {
    if (typeof rawEdge === 'string') return { source: '', target: rawEdge, label: '', type: '' }
    return {
      source: String(rawEdge.source || rawEdge.from || rawEdge.source_id || '').trim(),
      target: String(rawEdge.target || rawEdge.to || rawEdge.target_id || '').trim(),
      label: String(rawEdge.label || rawEdge.name || rawEdge.condition || rawEdge.action || rawEdge.description || '').trim(),
      type: String(rawEdge.type || rawEdge.edge_type || '').toLowerCase(),
    }
  }).filter(edge => edge.source || edge.target)
}

const normalizedNodes = computed(() => props.nodes.map(normalizeNode))
const normalizedEdges = computed(() => normalizeEdges())

const orderedNodes = computed(() => {
  const nodes = normalizedNodes.value
  const edges = normalizedEdges.value
  const nodeIds = new Set(nodes.map(node => node.id))
  const indegree = new Map(nodes.map(node => [node.id, 0]))
  const adjacency = new Map(nodes.map(node => [node.id, []]))
  edges.forEach(edge => {
    if (!nodeIds.has(edge.source) || !nodeIds.has(edge.target) || edge.source === edge.target) return
    adjacency.get(edge.source).push(edge.target)
    indegree.set(edge.target, indegree.get(edge.target) + 1)
  })
  const ordered = []
  const visited = new Set()
  const queue = nodes.filter(node => indegree.get(node.id) === 0).map(node => node.id)
  while (queue.length) {
    const id = queue.shift()
    if (visited.has(id)) continue
    visited.add(id)
    ordered.push(nodes.find(node => node.id === id))
    adjacency.get(id).forEach(next => {
      indegree.set(next, indegree.get(next) - 1)
      if (indegree.get(next) === 0) queue.push(next)
    })
  }
  nodes.forEach(node => {
    if (!visited.has(node.id)) ordered.push(node)
  })
  return ordered.filter(Boolean)
})

const edgeByPair = computed(() => {
  const map = new Map()
  normalizedEdges.value.forEach(edge => {
    if (!edge.source || !edge.target) return
    const key = `${edge.source}->${edge.target}`
    if (!map.has(key)) map.set(key, edge)
  })
  return map
})

const connectorLabels = computed(() => {
  const nodes = orderedNodes.value
  const labels = []
  for (let index = 0; index < nodes.length - 1; index++) {
    const edge = edgeByPair.value.get(`${nodes[index].id}->${nodes[index + 1].id}`)
    labels.push(edge?.label || '')
  }
  return labels
})

const nodeNameById = computed(() => {
  const map = new Map()
  orderedNodes.value.forEach(node => map.set(node.id, node.name))
  return map
})

function branchChipsFor(nodeId = '') {
  const nodes = orderedNodes.value
  const nextBySource = new Map()
  for (let index = 0; index < nodes.length - 1; index++) {
    if (!nextBySource.has(nodes[index].id)) nextBySource.set(nodes[index].id, nodes[index + 1].id)
  }
  return normalizedEdges.value
    .filter(edge => edge.source === nodeId && nextBySource.get(nodeId) !== edge.target)
    .map(edge => {
      const targetName = nodeNameById.value.get(edge.target) || edge.target || t('未解析节点')
      const label = edge.label ? `：${edge.label}` : ''
      return `→ ${targetName}${label}`
    })
    .slice(0, 6)
}

const participants = computed(() => (
  (Array.isArray(props.participants) ? props.participants : [])
    .map(item => String(item || '').trim())
    .filter(Boolean)
))
</script>

<style scoped>
.knowledge-flow-diagram {
  display: grid;
  gap: 8px;
  margin-top: 10px;
}

.flow-diagram-canvas {
  min-width: 0;
  display: flex;
  flex-direction: column;
  padding: 14px 12px;
  border: 1px solid #e2e8f0;
  border-radius: 10px;
  background:
    radial-gradient(circle, rgba(148, 163, 184, .14) 1px, transparent 1.2px) 0 0 / 14px 14px,
    #f8fafc;
}

.flow-diagram-node {
  min-width: 0;
  display: grid;
  gap: 4px;
  padding: 9px 11px 10px;
  border: 1px solid #e2e8f0;
  border-radius: 10px;
  background: #fff;
  box-shadow: 0 1px 2px rgba(15, 23, 42, .05);
}

.flow-diagram-node--activity {
  border-color: #c7d2fe;
  background: #f7f8ff;
}

.flow-diagram-node--state {
  border-color: #fde68a;
  background: #fffbeb;
}

.flow-diagram-node--event {
  border-color: #a5f3fc;
  background: #f0fdff;
}

.flow-diagram-node--participant {
  border-color: #bbf7d0;
  background: #f2fdf6;
}

.flow-diagram-node--gateway {
  border-color: #e9d5ff;
  background: #faf7ff;
}

.flow-diagram-node-head {
  min-width: 0;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.flow-diagram-kind {
  flex: none;
  padding: 0 7px;
  border-radius: 999px;
  background: #f1f5f9;
  color: #475569;
  font-size: 10px;
  font-weight: 700;
  line-height: 17px;
}

.flow-diagram-node--activity .flow-diagram-kind {
  background: #eef2ff;
  color: #4f46e5;
}

.flow-diagram-node--state .flow-diagram-kind {
  background: #fef3c7;
  color: #92400e;
}

.flow-diagram-node--event .flow-diagram-kind {
  background: #ecfeff;
  color: #0e7490;
}

.flow-diagram-node--participant .flow-diagram-kind {
  background: #dcfce7;
  color: #047857;
}

.flow-diagram-node--gateway .flow-diagram-kind {
  background: #f3e8ff;
  color: #7e22ce;
}

.flow-diagram-node-head em {
  min-width: 0;
  color: #64748b;
  font-size: 11px;
  font-style: normal;
  font-weight: 600;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.flow-diagram-name {
  min-width: 0;
  color: #0f172a;
  font-size: 13px;
  font-weight: 800;
  line-height: 18px;
  overflow-wrap: anywhere;
}

.flow-diagram-desc {
  min-width: 0;
  margin: 0;
  color: #64748b;
  font-size: 11px;
  line-height: 16px;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}

.flow-diagram-branches {
  display: flex;
  flex-wrap: wrap;
  gap: 5px;
  min-width: 0;
}

.flow-diagram-branches span {
  max-width: 100%;
  min-width: 0;
  padding: 0 7px;
  border-radius: 999px;
  background: #f1f5f9;
  color: #475569;
  font-size: 10px;
  font-weight: 700;
  line-height: 17px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.flow-diagram-connector {
  align-self: center;
  display: grid;
  justify-items: center;
  gap: 2px;
  padding: 3px 0;
}

.flow-diagram-edge-label {
  max-width: 260px;
  padding: 1px 9px;
  border-radius: 999px;
  background: #eef2ff;
  color: #4f46e5;
  font-size: 11px;
  font-weight: 800;
  line-height: 18px;
  text-align: center;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.flow-diagram-connector svg {
  width: 12px;
  height: 22px;
  display: block;
}

.flow-diagram-connector line {
  stroke: #94a3b8;
  stroke-width: 1.6;
  vector-effect: non-scaling-stroke;
}

.flow-diagram-connector polygon {
  fill: #94a3b8;
}

.flow-diagram-participants {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
  min-width: 0;
}

.flow-diagram-participants-title {
  flex: none;
  color: #64748b;
  font-size: 11px;
  font-weight: 700;
  line-height: 18px;
}

.flow-diagram-participant {
  max-width: 100%;
  min-width: 0;
  padding: 0 8px;
  border-radius: 999px;
  background: #f1f5f9;
  color: #475569;
  font-size: 11px;
  font-weight: 600;
  line-height: 18px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.inspector-note {
  margin: 0;
  color: #64748b;
  font-size: 12px;
  line-height: 20px;
}
</style>
