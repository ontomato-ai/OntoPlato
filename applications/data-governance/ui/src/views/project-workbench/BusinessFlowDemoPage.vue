<template>
  <main class="flow-page">
    <header class="page-heading">
      <div>
        <h1>本体关系流</h1>
        <p>按业务域分行，从左到右阅读。箭头表示本体关系方向。</p>
      </div>
      <a-tag>静态演示</a-tag>
    </header>

    <section class="flow-surface" aria-label="本体关系画布">
      <div class="toolbar">
        <div class="counts" aria-live="polite">
          <strong>业务域泳道</strong>
          <span>{{ demoObjects.length }} 个对象 · {{ demoRelationships.length }} 条关系</span>
        </div>
        <div class="actions">
          <a-select
            :value="selectedId || undefined"
            :options="objectOptions"
            :filter-option="filterObject"
            placeholder="查找对象"
            aria-label="查找对象"
            show-search
            allow-clear
            @change="selectObject($event, true)"
          />
          <a-button :disabled="!selectedId" @click="selectObject('')">查看全图</a-button>
          <div class="zoom-controls" aria-label="画布缩放">
            <a-button aria-label="缩小" :disabled="zoom <= 0.55" @click="changeZoom(-0.1)">−</a-button>
            <a-button @click="fitWidth">适应宽度 · {{ Math.round(zoom * 100) }}%</a-button>
            <a-button aria-label="放大" :disabled="zoom >= 1.5" @click="changeZoom(0.1)">+</a-button>
          </div>
        </div>
      </div>

      <div class="canvas-body">
        <div ref="viewport" class="viewport" aria-label="可滚动画布">
          <div class="board" :style="{ width: `${boardWidth}px`, height: `${boardHeight}px`, zoom }" @click.self="selectObject('')">
            <section
              v-for="(domain, index) in demoDomains"
              :key="domain.id"
              class="lane"
              :style="{ top: `${laneTop(index)}px`, '--tone': domain.color, '--tint': domain.tint }"
            >
              <div class="lane-name"><i></i>{{ domain.label }}</div>
            </section>
            <svg class="connections" :width="boardWidth" :height="boardHeight" aria-hidden="true">
              <defs>
                <marker v-for="[key, color] in arrowColors" :id="`flow-arrow-${key}`" :key="key" viewBox="0 0 8 8" refX="7" refY="4" markerWidth="7" markerHeight="7" orient="auto" markerUnits="userSpaceOnUse">
                  <path d="M 0 0 L 8 4 L 0 8 z" :fill="color" />
                </marker>
              </defs>
              <path
                v-for="edge in drawnEdges"
                :key="edge.id"
                :d="edge.path"
                :class="['relation-line', edge.tone]"
                :marker-end="`url(#flow-arrow-${edge.tone})`"
              ><title>{{ edge.description }}</title></path>
            </svg>
            <button
              v-for="edge in drawnEdges.filter(item => item.showLabel)"
              :key="`${edge.id}-label`"
              type="button"
              class="predicate"
              :class="edge.tone"
              :style="{ left: `${edge.labelX}px`, top: `${edge.labelY}px` }"
              :title="edge.description"
              @click="selectObject(edge.from)"
            >{{ edge.label }}</button>
            <button
              v-for="item in positionedObjects"
              :key="item.id"
              type="button"
              class="object-card"
              :class="{ selected: item.id === selectedId, dim: selectedId && !relatedIds.has(item.id) }"
              :style="{ left: `${item.x}px`, top: `${item.y}px`, '--tone': item.theme.color, '--tint': item.theme.tint }"
              :aria-pressed="item.id === selectedId"
              @click="selectObject(item.id === selectedId ? '' : item.id)"
            >
              <ApartmentOutlined class="object-icon" />
              <span>{{ item.label }}</span>
            </button>
          </div>
        </div>

        <aside v-if="selectedObject" class="detail" aria-label="对象直接关系">
          <header class="detail-header">
            <div><small>{{ selectedObject.theme.label }}</small><h2>{{ selectedObject.label }}</h2></div>
            <a-button type="text" size="small" aria-label="关闭对象详情" @click="selectObject('')"><CloseOutlined /></a-button>
          </header>
          <section v-for="group in relationGroups" :key="group.title" class="relation-group">
            <h3><i :class="group.tone"></i>{{ group.title }} <span>{{ group.items.length }}</span></h3>
            <p v-if="!group.items.length" class="empty">暂无直接关系</p>
            <button v-for="relation in group.items" :key="relation.id" type="button" class="relation-item" @click="selectObject(relation.other.id, true)">
              <span><b>{{ relation.other.label }}</b><small>{{ relation.description }}</small></span>
              <RightOutlined />
            </button>
          </section>
        </aside>
      </div>

      <footer class="canvas-footer">
        <template v-if="selectedId"><span><i class="legend-in"></i> 指向当前对象</span><span><i class="legend-out"></i> 从当前对象出发</span><span>突出 {{ directRelations.length }} 条直接关系</span></template>
        <template v-else><span><i class="legend-local"></i> 域内关系</span><span><i class="legend-cross"></i> 跨域关系</span><span>点击对象查看上下游与关系名称</span></template>
      </footer>
    </section>
  </main>
</template>

<script setup>
import { computed, nextTick, onMounted, ref } from 'vue'
import { ApartmentOutlined, CloseOutlined, RightOutlined } from '@ant-design/icons-vue'
import { demoDomains, demoObjects, demoRelationships } from './businessFlowDemoData.js'

const cardWidth = 128
const cardHeight = 38
const columnStart = 122
const columnStep = 191
const laneStep = 82
const boardWidth = 1240
const boardHeight = demoDomains.length * laneStep + 16
const viewport = ref(null)
const selectedId = ref('')
const zoom = ref(1)
const arrowColors = [
  ['local', '#8a9bb3'], ['cross', '#aab8cb'], ['incoming', '#7951cf'], ['outgoing', '#4263dc'],
]

function laneTop(index) {
  return 12 + index * laneStep
}

const positionedObjects = demoDomains.flatMap((theme, lane) =>
  demoObjects.filter(item => item.domain === theme.id).map((item, column) => ({
    ...item, theme, lane, x: columnStart + column * columnStep, y: laneTop(lane) + 16,
  })),
)
const objectById = new Map(positionedObjects.map(item => [item.id, item]))
const objectOptions = positionedObjects.map(item => ({ value: item.id, label: `${item.label} · ${item.theme.label}` }))
const selectedObject = computed(() => objectById.get(selectedId.value))

const edges = demoRelationships.map((relation, index) => {
  const source = objectById.get(relation.from)
  const target = objectById.get(relation.to)
  const description = `${source.label} → ${relation.label} → ${target.label}`
  if (source.lane === target.lane) {
    const x = source.x + cardWidth
    const y = source.y + cardHeight / 2
    return {
      ...relation, description, tone: 'local', path: `M ${x} ${y} H ${target.x - 3}`,
      labelX: (x + target.x) / 2, labelY: y,
    }
  }

  // 跨域线沿泳道之间和对象列之间的空隙走线。
  const down = source.lane < target.lane
  const spread = (index % 5 - 2) * 4
  const startX = source.x + cardWidth / 2 + spread
  const endX = target.x + cardWidth / 2 + spread
  const startY = source.y + (down ? cardHeight : 0)
  const endY = target.y + (down ? -3 : cardHeight + 3)
  const sourceTrack = laneTop(source.lane) + (down ? 64 : -10) + spread / 2
  const targetTrack = laneTop(target.lane) + (down ? -10 : 64) + spread / 2
  const corridor = target.x - 15 - (index % 5) * 7
  return {
    ...relation, description, tone: 'cross',
    path: `M ${startX} ${startY} V ${sourceTrack} H ${corridor} V ${targetTrack} H ${endX} V ${endY}`,
    labelX: (corridor + endX) / 2, labelY: targetTrack,
  }
})

const directRelations = computed(() => edges.filter(edge => edge.from === selectedId.value || edge.to === selectedId.value))
const relatedIds = computed(() => new Set([selectedId.value, ...directRelations.value.flatMap(edge => [edge.from, edge.to])]))
const drawnEdges = computed(() => {
  if (!selectedId.value) return edges.map(edge => ({ ...edge, showLabel: edge.tone === 'local' && zoom.value >= 0.75 }))
  return directRelations.value.map(edge => ({
    ...edge, tone: edge.to === selectedId.value ? 'incoming' : 'outgoing', showLabel: zoom.value >= 0.75,
  }))
})
const relationGroups = computed(() => [
  { title: '指向当前对象', tone: 'legend-in', end: 'to', other: 'from' },
  { title: '从当前对象出发', tone: 'legend-out', end: 'from', other: 'to' },
].map(group => ({
  ...group,
  items: directRelations.value.filter(edge => edge[group.end] === selectedId.value)
    .map(edge => ({ ...edge, other: objectById.get(edge[group.other]) })),
})))

function filterObject(query, option) {
  return option.label.toLowerCase().includes(query.trim().toLowerCase())
}

function changeZoom(delta) {
  zoom.value = Math.round(Math.min(1.5, Math.max(0.55, zoom.value + delta)) * 100) / 100
}

function fitWidth() {
  if (!viewport.value) return
  zoom.value = Math.max(0.55, Math.min(1, Math.floor((viewport.value.clientWidth - 4) / boardWidth * 100) / 100))
}

async function selectObject(id, center = false) {
  selectedId.value = id || ''
  if (!center || !id) return
  await nextTick()
  const item = objectById.get(id)
  const element = viewport.value
  if (!item || !element) return
  element.scrollTo({
    left: (item.x + cardWidth / 2) * zoom.value - element.clientWidth / 2,
    top: (item.y + cardHeight / 2) * zoom.value - element.clientHeight / 2,
  })
}

onMounted(fitWidth)
</script>

<style scoped>
.flow-page { min-height: 100vh; padding: 14px 16px 12px; background: #f8fafc; color: #17243a; }
.page-heading { display: flex; align-items: center; justify-content: space-between; margin-bottom: 14px; }
.page-heading h1 { margin: 0 0 4px; font-size: 22px; font-weight: 650; }
.page-heading p { margin: 0; color: #52627a; font-size: 13px; }
.flow-surface { overflow: hidden; border: 1px solid #e0e7f0; border-radius: 10px; background: #fff; }
.toolbar, .canvas-footer { display: flex; align-items: center; gap: 14px; padding: 10px 14px; font-size: 12px; }
.toolbar { justify-content: space-between; border-bottom: 1px solid #e6ebf3; }
.counts, .actions, .zoom-controls { display: flex; align-items: center; gap: 8px; }
.counts { flex-wrap: wrap; }
.counts span, .canvas-footer { color: #52627a; }
.actions :deep(.ant-select) { width: 184px; }
.zoom-controls { gap: 4px; }
.canvas-body { display: flex; min-width: 0; }
.viewport { flex: 1; min-width: 0; height: clamp(390px, calc(100vh - 163px), 700px); overflow: auto; background: #f8fafd; }
.board { position: relative; isolation: isolate; }
.lane { position: absolute; left: 10px; right: 10px; height: 70px; border: 1px solid #e7edf5; border-radius: 8px; background: #fff; pointer-events: none; }
.lane-name { display: flex; align-items: center; gap: 7px; padding: 23px 10px; color: var(--tone); font-size: 13px; font-weight: 650; }
.lane-name i, .relation-group i { width: 7px; height: 7px; border-radius: 50%; background: var(--tone); }
.connections { position: absolute; inset: 0; pointer-events: none; }
.relation-line { fill: none; stroke-linecap: round; stroke-linejoin: round; }
.relation-line.local { stroke: #8a9bb3; stroke-width: 1.4; }
.relation-line.cross { stroke: #aab8cb; stroke-width: 1.1; stroke-dasharray: 4 4; opacity: .68; }
.relation-line.incoming { stroke: #7951cf; stroke-width: 2; }
.relation-line.outgoing { stroke: #4263dc; stroke-width: 2; }
.object-card { position: absolute; display: flex; align-items: center; gap: 7px; width: 128px; height: 38px; padding: 0 8px; text-align: left; background: #fff; color: #263551; border: 1px solid #d8e2ef; border-radius: 6px; cursor: pointer; font-size: 12px; white-space: nowrap; }
.object-card:hover, .object-card.selected { background: var(--tint); border-color: var(--tone); }
.object-card.dim { opacity: .46; }
.object-card.dim:hover, .object-card.dim:focus-visible { opacity: 1; }
.object-icon { display: grid; place-items: center; flex: none; width: 21px; height: 21px; border-radius: 5px; color: var(--tone); background: var(--tint); }
.predicate { position: absolute; transform: translate(-50%, -50%); z-index: 1; padding: 1px 4px; border: 1px solid #e6edf5; border-radius: 4px; background: #fff; color: #4f6078; font-size: 10px; white-space: nowrap; cursor: pointer; }
.predicate.incoming { color: #6541b6; }
.predicate.outgoing { color: #3152bc; }
.detail { flex: 0 0 246px; padding: 14px; background: #fff; box-shadow: -3px 0 12px #2231540d; overflow: auto; max-height: clamp(390px, calc(100vh - 163px), 700px); }
.detail-header { display: flex; justify-content: space-between; align-items: flex-start; }
.detail-header small { color: #52627a; font-size: 12px; }
.detail h2 { margin: 3px 0 12px; font-size: 17px; }
.relation-group h3 { display: flex; gap: 7px; align-items: center; margin: 10px 0 5px; font-size: 12px; }
.relation-group h3 span { color: #52627a; }
.relation-item { width: 100%; display: flex; justify-content: space-between; gap: 4px; align-items: center; margin-bottom: 5px; padding: 8px; background: #f8fafe; border: 1px solid #e8edf5; border-radius: 6px; text-align: left; cursor: pointer; color: #354866; }
.relation-item:hover { background: #eef2ff; }
.relation-item b, .relation-item small { display: block; }
.relation-item small { margin-top: 3px; color: #52627a; }
.empty { color: #52627a; font-size: 12px; }
.canvas-footer { flex-wrap: wrap; border-top: 1px solid #e6ebf3; }
.canvas-footer span { display: inline-flex; align-items: center; gap: 6px; }
.canvas-footer i { width: 20px; border-top: 2px solid var(--tone); }
.legend-local { --tone: #8a9bb3; }
.canvas-footer .legend-cross { --tone: #aab8cb; border-top-style: dashed; }
.legend-in { --tone: #7951cf; }
.legend-out { --tone: #4263dc; }
@media (max-width: 820px) {
  .toolbar, .actions { flex-wrap: wrap; }
  .canvas-body { flex-direction: column; }
  .detail { flex-basis: auto; max-height: 260px; box-shadow: 0 -3px 12px #2231540d; }
}
</style>
