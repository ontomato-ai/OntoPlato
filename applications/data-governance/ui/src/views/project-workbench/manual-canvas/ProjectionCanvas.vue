<template>
  <div
    ref="hostRef"
    class="mcv-proj"
  >
    <canvas
      ref="canvasRef"
      class="mcv-proj-cv"
      @mousedown="onDown"
      @dblclick="onDblClick"
      @contextmenu.prevent
      @wheel.prevent="onWheel"
      @mousemove="onMove"
      @mouseleave="onLeave"
    />

    <!-- 顶部：这张图能一眼看出的建模构成 -->
    <div
      v-if="summary"
      class="mcv-proj-stats"
    >
      <span class="item"><i class="dot is-merge" />合并 <b>{{ summary.merge }}</b></span>
      <span class="item"><i class="dot is-split" />拆分 <b>{{ summary.split }}</b></span>
      <span class="item"><i class="dot is-new" />新建 <b>{{ summary.create }}</b></span>
      <span class="item"><i class="dot is-derive" />派生 <b>{{ summary.derive }}</b></span>
      <span class="item is-warn"><i class="dot is-out" />不参与 <b>{{ summary.excluded }}</b></span>
      <span class="item"><i class="dot is-idle" />未开始 <b>{{ summary.unbuilt }}</b></span>
    </div>

    <!-- 表展开卡：点一张表 → 这一页放大、字段全部铺开，字段可直接拖到右侧对象上 -->
    <div
      v-if="expandedKey"
      class="mcv-fcard"
      :style="cardStyle"
    >
      <div class="mcv-fcard-head">
        <span class="mcv-fcard-title">{{ expandedTitle }}</span>
        <span class="mcv-fcard-meta">{{ fields.length }} 字段 · 已映射 {{ mappedCount }}</span>
        <a-tooltip title="收起字段（Esc）" :trigger="['hover', 'focus']">
          <button
            type="button"
            class="mcv-fcard-close"
            @click="collapseCard"
          >
            ×
          </button>
        </a-tooltip>
      </div>
      <div class="mcv-fcard-list">
        <a-tooltip v-for="item in fields" :key="item.key" :title="`${item.name}${item.target ? ` → ${item.target}` : '（未映射）'}`" :trigger="['hover', 'focus']">
          <div
            class="mcv-frow"
            :class="[`is-${item.status}`, { 'is-dragging': dragFieldKey === item.key }]"
            @pointerdown="startFieldDrag($event, item)"
          >
            <i class="mcv-frow-dot" />
            <span class="mcv-frow-name">{{ item.alias || item.name }}</span>
            <span class="mcv-frow-type">{{ item.type }}</span>
            <span
              v-if="item.target"
              class="mcv-frow-target"
            >{{ item.target }}</span>
            <span
              v-else-if="item.status === 'ig'"
              class="mcv-frow-target is-ig"
            >已忽略</span>
            <span
              v-else
              class="mcv-frow-target is-un"
            >未映射</span>
          </div>
        </a-tooltip>
        <div
          v-if="!fields.length"
          class="mcv-frow is-empty"
        >
          正在读取字段…
        </div>
      </div>
      <div class="mcv-fcard-foot">
        <span>按住字段拖到右侧对象上：同名属性直接对上，没有就新建</span>
      </div>
    </div>

    <div
      v-if="fieldHint"
      class="mcv-proj-toast"
    >
      {{ fieldHint }}
    </div>

    <section v-if="selectedJunction" class="mcv-proj-junction" :aria-label="$t('关联表连接路径')">
      <div>{{ selectedJunction.source }} → <strong>{{ $t('关联表') }}：{{ selectedJunction.table }}</strong> → {{ selectedJunction.target }}</div>
      <div v-for="side in selectedJunction.sides" :key="side.key">
        <strong>{{ side.label }}</strong>
        <span v-for="(condition, index) in side.conditions" :key="index">{{ condition.relationship_field }} = {{ condition.object_attribute }}</span>
      </div>
    </section>

    <a-tooltip v-if="hover" :open="true" placement="bottomRight" overlay-class-name="mcv-proj-hover-tooltip">
      <template #title>
        <div class="mcv-proj-tip-content">
          <strong>{{ hover.alias }}</strong>
          <span v-if="hover.kind === 'table'">{{ hover.fields }} 字段 · 已映射 {{ hover.ok }} · 未映射 {{ hover.un }}<template v-if="hover.cf"> · 冲突 {{ hover.cf }}</template></span>
          <template v-else-if="hover.kind === 'relation'">
            <span>关系<template v-if="hover.cardinalityLabel"> · {{ hover.cardinalityLabel }}</template></span>
            <span v-if="hover.boundTable">已绑定中间关联表：{{ hover.boundTable }}</span>
          </template>
          <span v-else>{{ hover.attrs }} 属性 · 有来源 {{ hover.ok }} · 无来源 {{ hover.un }}<template v-if="hover.cf"> · 冲突 {{ hover.cf }}</template></span>
          <span v-if="hover.kind === 'relation'">右键编辑关系</span>
          <span v-else>双击进入血缘 · 右键更多</span>
        </div>
      </template>
      <span class="mcv-proj-tip-anchor" :style="{ left: `${hover.x}px`, top: `${hover.y}px` }" aria-hidden="true"></span>
    </a-tooltip>

    <div
      v-if="menu.open"
      class="mcv-proj-menu"
      :style="{ left: `${menu.x}px`, top: `${menu.y}px` }"
      @mouseleave="menu.open = false"
    >
      <div class="mcv-proj-menu-head">
        {{ menu.label || '空白处' }}
      </div>
      <template
        v-for="item in menu.items"
        :key="item.id"
      >
        <div
          v-if="item.divider"
          class="mcv-proj-menu-sep"
        />
        <button
          v-else
          type="button"
          :class="{ 'is-danger': item.danger }"
          @click="runMenuItem(item)"
        >
          {{ item.label }}
        </button>
      </template>
    </div>

    <div class="mcv-proj-legend">
      <span class="mcv-proj-legend-row"><i class="is-tab" />数据来源表<i class="is-obj" />本体对象<i class="is-association" />关联实体</span>
      <span class="mcv-proj-legend-row"><i class="is-ok" />已映射<i class="is-un" />未映射<i class="is-cf" />冲突</span>
      <span class="mcv-proj-legend-row"><i class="is-merge" />多表合并<i class="is-split" />一表拆分<i class="is-derive" />派生</span>
    </div>
    <div v-if="!selectedJunction" class="mcv-proj-hint">
      <span>{{ flattened ? '左键拖空白平移 · 滚轮缩放 · 用「页角度」调倾斜' : '左键拖空白平移 · 按住右键拖动旋转 · 滚轮缩放' }}</span>
      <span class="mcv-proj-hint-strong">拖节点到对面＝整表映射 · 点表＝展开字段，再拖单个字段到对象 · 双击＝进血缘</span>
    </div>
  </div>
</template>

<script setup>
/**
 * 投影视图：**默认是双层 2.5D**——数据来源层在上、本体层在下（本体是数据来源在业务世界的投影），
 * 层间连线自上而下，带流动光点，像全息投影。
 *
 * 「展平」布局能力仍保留在画布内部，但不再暴露手动调节入口；默认按容器尺寸自动取景。
 *
 * 选择：层 / 业务域 / 数据来源 / 单个节点都能在画布上直接选，选中即聚焦。
 * 对象层平面位置来自关系图谱画布同一套语义布局（relationLayoutMode="semantic"）。
 */
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { buildSemanticInitialPositions } from '@/utils/semanticRelationGraphLayout'
import { explicitJunctionBinding, isAssociationRecord, relationshipCardinalityBadge } from '@/views/ontology-modeling/relationshipGraphPresentation.js'
import { buildProjectionRelationLanes, normalizeProjectionCardinality, projectionRelationPath, relationPathDistanceSquared } from './projectionRelations.js'

const props = defineProps({
  model: { type: Object, default: null },
  activeTableKey: { type: String, default: '' },
  activeClassName: { type: String, default: '' },
  /** 当前展开字段的那张表（父级持有，字段明细由父级算） */
  expandedKey: { type: String, default: '' },
  /** 展开表的字段明细：[{ key, name, alias, type, status, target }] */
  fields: { type: Array, default: () => [] },
  /**
   * 右键菜单里由宿主编排的命令（画布只负责"点到的是什么"，业务全在父级复用既有实现）。
   * 每项：`{ id, label, kinds: ['blank'|'table'|'object'|'domain'|'relation'|'source'], danger? }`
   */
  commands: { type: Array, default: () => [] },
})
const emit = defineEmits(['drill', 'map', 'map-new', 'expand', 'map-field', 'command', 'move-domain', 'map-new-in-domain', 'domain-new-with-object'])

const hostRef = ref(null)
const canvasRef = ref(null)
const hover = ref(null)
const menu = reactive({ open: false, x: 0, y: 0, kind: '', key: '', label: '', items: [] })
/** '' 双层 2.5D ｜ 'tab' 数据来源展平 ｜ 'obj' 本体展平 */
const flattened = ref('')
/** 展平页固定使用最易读的浅角透视；布局与尺寸由画布容器自动取景。 */
const pageView = { tilt: 0.68, dir: 'out' }

const sel = ref(null)
const selectedJunction = computed(() => {
  if (sel.value?.scope !== 'relation') return null
  const relation = props.model?.relations?.find(item => item.key === sel.value.key)
  const binding = explicitJunctionBinding(relation)
  if (!binding) return null
  const labelOf = id => {
    const key = String(id || '').replace(/^o:/, '')
    return props.model?.objects?.find(item => item.className === key)?.alias || key
  }
  const source = labelOf(relation.from), target = labelOf(relation.to)
  return {
    source, target,
    table: [binding.schema_name, binding.table_name].filter(Boolean).join('.'),
    sides: [
      { key: 'source', label: source, conditions: binding.source_conditions || [] },
      { key: 'target', label: target, conditions: binding.target_conditions || [] },
    ],
  }
})
/** 投影层使用固定的视觉层级；不再暴露手动透明度调节。 */
const LAYER_ALPHA = { tab: 0.72, obj: 0.66 }
const DIM_ALPHA = 0.3
/** 数据来源仍用于右键菜单与画布命中信息。 */
const sources = ref([])
const summary = computed(() => props.model?.summary || null)

/* ---------------- 表展开卡（字段拖拽的起点） ---------------- */
const cardBox = ref({ left: 14, top: 50, width: 300, maxHeight: 460 })
const cardStyle = computed(() => ({
  left: `${cardBox.value.left}px`,
  top: `${cardBox.value.top}px`,
  width: `${cardBox.value.width}px`,
  maxHeight: `${cardBox.value.maxHeight}px`,
}))
const dragFieldKey = ref('')
const fieldHint = ref('')
let hintTimer = 0
const expandedTitle = computed(() => {
  const table = (props.model?.tables || []).find(item => item.key === props.expandedKey)
  return table?.alias || table?.name || '字段'
})
const mappedCount = computed(() => (props.fields || []).filter(item => item.target).length)

function updateCardBox() {
  // 字段卡随画布尺寸自适应：小窗口收窄、宽窗口放宽，并只避开页面标题。
  if (flattened.value) {
    const box = panes.left
    const width = Math.max(210, Math.min(340, box.w * 0.44))
    const top = box.y + 42
    cardBox.value = {
      left: box.x + 10,
      top,
      width,
      maxHeight: Math.max(150, box.h - 52),
    }
    return
  }
  const width = Math.max(240, Math.min(320, W * 0.34))
  const top = W < 460 ? 78 : 52
  cardBox.value = {
    left: 14,
    top,
    width,
    maxHeight: Math.max(200, H - top - 24),
  }
}

function showHint(text) {
  fieldHint.value = text
  window.clearTimeout(hintTimer)
  hintTimer = window.setTimeout(() => { fieldHint.value = '' }, 2600)
}

let ctx = null
let raf = 0
let dirty = true
let W = 0
let H = 0
let DPR = 1
let flow = 0

const DEG = Math.PI / 180
const GUTTER = 16
// 两层之间的垂直距离。表层现在按网格铺开（不是原来的长条），板子和本体层差不多大，
// 两层之间的垂直距离：**跟板子大小走**（`updateLayerGap`，`buildPlates` 末尾调用）。
// 6 张表的小项目板子才 ~460 深，固定 350 会让两层离得比板子还远、中间空一大片；
// 100 张表的大项目又需要更大的间隙才不叠。钳在 170–350，上限就是原来验证过的那个值。
let layerGap = 300
const NEAR = 220

/** 双层模式相机（可旋转） */
const cam = { yaw: -0.32, pitch: 32 * DEG, D: 2400, k: 1, px: 0, py: 0 }
/** 展平模式两侧各自的正交/透视相机 */
const flatCam = { k: 1, x: 0, y: 0 }
const isoCam = { k: 1, x: 0, y: 0 }
const drag = { button: -1, mode: '', sx: 0, sy: 0, ox: 0, oy: 0, yaw: 0, pitch: 0, moved: false, point: null, nodeId: '', pane: '' }
/** 跨层拖拽：把一个节点拖到对面层的节点上＝建立映射 */
const link = reactive({ active: false, fromId: '', fromField: false, fromX: 0, fromY: 0, x: 0, y: 0, targetId: '', domainKey: '' })

let panes = { left: { x: 0, y: 0, w: 0, h: 0 }, right: { x: 0, y: 0, w: 0, h: 0 } }
let world = new Map()
let lookup = new Map()
let membership = new Map()
let domainFrames = []
/** 数据来源内部的「域簇」框（淡虚线，只做视觉分区，不参与命中） */
let clusterFrames = []
let platePolys = []
let layerChips = []
let blocks = []
const plates = { tab: null, obj: null }

function buildPlates() {
  const bounds = { tab: null, obj: null }
  world.forEach((p, id) => {
    const layer = layerOf(id)
    const box = bounds[layer] || { x0: Infinity, x1: -Infinity, z0: Infinity, z1: -Infinity }
    box.x0 = Math.min(box.x0, p.x)
    box.x1 = Math.max(box.x1, p.x)
    box.z0 = Math.min(box.z0, p.y)
    box.z1 = Math.max(box.z1, p.y)
    bounds[layer] = box
  })
  ;['tab', 'obj'].forEach(layer => {
    const box = bounds[layer]
    if (!box) {
      plates[layer] = null
      return
    }
    // padding 跟内容走：小项目固定 150/130，板子比内容大一大圈，看着就是个空盘子。
    // 下限压在域框 padding（96/78）之上，不然域框会顶出底板。
    const spanX = box.x1 - box.x0
    const spanZ = box.z1 - box.z0
    const padX = Math.max(112, Math.min(150, spanX * 0.34))
    const padZ = Math.max(92, Math.min(130, spanZ * 0.34))
    plates[layer] = { x0: box.x0 - padX, x1: box.x1 + padX, z0: box.z0 - padZ, z1: box.z1 + padZ }
  })
  updateLayerGap()
}

/** 层间距 = 两层板子深度的较大者的一半（钳在 170–350）：小项目收紧，大项目维持原值 */
function updateLayerGap() {
  const depth = Math.max(
    plates.tab ? plates.tab.z1 - plates.tab.z0 : 0,
    plates.obj ? plates.obj.z1 - plates.obj.z0 : 0,
  ) || 400
  layerGap = Math.min(350, Math.max(170, depth * 0.5))
}

const domainOf = key => (props.model?.domains || []).find(item => item.key === key) || null
const statusColor = item => (item.cf > 0 ? '#e11d48' : item.un > 0 ? '#b45309' : !item.ok ? '#cbd5e1' : '#10b981')
const layerOf = id => (String(id).startsWith('o:') ? 'obj' : 'tab')

function hexA(hex, alpha) {
  const value = String(hex || '#94a3b8').replace('#', '')
  const full = value.length === 3 ? value.split('').map(c => c + c).join('') : value
  const n = parseInt(full, 16)
  return `rgba(${(n >> 16) & 255},${(n >> 8) & 255},${n & 255},${alpha})`
}

/* ---------------- 布局：两层各一套 2D 坐标（世界平面 x / z） ---------------- */
const STEP = 112
const BLOCK_GAP = 150

function layoutObjects(model) {
  const objects = model?.objects || []
  const positions = new Map()
  if (!objects.length) return positions
  const relations = (model.relations || []).filter(rel => rel.from.startsWith('o:') && rel.to.startsWith('o:'))
  const classes = objects.map(item => ({ class_name: item.className, domain: item.domainKey }))
  const edges = relations.map(rel => ({ from_class: rel.from.slice(2), to_class: rel.to.slice(2) }))
  let result = {}
  try {
    result = buildSemanticInitialPositions(classes, edges, { scale: 1 }) || {}
  } catch (error) {
    result = {}
  }
  objects.forEach((item, index) => {
    const pos = result[item.className]
    positions.set(item.id, pos ? { x: pos.x, y: pos.y } : { x: Math.cos(index) * 160, y: Math.sin(index) * 160 })
  })
  // 语义布局把握手不足的对象放在同一环位 → 补一遍最小间距分离
  const entries = [...positions.entries()]
  const MIN = 138
  for (let round = 0; round < 16; round += 1) {
    let moved = false
    for (let i = 0; i < entries.length; i += 1) {
      for (let j = i + 1; j < entries.length; j += 1) {
        const a = entries[i][1]
        const b = entries[j][1]
        const dx = b.x - a.x
        const dy = b.y - a.y
        const dist = Math.hypot(dx, dy) || 0.001
        if (dist >= MIN) continue
        const push = (MIN - dist) / 2
        const ux = dist < 1 ? (i % 2 ? 1 : -1) : dx / dist
        const uy = dist < 1 ? 0 : dy / dist
        a.x -= ux * push
        a.y -= uy * push
        b.x += ux * push
        b.y += uy * push
        moved = true
      }
    }
    if (!moved) break
  }
  return positions
}

function layoutTables(model) {
  const positions = new Map()
  blocks = []
  const tables = model?.tables || []
  if (!tables.length) return positions
  /**
   * 表层现在按**数据来源**分组（框），但排布仍按「数据来源 × 业务域」成簇：
   * 一个数据来源里几十张表如果摊成一个大网格，除了"都来自这个库"读不出别的；
   * 按域聚拢之后，一簇＝"这批表是给这个域供数的"，框内也有结构。
   */
  const clusters = new Map()
  tables.forEach(item => {
    const key = `${item.domainKey}|${item.clusterKey || ''}`
    const list = clusters.get(key) || []
    list.push(item)
    clusters.set(key, list)
  })
  clusters.forEach((list, key) => {
    const [dsKey, clusterKey] = key.split('|')
    const cols = Math.max(2, Math.ceil(Math.sqrt(list.length)))
    const rows = Math.ceil(list.length / cols)
    blocks.push({
      key,
      dsKey,
      clusterKey,
      label: list[0]?.clusterLabel || '',
      tables: list,
      cols,
      rows,
      w: cols * STEP + 60,
      h: rows * STEP + 70,
    })
  })
  // 同一数据来源的簇排在一起（先按数据来源、再按域名），否则网格换行会把同源的表打散
  blocks.sort((a, b) => (
    a.dsKey === b.dsKey
      ? String(a.label).localeCompare(String(b.label), 'zh-Hans-CN')
      : String(a.dsKey).localeCompare(String(b.dsKey))
  ))
  // 簇排布：按目标长宽比试每种列数，取最接近的。
  // 以前是一字排开——22 张表拉成一条长带，展平到竖着的页面上会被竖向拉伸得没法看。
  const TARGET = 1.1
  let best = null
  for (let cols = 1; cols <= blocks.length; cols += 1) {
    const rows = []
    for (let i = 0; i < blocks.length; i += cols) rows.push(blocks.slice(i, i + cols))
    const width = Math.max(...rows.map(row => row.reduce((sum, b) => sum + b.w, 0) + BLOCK_GAP * (row.length - 1)))
    const height = rows.reduce((sum, row) => sum + row.reduce((max, b) => Math.max(max, b.h), 0), 0) + BLOCK_GAP * (rows.length - 1)
    const score = Math.abs(Math.log((width / Math.max(1, height)) / TARGET))
    if (!best || score < best.score) best = { score, rows, width, height }
  }
  let cursorY = -best.height / 2
  best.rows.forEach(row => {
    const rowH = row.reduce((max, b) => Math.max(max, b.h), 0)
    const rowW = row.reduce((sum, b) => sum + b.w, 0) + BLOCK_GAP * (row.length - 1)
    let cursorX = -rowW / 2
    row.forEach(block => {
      block.cx = cursorX + block.w / 2
      block.cy = cursorY + rowH / 2
      cursorX += block.w + BLOCK_GAP
    })
    cursorY += rowH + BLOCK_GAP
  })
  blocks.forEach(block => {
    block.tables.forEach((item, index) => {
      const col = index % block.cols
      const row = Math.floor(index / block.cols)
      const count = Math.min(block.cols, block.tables.length - row * block.cols)
      positions.set(item.id, {
        x: block.cx + (col - (count - 1) / 2) * STEP,
        y: block.cy + (row - (block.rows - 1) / 2) * STEP,
      })
    })
  })
  return positions
}

function rebuild() {
  const model = props.model
  world = new Map()
  if (model) {
    layoutTables(model).forEach((value, key) => world.set(key, value))
    layoutObjects(model).forEach((value, key) => world.set(key, value))
    membership = new Map()
    ;(model.tables || []).forEach(item => membership.set(item.id, { layer: 'tab', domainKey: item.domainKey, datasourceId: item.datasourceId }))
    ;(model.objects || []).forEach(item => membership.set(item.id, { layer: 'obj', domainKey: item.domainKey, datasourceId: null }))
    const map = new Map()
    ;(model.tables || []).forEach(item => {
      const entry = map.get(item.datasourceId) || { id: item.datasourceId, name: item.datasourceName || `数据来源 ${item.datasourceId}`, count: 0, ok: 0, total: 0 }
      entry.count += 1
      entry.ok += item.ok || 0
      entry.total += item.fields || 0
      map.set(item.datasourceId, entry)
    })
    sources.value = [...map.values()]
  }
  buildPlates()
  computePageRanges()
  dirty = true
}

/* ---------------- 空间：双层透视 / 展平 + 梯形 ---------------- */
function rawIso(point) {
  const cy = Math.cos(cam.yaw)
  const sy = Math.sin(cam.yaw)
  const cp = Math.cos(cam.pitch)
  const sp = Math.sin(cam.pitch)
  const x1 = point[0] * cy + point[2] * sy
  const z1 = -point[0] * sy + point[2] * cy
  const y = z1 * sp - point[1] * cp
  const depth = -(point[1] * sp + z1 * cp)
  const f = Math.max(0.28, cam.D / Math.max(NEAR, cam.D + depth))
  return { x: x1 * f, y: y * f, f, d: depth }
}

function dualPoint(id) {
  const p = world.get(id)
  if (!p) return null
  const layer = layerOf(id)
  // 数据来源在上（+layerGap），本体在下（-layerGap）：本体是数据来源在业务世界的投影
  const y = layer === 'tab' ? layerGap : -layerGap
  const r = rawIso([p.x, y, p.y])
  return { x: W / 2 + cam.px + r.x * cam.k, y: H / 2 + cam.py + r.y * cam.k, f: r.f, d: r.d }
}

function paneOf(layer) {
  if (!flattened.value) return ''
  // 数据来源恒在左、本体恒在右
  return layer === 'tab' ? 'left' : 'right'
}

/**
 * 展平态：左右两页**镜像**的浅角 2.5D。
 * 每页绕竖轴朝观众转开一点（PAGE_TILT），外侧更远、内侧更近，两页像摊开的书；
 * 横向只压 cos(52°)≈0.62，比深梯形（0.3）好点选。
 */
const PAGE_INSET = 14
const PAGE_TOP = 40
const pageRanges = { tab: { min: -1, max: 1, zmin: -1, zmax: 1 }, obj: { min: -1, max: 1, zmin: -1, zmax: 1 } }

function computePageRanges() {
  const ranges = { tab: null, obj: null }
  world.forEach((point, id) => {
    const layer = layerOf(id)
    const r = ranges[layer] || { min: Infinity, max: -Infinity, zmin: Infinity, zmax: -Infinity }
    r.min = Math.min(r.min, point.x)
    r.max = Math.max(r.max, point.x)
    r.zmin = Math.min(r.zmin, point.y)
    r.zmax = Math.max(r.zmax, point.y)
    ranges[layer] = r
  })
  ;['tab', 'obj'].forEach(layer => {
    const r = ranges[layer]
    pageRanges[layer] = r && Number.isFinite(r.min) ? r : { min: -1, max: 1, zmin: -1, zmax: 1 }
  })
}

/**
 * 每页是一个**固定的梯形**（贴着接缝那侧高、外侧矮），内容按归一化坐标铺进去。
 * 这样两页永远不会互相压过去，中间天然留出一条操作通道。
 */
function paneQuad(pane) {
  const box = pane === 'left' ? panes.left : panes.right
  const top = box.y + PAGE_TOP
  const bottom = box.y + box.h - PAGE_INSET
  const cy = (top + bottom) / 2
  const span = bottom - top
  // 展平页的"角度"＝外侧边相对内侧边的高度比（默认 0.68，也就是现在这个样子）。
  // 做成一参数而不是自由拖拽：页内全是节点，拖页角会跟拖节点抢手势；而且两页是镜像的，
  // 自由旋转很容易转出可视区或者两页撞在一起。
  const ratio = Math.min(1, Math.max(0.2, pageView.tilt))
  const innerHalf = pageView.dir === 'in' ? (span * ratio) / 2 : span / 2
  const outerHalf = pageView.dir === 'in' ? span / 2 : (span * ratio) / 2
  const innerX = pane === 'left' ? box.x + box.w - PAGE_INSET : box.x + PAGE_INSET
  const outerX = pane === 'left' ? box.x + PAGE_INSET : box.x + box.w - PAGE_INSET
  return {
    innerTop: { x: innerX, y: cy - innerHalf },
    innerBottom: { x: innerX, y: cy + innerHalf },
    outerTop: { x: outerX, y: cy - outerHalf },
    outerBottom: { x: outerX, y: cy + outerHalf },
  }
}

/** 层内世界坐标 → 页内归一化（u：离接缝的距离 0→1；v：纵向 0→1） */
function pageUV(layer, x, z) {
  const range = pageRanges[layer]
  const spanX = Math.max(1, range.max - range.min)
  const spanZ = Math.max(1, range.zmax - range.zmin)
  const pane = paneOf(layer)
  const rawU = pane === 'left' ? (range.max - x) / spanX : (x - range.min) / spanX
  const rawV = (z - range.zmin) / spanZ
  return { u: 0.09 + 0.82 * Math.max(0, Math.min(1, rawU)), v: 0.08 + 0.84 * Math.max(0, Math.min(1, rawV)) }
}

/** 归一化坐标 → 屏幕（不含页内缩放/平移，用来反算"把这个点摆到那里"） */
function pageToScreenBase(layer, u, v) {
  const quad = paneQuad(paneOf(layer))
  const innerY = quad.innerTop.y + (quad.innerBottom.y - quad.innerTop.y) * v
  const outerY = quad.outerTop.y + (quad.outerBottom.y - quad.outerTop.y) * v
  const x = quad.innerTop.x + (quad.outerTop.x - quad.innerTop.x) * u
  const y = innerY + (outerY - innerY) * u
  return { x, y, f: 1 - 0.22 * u }
}

/** 归一化坐标 → 屏幕（梯形内双线性插值） */
function pageToScreen(layer, u, v) {
  const base = pageToScreenBase(layer, u, v)
  const quad = paneQuad(paneOf(layer))
  const view = paneOf(layer) === 'left' ? flatCam : isoCam
  const center = { x: quad.innerTop.x + (quad.outerTop.x - quad.innerTop.x) / 2, y: (quad.innerTop.y + quad.innerBottom.y) / 2 }
  return {
    x: center.x + (base.x - center.x) * view.k + view.x,
    y: center.y + (base.y - center.y) * view.k + view.y,
    f: base.f,
  }
}

/**
 * 层平面上的任意一点 → 屏幕。
 *
 * **两种模式两套坐标，不能混用**：
 * - 双层 2.5D：节点走 `dualPoint`（rawIso + cam 透视），层平面上的点必须走同一套，
 *   否则域框画在"展平页"的位置上，跟节点完全对不上（第八版引入展平页归一化时踩过）；
 * - 展平：节点走 `pagePoint`（页内归一化 + 梯形双线性），框也必须走 `pageUV / pageToScreen`。
 */
function projectOnPlane(layer, x, z) {
  if (flattened.value) {
    const { u, v } = pageUV(layer, x, z)
    return pageToScreen(layer, u, v)
  }
  const r = rawIso([x, layer === 'tab' ? layerGap : -layerGap, z])
  return { x: W / 2 + cam.px + r.x * cam.k, y: H / 2 + cam.py + r.y * cam.k, f: r.f }
}

function pagePoint(id) {
  const point = world.get(id)
  if (!point) return null
  const layer = layerOf(id)
  const { u, v } = pageUV(layer, point.x, point.y)
  return pageToScreen(layer, u, v)
}

function screenOf(id) {
  if (!flattened.value) return dualPoint(id)
  return pagePoint(id, paneOf(layerOf(id)))
}

/** 某一边的相机（展平态两页各一套，只用于缩放/取景） */
function camForPane(pane) {
  return pane === 'left' ? flatCam : isoCam
}

/* ---------------- 选择与透明度 ---------------- */
function member(id) {
  return membership.get(id) || { layer: layerOf(id), domainKey: '', datasourceId: null }
}

function inSelection(id) {
  if (!sel.value) return true
  const item = member(id)
  if (sel.value.scope === 'layer') return item.layer === sel.value.layer
  if (sel.value.scope === 'domain') return item.domainKey === sel.value.key
  if (sel.value.scope === 'source') return item.datasourceId === sel.value.key
  if (sel.value.scope === 'relation') {
    const relation = (props.model?.relations || []).find(rel => rel.key === sel.value.key)
    return relation?.from === id || relation?.to === id
  }
  if (sel.value.scope === 'node') return id === sel.value.key
  return true
}

function alphaOf(id) {
  // 层透明度只管"层这块底"，内容（节点/线）默认全亮；有选择时未选中的才降透明度
  const base = sel.value ? (inSelection(id) ? 1 : DIM_ALPHA) : 1
  // 展开某张表时，同一层里其它表退后：视线只在这一张表上（几何放大会把邻居推出页外，所以用压暗）
  if (props.expandedKey && layerOf(id) === 'tab' && id !== `t:${props.expandedKey}`) return base * 0.52
  return base
}

/** 层底的有效透明度：选中该层时提亮，有别的选择时压暗 */
function plateAlpha(layer) {
  const base = LAYER_ALPHA[layer] ?? 0.7
  if (!sel.value) return base
  if (sel.value.scope === 'layer' && sel.value.layer === layer) return Math.min(1, base + 0.28)
  return base * DIM_ALPHA
}

/* ---------------- 取景 ---------------- */
function computePanes() {
  const width = Math.max(200, W - GUTTER * 2)
  // 展平时两页**等宽**，中间留 72px 操作通道（放拖拽、放新建，不贴着）
  const gap = flattened.value ? 72 : GUTTER
  const paneW = Math.max(160, (width - (flattened.value ? gap - GUTTER : 0)) / 2)
  panes = {
    left: { x: GUTTER, y: 46, w: paneW, h: Math.max(120, H - 58) },
    right: { x: GUTTER + paneW + gap, y: 46, w: paneW, h: Math.max(120, H - 58) },
  }
  updateCardBox()
}

/** 把一个节点摆到屏幕上的指定位置（展开某张表时把它推到卡片右边，不被挡） */
function focusNodeAt(id, targetX, targetY, zoom) {
  const point = world.get(id)
  if (!point) return
  const layer = layerOf(id)
  if (flattened.value) {
    const pane = paneOf(layer)
    const { u, v } = pageUV(layer, point.x, point.y)
    const base = pageToScreenBase(layer, u, v)
    const quad = paneQuad(pane)
    const cx = quad.innerTop.x + (quad.outerTop.x - quad.innerTop.x) / 2
    const cy = (quad.innerTop.y + quad.innerBottom.y) / 2
    const view = camForPane(pane)
    view.k = zoom
    view.x = targetX - cx - (base.x - cx) * zoom
    view.y = targetY - cy - (base.y - cy) * zoom
    dirty = true
    return
  }
  const base = rawIso([point.x, layer === 'tab' ? layerGap : -layerGap, point.y])
  cam.k = zoom
  cam.px = targetX - W / 2 - base.x * zoom
  cam.py = targetY - H / 2 - base.y * zoom
  dirty = true
}

/**
 * 点开一张表时的取景：**顺势轻放大，少挪动**。
 * 以前是把这张表硬推到页面某个位置，表在页面左端时，其余表会被整片推出页外（整页看起来空了）。
 * 现在只保证两件事：① 它不被字段卡挡住；② 稍微放大一点点。
 */
function focusExpanded(tableKey) {
  const id = `t:${tableKey}`
  if (!world.has(id)) return
  const point = screenOf(id)
  if (!point) return
  if (!flattened.value) {
    // 双层模式的相机是 fitDual 定出来的（可能只有 0.5），这里只能按比例轻推，不能写死绝对值
    focusNodeAt(id, point.x, point.y, Math.min(1.4, cam.k * 1.18))
    return
  }
  const box = panes.left
  const cardRight = cardBox.value.left + cardBox.value.width
  const targetX = Math.min(box.x + box.w - 60, Math.max(cardRight + 36, point.x))
  const targetY = Math.min(box.y + box.h - 70, Math.max(box.y + 70, point.y))
  focusNodeAt(id, targetX, targetY, 1.15)
}

function fitDual() {
  const points = []
  ;[['tab', layerGap], ['obj', -layerGap]].forEach(([layer, y]) => {
    const plate = plates[layer]
    if (!plate) return
    points.push([plate.x0, y, plate.z0], [plate.x1, y, plate.z0], [plate.x1, y, plate.z1], [plate.x0, y, plate.z1])
  })
  if (!points.length) return
  let x0 = Infinity
  let x1 = -Infinity
  let y0 = Infinity
  let y1 = -Infinity
  points.forEach(p => {
    const r = rawIso(p)
    x0 = Math.min(x0, r.x)
    x1 = Math.max(x1, r.x)
    y0 = Math.min(y0, r.y)
    y1 = Math.max(y1, r.y)
  })
  const k = Math.max(0.2, Math.min(1.9, Math.min((W - 120) / Math.max(1, x1 - x0), (H - 140) / Math.max(1, y1 - y0))))
  cam.k = k
  cam.px = -((x0 + x1) / 2) * k
  cam.py = -((y0 + y1) / 2) * k
  dirty = true
}

function fitView() {
  if (!world.size) return
  if (!flattened.value) {
    fitDual()
    return
  }
  // 展平：两页内容按归一化坐标铺进各自的固定梯形，相机只负责缩放/平移
  flatCam.k = 1
  flatCam.x = 0
  flatCam.y = 0
  isoCam.k = 1
  isoCam.x = 0
  isoCam.y = 0
  dirty = true
}

/* ---------------- 绘制 ---------------- */
/** 射线法判断点是否在多边形内（域框、层底板、展平页都用它做命中） */
function pointInPoly(point, poly) {
  if (!poly || poly.length < 3) return false
  let inside = false
  for (let i = 0, j = poly.length - 1; i < poly.length; j = i, i += 1) {
    const xi = poly[i].x
    const yi = poly[i].y
    const xj = poly[j].x
    const yj = poly[j].y
    const crosses = (yi > point.y) !== (yj > point.y)
    if (crosses && point.x < ((xj - xi) * (point.y - yi)) / (yj - yi) + xi) inside = !inside
  }
  return inside
}

function quad(points, fill, stroke, width) {
  ctx.beginPath()
  points.forEach((p, i) => (i ? ctx.lineTo(p.x, p.y) : ctx.moveTo(p.x, p.y)))
  ctx.closePath()
  if (fill) {
    ctx.fillStyle = fill
    ctx.fill()
  }
  if (stroke) {
    ctx.strokeStyle = stroke
    ctx.lineWidth = width || 1
    ctx.stroke()
  }
}

function drawSplitPanes() {
  [['tab', '数据来源表 · 2.5D'], ['obj', '本体对象 · 2.5D']].forEach(([layer, label]) => {
    const pane = paneOf(layer)
    const box = pane === 'left' ? panes.left : panes.right
    const quad2 = paneQuad(pane)
    const corners = [quad2.innerTop, quad2.outerTop, quad2.outerBottom, quad2.innerBottom]
    const isSelLayer = sel.value && sel.value.scope === 'layer' && sel.value.layer === layer
    ctx.save()
    ctx.globalAlpha = Math.max(0.06, plateAlpha(layer))
    ctx.beginPath()
    corners.forEach((p, i) => (i ? ctx.lineTo(p.x, p.y) : ctx.moveTo(p.x, p.y)))
    ctx.closePath()
    // 大项目（节点多）只描边不填色：一整块底色会把节点淹掉，也让页面显得"板子比内容重"
    ctx.fillStyle = layerNodeCount(layer) > 60
      ? 'rgba(255,255,255,.55)'
      : (layer === 'obj' ? 'rgba(219,228,255,.95)' : 'rgba(241,245,250,.96)')
    ctx.fill()
    ctx.strokeStyle = isSelLayer ? 'rgba(99,102,241,.95)' : (layer === 'obj' ? 'rgba(165,180,252,.7)' : 'rgba(203,213,225,.85)')
    ctx.lineWidth = isSelLayer ? 2 : 1.2
    ctx.stroke()
    ctx.restore()
    // 标题贴在页面上沿
    ctx.save()
    ctx.fillStyle = isSelLayer ? '#4338ca' : '#64748b'
    ctx.font = '600 10.5px -apple-system,"PingFang SC",sans-serif'
    ctx.fillText(label, box.x + 16, box.y + 24)
    ctx.restore()
  })
}

function drawDualPlates() {
  platePolys = []
  layerChips = []
  ;[['tab', layerGap, '数据来源层 · 表'], ['obj', -layerGap, '本体层 · 对象（业务世界的投影）']].forEach(([layer, y, title]) => {
    const plate = plates[layer]
    if (!plate) return
    const corners = [[plate.x0, y, plate.z0], [plate.x1, y, plate.z0], [plate.x1, y, plate.z1], [plate.x0, y, plate.z1]].map(p => {
      const r = rawIso(p)
      return { x: W / 2 + cam.px + r.x * cam.k, y: H / 2 + cam.py + r.y * cam.k }
    })
    platePolys.push({ layer, poly: corners })
    const alpha = plateAlpha(layer)
    const isSelLayer = sel.value && sel.value.scope === 'layer' && sel.value.layer === layer
    // 节点很多的层（大项目）：底板只留轮廓不填色——一整块灰底会把节点压住，也显得"板子比内容重"
    const dense = layerNodeCount(layer) > 60
    ctx.save()
    ctx.globalAlpha = Math.max(0.05, alpha)
    quad(corners,
      dense ? '' : (layer === 'obj' ? 'rgba(219,228,255,.9)' : 'rgba(241,245,250,.92)'),
      isSelLayer ? 'rgba(99,102,241,.85)' : (layer === 'obj' ? 'rgba(165,180,252,.55)' : 'rgba(203,213,225,.7)'),
      isSelLayer ? 1.8 : 1)
    ctx.restore()
    // 层标题做成可点的 chip：层被业务域铺满时，点这里选层
    const anchor = corners[0]
    ctx.save()
    ctx.font = '600 10.5px -apple-system,"PingFang SC",sans-serif'
    const width = ctx.measureText(title).width + 18
    const chip = { x: anchor.x + 4, y: anchor.y - 26, w: width, h: 20 }
    ctx.globalAlpha = 1
    ctx.beginPath()
    ctx.roundRect(chip.x, chip.y, chip.w, chip.h, 6)
    ctx.fillStyle = isSelLayer ? 'rgba(79,70,229,.95)' : (layer === 'obj' ? 'rgba(238,242,255,.95)' : 'rgba(248,250,252,.95)')
    ctx.fill()
    ctx.strokeStyle = isSelLayer ? 'rgba(79,70,229,1)' : (layer === 'obj' ? 'rgba(165,180,252,.8)' : 'rgba(203,213,225,.95)')
    ctx.lineWidth = 1
    ctx.stroke()
    ctx.fillStyle = isSelLayer ? '#fff' : (layer === 'obj' ? 'rgba(55,48,163,.95)' : 'rgba(51,65,85,.95)')
    ctx.fillText(title, chip.x + 9, chip.y + 14)
    ctx.restore()
    layerChips.push({ layer, ...chip })
  })
}

/** 展平态：两页也是"层"，点页面空白也选中该层 */
function rememberSplitPlates() {
  platePolys = []
  ;['tab', 'obj'].forEach(layer => {
    const pane = paneOf(layer)
    const box = pane === 'left' ? panes.left : panes.right
    platePolys.push({ layer, poly: [
      { x: box.x, y: box.y }, { x: box.x + box.w, y: box.y },
      { x: box.x + box.w, y: box.y + box.h }, { x: box.x, y: box.y + box.h },
    ] })
  })
}

function hitLayerChip(point) {
  for (let i = layerChips.length - 1; i >= 0; i -= 1) {
    const chip = layerChips[i]
    if (point.x >= chip.x && point.x <= chip.x + chip.w && point.y >= chip.y && point.y <= chip.y + chip.h) return chip.layer
  }
  return ''
}

function hitPlate(point) {
  for (let i = platePolys.length - 1; i >= 0; i -= 1) {
    if (pointInPoly(point, platePolys[i].poly)) return platePolys[i].layer
  }
  return ''
}

/** 域框：按当前模式算包围盒（双层用四角投影，展平用页内归一化 + 像素 padding） */
/** 一组世界坐标 → 屏幕上贴着层的四边形框（展平走页内像素 padding，双层走世界 padding） */
function framePolyOf(layer, pts, pad) {
  if (flattened.value) {
    const box = paneOf(layer) === 'left' ? panes.left : panes.right
    const uvs = pts.map(p => pageUV(layer, p.x, p.y))
    const padU = (pad || 24) / Math.max(1, box.w)
    const padV = ((pad || 24) * 1.25) / Math.max(1, box.h)
    const u0 = Math.min(...uvs.map(p => p.u)) - padU
    const u1 = Math.max(...uvs.map(p => p.u)) + padU
    const v0 = Math.min(...uvs.map(p => p.v)) - padV
    const v1 = Math.max(...uvs.map(p => p.v)) + padV
    return [
      pageToScreen(layer, u0, v0),
      pageToScreen(layer, u1, v0),
      pageToScreen(layer, u1, v1),
      pageToScreen(layer, u0, v1),
    ]
  }
  const padX = pad ? pad * 4 : 96
  const padZ = pad ? pad * 3.2 : 78
  const x0 = Math.min(...pts.map(p => p.x)) - padX
  const x1 = Math.max(...pts.map(p => p.x)) + padX
  const z0 = Math.min(...pts.map(p => p.y)) - padZ
  const z1 = Math.max(...pts.map(p => p.y)) + padZ
  return [
    projectOnPlane(layer, x0, z0),
    projectOnPlane(layer, x1, z0),
    projectOnPlane(layer, x1, z1),
    projectOnPlane(layer, x0, z1),
  ]
}

function buildDomainFrames(onlyLayer = '') {
  if (!onlyLayer) domainFrames = []
  const groups = new Map()
  world.forEach((value, id) => {
    const item = member(id)
    if (!item.domainKey) return
    if (onlyLayer && item.layer !== onlyLayer) return
    const key = `${item.layer}|${item.domainKey}`
    const group = groups.get(key) || { layer: item.layer, domainKey: item.domainKey, ids: [] }
    group.ids.push(id)
    groups.set(key, group)
  })
  groups.forEach(group => {
    const pts = group.ids.map(id => world.get(id)).filter(Boolean)
    if (!pts.length) return
    const domain = domainOf(group.domainKey)
    const poly = framePolyOf(group.layer, pts)
    domainFrames.push({
      layer: group.layer,
      domainKey: group.domainKey,
      // 右键菜单要一个稳定键：同一业务域在两层各有一个框，用层+域拼
      frameKey: `${group.layer}|${group.domainKey}`,
      label: domain?.name || '未接入对象',
      color: domain?.color || '#94a3b8',
      poly,
      count: group.ids.length,
    })
  })
  // 数据来源内部的「域簇」：一个数据来源里几十张表摊成一个大网格，除了"同源"读不出别的；
  // 按"主要给哪个域供数"聚成几簇，框内才有结构。淡虚线、不参与命中。
  if (!onlyLayer || onlyLayer === 'tab') {
    clusterFrames = []
    const clusters = new Map()
    world.forEach((value, id) => {
      if (layerOf(id) !== 'tab') return
      const item = lookup.get(id)
      const key = item?.clusterKey || ''
      if (!key) return
      const group = clusters.get(key) || { label: item.clusterLabel || '', color: item.clusterColor, ids: [] }
      group.ids.push(id)
      clusters.set(key, group)
    })
    clusters.forEach((group, key) => {
      const pts = group.ids.map(id => world.get(id)).filter(Boolean)
      if (pts.length < 2) return
      clusterFrames.push({
        key,
        label: group.label,
        color: group.color || '#94a3b8',
        count: group.ids.length,
        poly: framePolyOf('tab', pts, 15),
      })
    })
  }

  // 空业务域：还没有对象挂进来，但它是真实存在的域——得能看见、能右键编辑/删除，
  // 否则「新建业务域」之后画布上什么都不出现，用户以为没建成
  if (!onlyLayer || onlyLayer === 'obj') {
    const used = new Set(domainFrames.filter(frame => frame.layer === 'obj').map(frame => frame.domainKey))
    const emptyDomains = (props.model?.domains || []).filter(item => (
      // `ds:` 是表层的数据来源分组，不是业务域；把它当空域会画出一个叫数据来源名字的"空域"框
      item?.key
      && !String(item.key).startsWith('ds:')
      && item.key !== '__unassigned__'
      && item.key !== '__ungrouped__'
      && !used.has(item.key)
    ))
    const plate = plates.obj
    emptyDomains.forEach((domain, index) => {
      const baseX = (plate ? plate.x0 + 170 : 0) + index * 240
      const baseZ = plate ? plate.z1 - 70 : index * 120
      domainFrames.push({
        layer: 'obj',
        domainKey: domain.key,
        frameKey: `obj|${domain.key}`,
        label: domain.name || domain.key,
        color: domain.color || '#94a3b8',
        poly: framePolyOf('obj', [{ x: baseX, y: baseZ }], flattened.value ? 34 : 26),
        count: 0,
        empty: true,
      })
    })
  }
}

function drawDomainFrames(onlyLayer = '') {
  domainFrames.forEach(frame => {
    if (onlyLayer && frame.layer !== onlyLayer) return
    const on = sel.value && sel.value.scope === 'domain' && sel.value.key === frame.domainKey
    // 展开了某张表 → 表层其它域框一起退后，别跟这张表抢
    const expandedDim = props.expandedKey && frame.layer === 'tab' ? 0.72 : 1
    const alpha = (sel.value && !on ? DIM_ALPHA : 1) * (on ? 1 : 0.92) * expandedDim
    ctx.save()
    ctx.globalAlpha = Math.max(0.06, alpha)
    ctx.beginPath()
    frame.poly.forEach((p, i) => (i ? ctx.lineTo(p.x, p.y) : ctx.moveTo(p.x, p.y)))
    ctx.closePath()
    ctx.fillStyle = hexA(frame.color, on ? 0.13 : 0.06)
    ctx.fill()
    ctx.strokeStyle = hexA(frame.color, on ? 0.9 : 0.42)
    ctx.lineWidth = on ? 1.6 : 1
    ctx.setLineDash(on ? [] : [4, 4])
    ctx.stroke()
    ctx.setLineDash([])
    // 标签贴顶边中点：斜面上的框，min-x 与 min-y 不是同一个角，取错了会标到框外
    // 只有一个数据来源时不写框名（页标题 + 左上 chip 已经说明了，长名字反而把框边挡花）
    const sourceGroupCount = (props.model?.domains || []).filter(item => String(item.key).startsWith('ds:')).length
    if (frame.layer === 'tab' && sourceGroupCount <= 1) {
      ctx.restore()
      return
    }
    const anchor = topEdgeAnchor(frame.poly)
    const label = String(frame.label || '')
    let text = `${label} · ${frame.empty ? '空域' : frame.count}`
    ctx.font = '600 10px -apple-system,"PingFang SC",sans-serif'
    // 数据来源名字可能很长：超过 180px 截断，不然会顶出框外被页裁剪
    if (ctx.measureText(text).width > 180) {
      let cut = label
      while (cut.length > 4 && ctx.measureText(`${cut}… · ${frame.count}`).width > 180) cut = cut.slice(0, -1)
      text = `${cut}… · ${frame.empty ? '空域' : frame.count}`
    }
    const textWidth = ctx.measureText(text).width
    // 展平时整页会被裁剪：标签往里夹，别让左半截落到页外
    const minX = Math.min(...frame.poly.map(p => p.x))
    const maxX = Math.max(...frame.poly.map(p => p.x))
    const labelX = Math.min(Math.max(anchor.x, minX + textWidth / 2 + 10), maxX - textWidth / 2 - 10)
    const labelTop = anchor.y + 3
    ctx.beginPath()
    ctx.roundRect(labelX - textWidth / 2 - 5, labelTop, textWidth + 10, 15, 4)
    ctx.fillStyle = 'rgba(255,255,255,.82)'
    ctx.fill()
    ctx.fillStyle = hexA(frame.color, 0.95)
    ctx.fillText(text, labelX - textWidth / 2, labelTop + 11)
    ctx.restore()
  })
}

/** 在某一层里找离指针最近的节点（字段拖拽只认本体层） */
function pickLayerNode(point, layer) {
  let best = ''
  let bestDist = 34 * 34
  world.forEach((value, id) => {
    if (layerOf(id) !== layer) return
    const p = screenOf(id)
    if (!p) return
    if (flattened.value && !pointInPoly(p, panePoly(layer))) return
    const dist = (p.x - point.x) ** 2 + (p.y - point.y) ** 2
    if (dist < bestDist) {
      bestDist = dist
      best = id
    }
  })
  return best
}

function pickOpposite(point, fromId) {
  const fromLayer = layerOf(fromId)
  return pickLayerNode(point, fromLayer === 'tab' ? 'obj' : 'tab')
}

function hitDomain(point) {
  for (let i = domainFrames.length - 1; i >= 0; i -= 1) {
    if (pointInPoly(point, domainFrames[i].poly)) return domainFrames[i]
  }
  return null
}

/** 只认本体层的真实业务域（拖拽落点用；合成域「未分域」不能当目标） */
function hitObjectDomain(point) {
  for (let i = domainFrames.length - 1; i >= 0; i -= 1) {
    const frame = domainFrames[i]
    if (frame.layer !== 'obj') continue
    if (!frame.domainKey || frame.domainKey.startsWith('__')) continue
    if (pointInPoly(point, frame.poly)) return frame
  }
  return null
}

const relationLanes = computed(() => buildProjectionRelationLanes(props.model?.relations || []))

function relationGeometry(rel) {
  return projectionRelationPath(screenOf(rel.from), screenOf(rel.to), rel, relationLanes.value.get(rel))
}

function relationAlpha(rel) {
  return Math.min(alphaOf(rel.from), alphaOf(rel.to))
}

function relationLabel(rel, showName) {
  const badge = relationshipCardinalityBadge(rel)
  return [showName ? String(rel.name || '').trim() : '', badge, explicitJunctionBinding(rel) ? '通过关联表' : ''].filter(Boolean).join(' · ')
}

function relationFocused(rel) {
  if (sel.value?.scope === 'relation') return sel.value.key === rel.key
  return Boolean(sel.value) && inSelection(rel.from) && inSelection(rel.to)
}

function drawRelations(onlyLayer = '') {
  const relations = props.model?.relations || []
  ctx.save()
  relations.forEach(rel => {
    if (onlyLayer && (layerOf(rel.from) !== onlyLayer || layerOf(rel.to) !== onlyLayer)) return
    const geometry = relationGeometry(rel)
    if (!geometry) return
    const { label, points } = geometry
    const on = hover.value?.key === rel.from || hover.value?.key === rel.to || hover.value?.relationKey === rel.key
    const focused = relationFocused(rel)
    const alpha = relationAlpha(rel) * (focused ? 1 : 0.9)
    if (alpha <= 0.04) return
    ctx.globalAlpha = alpha
    ctx.setLineDash(focused ? [4, 4] : [2, 6])
    ctx.beginPath()
    points.forEach((point, index) => index ? ctx.lineTo(point.x, point.y) : ctx.moveTo(point.x, point.y))
    // 聚焦时先铺一层柔光，再画实线：即使只剩一两条关系也能一眼看到
    if (focused) {
      ctx.setLineDash([])
      ctx.strokeStyle = 'rgba(129,140,248,.16)'
      ctx.lineWidth = 5
      ctx.stroke()
      ctx.setLineDash([4, 4])
    }
    ctx.strokeStyle = on
      ? 'rgba(51,65,85,.95)'
      : focused ? 'rgba(71,85,105,.9)' : 'rgba(148,163,184,.38)'
    ctx.lineWidth = on ? 1.8 : focused ? 1.5 : 1
    ctx.stroke()
    // 基数显示在原关系线上；聚焦时同时显示关系名。
    const text = relationLabel(rel, on || (focused && (cam.k > 0.45 || flattened.value)))
    if (text) {
      ctx.setLineDash([])
      ctx.font = '600 9px -apple-system,"PingFang SC",sans-serif'
      ctx.textAlign = 'center'
      const width = ctx.measureText(text).width
      ctx.fillStyle = 'rgba(255,255,255,.92)'
      ctx.fillRect(label.x - width / 2 - 4, label.y - 7, width + 8, 13)
      ctx.fillStyle = 'rgba(71,85,105,.95)'
      ctx.fillText(text, label.x, label.y + 3)
      ctx.textAlign = 'left'
    }
  })
  ctx.restore()
}

function drawProjections() {
  const edges = props.model?.edges || []
  ctx.save()
  edges.forEach((edge, index) => {
    const a = screenOf(edge.from)
    const b = screenOf(edge.to)
    if (!a || !b) return
    const on = hover.value?.key === edge.from || hover.value?.key === edge.to
    // 有选择时取两端的较大值：选中某层时，它的映射线不会因为对面被压暗而消失
    const alpha = sel.value
      ? Math.max(alphaOf(edge.from), alphaOf(edge.to)) * 0.9
      : Math.min(alphaOf(edge.from), alphaOf(edge.to))
    if (alpha <= 0.04) return
    const danger = edge.kind === 'cf'
    ctx.globalAlpha = alpha
    ctx.beginPath()
    ctx.moveTo(a.x, a.y)
    const midY = (a.y + b.y) / 2
    ctx.bezierCurveTo(a.x, midY, b.x, midY, b.x, b.y)
    // 颜色本身的不透明度要跟着选择走：只调 globalAlpha 时，线色 0.25 依然很淡
    const strong = Boolean(sel.value)
    // 合并＝多条线汇聚（紫），拆分＝一条表发多条（青），普通映射＝靛蓝
    const rgb = edge.semantic === 'merge' ? '139,92,246' : edge.semantic === 'split' ? '6,182,212' : '129,140,248'
    if (danger) {
      ctx.strokeStyle = `rgba(244,63,94,${on ? 0.9 : strong ? 0.66 : 0.28})`
    } else {
      ctx.strokeStyle = `rgba(${rgb},${on ? 0.92 : strong ? 0.72 : 0.26})`
    }
    ctx.lineWidth = on ? 1.4 : strong ? 1 : 0.7
    ctx.shadowColor = danger ? 'rgba(244,63,94,.45)' : 'rgba(99,102,241,.45)'
    ctx.shadowBlur = on ? 10 : 5
    if (edge.draft) ctx.setLineDash([5, 3])
    ctx.stroke()
    if (edge.draft) ctx.setLineDash([])
    ctx.shadowBlur = 0

    // 雨点：三个不同相位的光点自上而下流动
    const dots = on ? 4 : 2
    for (let i = 0; i < dots; i += 1) {
      const phase = ((flow * (danger ? 0.55 : 0.4) + i / dots + index * 0.07) % 1)
      const t = phase
      const mt = 1 - t
      // 与描边同一组控制点：P0=(a) P1=(a.x,midY) P2=(b.x,midY) P3=(b)，用三次贝塞尔求点
      const c1 = mt * mt * mt
      const c2 = 3 * mt * mt * t
      const c3 = 3 * mt * t * t
      const c4 = t * t * t
      const cx = c1 * a.x + c2 * a.x + c3 * b.x + c4 * b.x
      const cy = c1 * a.y + c2 * midY + c3 * midY + c4 * b.y
      const r = 1.1 + (1 - t) * 1.2
      ctx.beginPath()
      ctx.arc(cx, cy, r, 0, Math.PI * 2)
      ctx.fillStyle = danger ? `rgba(251,113,133,${0.9 * (1 - t * 0.6)})` : `rgba(165,180,252,${0.9 * (1 - t * 0.6)})`
      ctx.fill()
      ctx.beginPath()
      ctx.arc(cx, cy, r * 2.6, 0, Math.PI * 2)
      ctx.fillStyle = danger ? 'rgba(244,63,94,.14)' : 'rgba(99,102,241,.14)'
      ctx.fill()
    }
  })
  ctx.restore()
}

/** 这一层有多少节点（大项目里底板要退成纯轮廓） */
function layerNodeCount(layer) {
  return layer === 'tab' ? (props.model?.tables?.length || 0) : (props.model?.objects?.length || 0)
}

/** 节点尺寸系数：跟着缩放走，缩到很小就一起变小（以前只看透视系数，100 张表时显得又粗又挤） */
function nodeScale(id, point) {
  const layer = layerOf(id)
  const flatNow = flattened.value === layer
  if (flatNow) {
    // 展平后内容是归一化铺进页面的，相机恒为 1——尺寸要按**这一页有多少节点**来定
    const count = layer === 'tab' ? (props.model?.tables?.length || 1) : (props.model?.objects?.length || 1)
    const density = Math.max(0.4, Math.min(1.15, Math.sqrt(26 / Math.max(1, count))))
    return Math.max(0.34, Math.min(1.3, flatCam.k * density * 1.15))
  }
  return Math.max(0.34, Math.min(1.4, cam.k * (point.f || 1) * 1.15))
}

function drawNode(id) {
  const item = lookup.get(id)
  const point = screenOf(id)
  if (!item || !point) return
  const alpha = alphaOf(id)
  if (alpha <= 0.04) return
  const scale = nodeScale(id, point)
  const isHover = hover.value?.key === id
  const isActive = layerOf(id) === 'tab' ? item.key === props.activeTableKey : item.className === props.activeClassName
  const r = (layerOf(id) === 'tab' ? 6 : 7.5) * scale

  ctx.save()
  ctx.globalAlpha = alpha
  // 实心为主：填充＝状态色，描边＝同色深一档；只有"什么都没有"的节点才空心
  const status = statusColor(item)
  const filled = Boolean(item.ok || item.un || item.cf)
  const fillAlpha = filled ? 0.88 : 0.12
  if (layerOf(id) === 'tab') {
    ctx.beginPath()
    ctx.roundRect(point.x - r, point.y - r, r * 2, r * 2, 2)
    ctx.fillStyle = hexA(status, fillAlpha)
    ctx.fill()
    ctx.strokeStyle = hexA(status, filled ? 1 : 0.85)
    ctx.lineWidth = Math.max(0.6, (filled ? 1.5 : 1.1) * Math.min(1, scale + 0.25))
    ctx.stroke()
  } else {
    ctx.beginPath()
    if (isAssociationRecord({ entity_type: item.entityType })) {
      ctx.moveTo(point.x, point.y - r)
      ctx.lineTo(point.x + r, point.y)
      ctx.lineTo(point.x, point.y + r)
      ctx.lineTo(point.x - r, point.y)
      ctx.closePath()
    } else {
      ctx.arc(point.x, point.y, r, 0, Math.PI * 2)
    }
    ctx.fillStyle = hexA(status, fillAlpha)
    ctx.fill()
    ctx.strokeStyle = hexA(status, filled ? 1 : 0.85)
    ctx.lineWidth = Math.max(0.6, (filled ? 1.5 : 1.1) * Math.min(1, scale + 0.25))
    ctx.stroke()
  }
  // 不参与建模的表：虚线描边、压淡，一眼区分
  if (item.excluded) {
    ctx.beginPath()
    ctx.setLineDash([2, 2])
    ctx.strokeStyle = 'rgba(148,163,184,.9)'
    ctx.lineWidth = 1.2
    if (layerOf(id) === 'tab') ctx.roundRect(point.x - r - 2, point.y - r - 2, (r + 2) * 2, (r + 2) * 2, 3)
    else ctx.arc(point.x, point.y, r + 2, 0, Math.PI * 2)
    ctx.stroke()
    ctx.setLineDash([])
  }
  // 冲突：外面套一圈细红环（特殊的才加装饰）
  if (item.cf > 0) {
    ctx.beginPath()
    ctx.arc(point.x, point.y, r + 3, 0, Math.PI * 2)
    ctx.strokeStyle = 'rgba(225,29,72,.75)'
    ctx.lineWidth = 1.2
    ctx.stroke()
  }

  if (isHover || isActive) {
    ctx.beginPath()
    ctx.arc(point.x, point.y, r + 7, 0, Math.PI * 2)
    ctx.strokeStyle = isActive ? 'rgba(67,56,202,.8)' : 'rgba(148,163,184,.7)'
    ctx.lineWidth = 1
    ctx.setLineDash([3, 3])
    ctx.stroke()
    ctx.setLineDash([])
  }
  ctx.restore()

  // 名称默认**常显**（用户 2026-11-04：不要自动隐藏）；「自动」档留给 100 张表那种密度。
  // 两个保可读的补偿（不是隐藏）：字随缩放收小（8–11px）；缩得越小截得越短（10→6→4 字），
  // 再给文字加一圈白色描边，压在虚线/节点上也能读。
  const labelAlpha = Math.max(0.5, alpha)
  const fontSize = Math.max(8, Math.min(11, 9 * Math.max(0.55, scale) + 3))
  const maxChars = scale < 0.55 ? 4 : scale < 0.75 ? 6 : 10
  const raw = String(item.alias || item.name || '')
  const name = raw.length > maxChars ? `${raw.slice(0, maxChars)}…` : raw
  const text = item.entityType === 'association_entity' ? `${name} · 关联实体` : name
  ctx.save()
  ctx.globalAlpha = labelAlpha
  ctx.font = `${isHover || isActive ? '600' : '400'} ${fontSize.toFixed(1)}px -apple-system,"PingFang SC",sans-serif`
  ctx.textAlign = 'center'
  const baseline = point.y + r + fontSize + 2
  ctx.lineWidth = 3
  ctx.lineJoin = 'round'
  ctx.strokeStyle = 'rgba(255,255,255,.88)'
  ctx.strokeText(text, point.x, baseline)
  ctx.fillStyle = isHover || isActive ? '#1e293b' : 'rgba(71,85,105,.92)'
  ctx.fillText(text, point.x, baseline)
  ctx.textAlign = 'left'
  ctx.restore()
}

function drawDeriveLoops(onlyLayer = '') {
  [...world.keys()].forEach(id => {
    if (layerOf(id) !== 'obj') return
    if (onlyLayer && layerOf(id) !== onlyLayer) return
    const item = lookup.get(id)
    if (!item || !(item.modes || []).includes('derive')) return
    const p = screenOf(id)
    if (!p) return
    const r = Math.max(9, 12 * nodeScale(id, p))
    ctx.save()
    ctx.globalAlpha = alphaOf(id)
    ctx.setLineDash([3, 3])
    ctx.strokeStyle = 'rgba(217,70,239,.85)'
    ctx.lineWidth = 1.3
    ctx.beginPath()
    ctx.arc(p.x, p.y, r, -Math.PI * 0.42, Math.PI * 0.42)
    ctx.stroke()
    ctx.setLineDash([])
    // 末端小箭头，表示"由本对象的其它属性算出来"
    const ang = Math.PI * 0.42
    const ax = p.x + Math.cos(ang) * r
    const ay = p.y + Math.sin(ang) * r
    ctx.beginPath()
    ctx.moveTo(ax - 4, ay - 2)
    ctx.lineTo(ax, ay)
    ctx.lineTo(ax - 3, ay + 3)
    ctx.strokeStyle = 'rgba(217,70,239,.9)'
    ctx.stroke()
    ctx.restore()
  })
}

/** 把绘制裁到某一页里：放大某张表时，它的邻居不许溢到对面那一页去 */
function panePoly(layer) {
  const quad2 = paneQuad(paneOf(layer))
  return [quad2.innerTop, quad2.outerTop, quad2.outerBottom, quad2.innerBottom]
}

function clipToPane(layer) {
  const points = panePoly(layer)
  ctx.beginPath()
  points.forEach((point, index) => {
    if (index) ctx.lineTo(point.x, point.y)
    else ctx.moveTo(point.x, point.y)
  })
  ctx.closePath()
  ctx.clip()
}

/** 一页里的全部内容：域框 → 层内关系 → 节点 → 派生自环 */
/** 四边形"顶边中点"：标签贴在这里才不会被斜边甩到框外（min x / min y 不是同一个角） */
function topEdgeAnchor(poly) {
  const [a, b] = [...poly].sort((p, q) => p.y - q.y)
  return { x: (a.x + b.x) / 2, y: a.y }
}

/** 数据来源内部的域簇：**只标名字，不画框**。
 * 表层的主框是数据来源；一个数据来源里再套六七个虚线小框，框会盖过内容、也让人以为它们同级。
 * 这里改成在簇的上沿写一行小字（前面带色点），"这批表归哪个域"照样读得出来。
 */
function drawClusterFrames() {
  clusterFrames.forEach(frame => {
    const anchor = topEdgeAnchor(frame.poly)
    ctx.save()
    ctx.globalAlpha = sel.value && sel.value.scope !== 'layer' ? 0.45 : 0.8
    ctx.beginPath()
    ctx.arc(anchor.x - 34, anchor.y + 6, 2.6, 0, Math.PI * 2)
    ctx.fillStyle = hexA(frame.color, 0.9)
    ctx.fill()
    ctx.font = '600 9.5px -apple-system,"PingFang SC",sans-serif'
    ctx.fillStyle = hexA(frame.color, 0.92)
    ctx.fillText(frame.label, anchor.x - 27, anchor.y + 10)
    ctx.restore()
  })
}

function drawLayerContent(layer) {
  buildDomainFrames(layer)
  drawDomainFrames(layer)
  if (layer === 'tab') drawClusterFrames()
  drawRelations(layer)
  ;[...world.keys()]
    .filter(id => layerOf(id) === layer)
    .sort((a, b) => ((screenOf(a)?.y || 0) - (screenOf(b)?.y || 0)))
    .forEach(drawNode)
  drawDeriveLoops(layer)
}

function draw() {
  if (!ctx) return
  ctx.setTransform(DPR, 0, 0, DPR, 0, 0)
  ctx.clearRect(0, 0, W, H)
  if (!props.model) return
  lookup = new Map()
  ;(props.model.tables || []).forEach(item => lookup.set(item.id, item))
  ;(props.model.objects || []).forEach(item => lookup.set(item.id, item))

  if (flattened.value) {
    drawSplitPanes()
    rememberSplitPlates()
    // 映射线只在两页里可见：以前不裁，放大某张表后线会横穿整个画布
    domainFrames = []
    ;['tab', 'obj'].forEach(layer => {
      ctx.save()
      clipToPane(layer)
      drawProjections()
      ctx.restore()
    })
    ;['tab', 'obj'].forEach(layer => {
      ctx.save()
      clipToPane(layer)
      drawLayerContent(layer)
      ctx.restore()
    })
  } else {
    drawDualPlates()
    buildDomainFrames()
    drawDomainFrames()
    drawClusterFrames()
    drawRelations()
    drawProjections()
    ;[...world.keys()].sort((a, b) => ((screenOf(a)?.y || 0) - (screenOf(b)?.y || 0))).forEach(drawNode)
    drawDeriveLoops()
  }
  drawLink()
}

function drawLink() {
  if (!link.active) return
  const from = link.fromId ? screenOf(link.fromId) : { x: link.fromX, y: link.fromY }
  if (!from) return
  ctx.save()
  ctx.globalAlpha = 0.95
  ctx.setLineDash([5, 4])
  ctx.strokeStyle = 'rgba(79,70,229,.85)'
  ctx.lineWidth = 1.6
  ctx.beginPath()
  ctx.moveTo(from.x, from.y)
  ctx.lineTo(link.x, link.y)
  ctx.stroke()
  ctx.setLineDash([])
  ctx.beginPath()
  ctx.arc(link.x, link.y, 4, 0, Math.PI * 2)
  ctx.fillStyle = 'rgba(79,70,229,.9)'
  ctx.fill()
  // 落在业务域框上：整框高亮 + 说明，拖对象是换域、拖表是在这个域里新建对象
  if (link.domainKey) {
    const frame = domainFrames.find(item => item.layer === 'obj' && item.domainKey === link.domainKey)
    if (frame) {
      ctx.beginPath()
      frame.poly.forEach((p, i) => (i ? ctx.lineTo(p.x, p.y) : ctx.moveTo(p.x, p.y)))
      ctx.closePath()
      ctx.fillStyle = 'rgba(99,102,241,.10)'
      ctx.fill()
      ctx.strokeStyle = 'rgba(79,70,229,.9)'
      ctx.lineWidth = 2
      ctx.stroke()
      const isObjectDrag = link.fromId ? layerOf(link.fromId) === 'obj' : false
      const text = isObjectDrag ? `→ 移到业务域 · ${frame.label}` : `→ 在「${frame.label}」新建对象`
      ctx.font = '600 10.5px -apple-system,"PingFang SC",sans-serif'
      const width = ctx.measureText(text).width
      const anchor = frame.poly.reduce((best, p) => (p.y < best.y ? p : best), frame.poly[0])
      ctx.beginPath()
      ctx.roundRect(anchor.x + 4, anchor.y - 20, width + 14, 19, 6)
      ctx.fillStyle = 'rgba(255,255,255,.96)'
      ctx.fill()
      ctx.strokeStyle = 'rgba(79,70,229,.5)'
      ctx.lineWidth = 1
      ctx.stroke()
      ctx.fillStyle = '#4338ca'
      ctx.fillText(text, anchor.x + 11, anchor.y - 6)
    }
  }
  if (link.targetId) {
    const target = screenOf(link.targetId)
    if (target) {
      ctx.beginPath()
      ctx.arc(target.x, target.y, 16, 0, Math.PI * 2)
      ctx.strokeStyle = 'rgba(79,70,229,.95)'
      ctx.lineWidth = 2
      ctx.stroke()
      ctx.beginPath()
      ctx.arc(target.x, target.y, 22, 0, Math.PI * 2)
      ctx.strokeStyle = 'rgba(129,140,248,.35)'
      ctx.lineWidth = 5
      ctx.stroke()
      // 落点会写到哪个对象，在光标边上直接写出来（别让用户靠猜）
      const item = lookup.get(link.targetId)
      const text = item ? `→ ${item.alias || item.name || item.className}` : ''
      if (text) {
        ctx.font = '600 10.5px -apple-system,"PingFang SC",sans-serif'
        const width = ctx.measureText(text).width
        const bx = link.x + 12
        const by = link.y + 8
        ctx.beginPath()
        ctx.roundRect(bx, by, width + 14, 20, 6)
        ctx.fillStyle = 'rgba(255,255,255,.96)'
        ctx.fill()
        ctx.strokeStyle = 'rgba(79,70,229,.5)'
        ctx.lineWidth = 1
        ctx.stroke()
        ctx.fillStyle = '#4338ca'
        ctx.fillText(text, bx + 7, by + 14)
      }
    }
  }
  ctx.restore()
}

function tick() {
  flow += 0.0028
  // 有投影线时保持动效：每帧都重绘（节点几十个，代价可控）
  if (dirty || (props.model?.edges || []).length) draw()
  dirty = false
  raf = requestAnimationFrame(tick)
}

function resize() {
  const host = hostRef.value
  const canvas = canvasRef.value
  if (!host || !canvas) return
  DPR = Math.min(2, window.devicePixelRatio || 1)
  W = host.clientWidth
  H = host.clientHeight
  canvas.width = Math.max(1, Math.floor(W * DPR))
  canvas.height = Math.max(1, Math.floor(H * DPR))
  canvas.style.width = `${W}px`
  canvas.style.height = `${H}px`
  computePanes()
  fitView()
  dirty = true
}

function local(event) {
  const rect = canvasRef.value.getBoundingClientRect()
  return { x: event.clientX - rect.left, y: event.clientY - rect.top }
}

function paneAt(point) {
  if (!flattened.value) return ''
  if (point.x >= panes.left.x && point.x <= panes.left.x + panes.left.w && point.y >= panes.left.y && point.y <= panes.left.y + panes.left.h) return 'left'
  if (point.x >= panes.right.x && point.x <= panes.right.x + panes.right.w && point.y >= panes.right.y && point.y <= panes.right.y + panes.right.h) return 'right'
  return ''
}

function pick(point) {
  let best = null
  let bestDist = Infinity
  world.forEach((value, id) => {
    const p = screenOf(id)
    if (!p) return
    // 展平时节点被页裁掉了就别再命中：否则点在左页空白处，会选中溢到对面去的那张表
    if (flattened.value && !pointInPoly(p, panePoly(layerOf(id)))) return
    const scale = nodeScale(id, p)
    const r = Math.max(6, (layerOf(id) === 'tab' ? 6 : 7.5) * scale + 6)
    const dist = (p.x - point.x) ** 2 + (p.y - point.y) ** 2
    if (dist < r * r && dist < bestDist) {
      bestDist = dist
      best = id
    }
  })
  return best
}


function onMove(event) {
  const point = local(event)
  const dx = event.clientX - drag.sx
  const dy = event.clientY - drag.sy
  if (drag.button !== -1 && Math.abs(dx) + Math.abs(dy) > 3) drag.moved = true
  // 左键拖节点仍用于跨层映射，右键拖动只控制相机。
  if (drag.button === 0 && drag.nodeId && !link.active && Math.abs(dx) + Math.abs(dy) > 5) {
    link.active = true
    link.fromId = drag.nodeId
    link.targetId = ''
    canvasRef.value.style.cursor = 'crosshair'
    dirty = true
  }
  if (link.active) {
    link.x = point.x
    link.y = point.y
    link.targetId = pickOpposite(point, link.fromId)
    // 没落在节点上，再看是不是落在某个业务域框里：拖对象＝换域，拖表＝在这个域里新建对象
    link.domainKey = hitObjectDomain(point)?.domainKey || ''
    hover.value = null
    dirty = true
    return
  }
  if (drag.mode === 'orbit') {
    if (!drag.moved) return
    cam.yaw = drag.yaw + dx * 0.0055
    cam.pitch = Math.max(10 * DEG, Math.min(68 * DEG, drag.pitch + dy * 0.0035))
    dirty = true
    return
  }
  if (drag.mode === 'pan') {
    if (!drag.moved) return
    if (!flattened.value) {
      cam.px = drag.ox + dx
      cam.py = drag.oy + dy
    } else if (drag.pane) {
      const target = camForPane(drag.pane)
      target.x = drag.ox + dx
      target.y = drag.oy + dy
    }
    dirty = true
    return
  }
  const id = pick(point)
  if (!id) {
    const relation = pickRelation(point)
    if (relation) {
      const binding = explicitJunctionBinding(relation)
      hover.value = { kind: 'relation', relationKey: relation.key, alias: relation.name || '关系', cardinalityLabel: relationshipCardinalityBadge(relation), boundTable: binding?.table_name, x: point.x, y: point.y }
      canvasRef.value.style.cursor = 'pointer'
      dirty = true
      return
    }
    if (hover.value) {
      hover.value = null
      dirty = true
    }
    canvasRef.value.style.cursor = (hitDomain(point) || (flattened.value && hitLayerChip(point))) ? 'pointer' : flattened.value ? 'default' : 'grab'
    return
  }
  const item = lookup.get(id)
  if (!item) return
  canvasRef.value.style.cursor = 'pointer'
  hover.value = layerOf(id) === 'tab'
    ? { key: id, kind: 'table', alias: item.alias || item.name, fields: item.fields, ok: item.ok, un: item.un, cf: item.cf, x: point.x, y: point.y }
    : { key: id, kind: 'object', alias: item.alias || item.className, attrs: item.attrs, ok: item.ok, un: item.un, cf: item.cf, x: point.x, y: point.y }
  dirty = true
}

function onLeave() {
  hover.value = null
  dirty = true
}

function onDown(event) {
  if (drag.button !== -1 || link.active || ![0, 1, 2].includes(event.button)) return
  menu.open = false
  const point = local(event)
  drag.button = event.button
  drag.moved = false
  drag.point = point
  drag.nodeId = event.button === 0 ? pick(point) || '' : ''
  drag.pane = drag.nodeId ? '' : paneAt(point)
  // 双层视图用右键旋转，展平后的倾斜仍由「页角度」控制。
  if (drag.button === 2) drag.mode = flattened.value ? '' : 'orbit'
  else drag.mode = !drag.nodeId && (!flattened.value || drag.pane) ? 'pan' : ''
  drag.sx = event.clientX
  drag.sy = event.clientY
  const paneCam = flattened.value && drag.pane ? camForPane(drag.pane) : null
  drag.ox = paneCam ? paneCam.x : cam.px
  drag.oy = paneCam ? paneCam.y : cam.py
  drag.yaw = cam.yaw
  drag.pitch = cam.pitch
  window.addEventListener('mousemove', onCameraMoveOutside)
  window.addEventListener('mouseup', onUp)
  window.addEventListener('blur', cancelCanvasDrag)
}

function onCameraMoveOutside(event) {
  if (drag.mode && event.target !== canvasRef.value) onMove(event)
}

function clearCanvasDrag() {
  drag.button = -1
  drag.mode = ''
  drag.nodeId = ''
  window.removeEventListener('mousemove', onCameraMoveOutside)
  window.removeEventListener('mouseup', onUp)
  window.removeEventListener('blur', cancelCanvasDrag)
}

function cancelCanvasDrag() {
  clearCanvasDrag()
  if (!link.fromField) Object.assign(link, { active: false, fromId: '', targetId: '', domainKey: '' })
  if (canvasRef.value) canvasRef.value.style.cursor = 'default'
  dirty = true
}

function onUp(event) {
  if (event.button !== drag.button) return
  const { button, moved, point, nodeId, pane } = drag
  clearCanvasDrag()
  if (button === 2) {
    if (!moved && event.target === canvasRef.value) openCanvasMenu(event)
    return
  }
  if (button !== 0) return
  if (link.active) {
    const fromId = link.fromId
    const targetId = link.targetId
    const domainKey = link.domainKey
    link.active = false
    link.fromId = ''
    link.targetId = ''
    link.domainKey = ''
    drag.nodeId = ''
    if (canvasRef.value) canvasRef.value.style.cursor = 'default'
    if (fromId && targetId) {
      const fromTable = layerOf(fromId) === 'tab' ? lookup.get(fromId) : lookup.get(targetId)
      const toObject = layerOf(fromId) === 'obj' ? lookup.get(fromId) : lookup.get(targetId)
      if (fromTable?.key && toObject?.className) {
        emit('map', { tableKey: fromTable.key, className: toObject.className })
      }
    } else if (fromId && domainKey) {
      // 落在业务域框上：拖对象＝换域，拖表＝在这个域里按表新建对象
      const item = lookup.get(fromId)
      if (layerOf(fromId) === 'obj' && item?.className) {
        emit('move-domain', { className: item.className, domainKey, label: item.alias || item.className })
      } else if (item?.key) {
        emit('map-new-in-domain', { tableKey: item.key, domainKey })
      }
    } else if (fromId && layerOf(fromId) === 'obj') {
      // 拖对象到空白＝新建一个业务域，把它放进去
      const obj = lookup.get(fromId)
      const under = domainFrames.find(frame => pointInPoly(drag.point || { x: -1, y: -1 }, frame.poly))
      if (obj?.className) {
        if (under && under.layer === 'tab') {
          // 表层框是数据来源分组，不是业务域：先讲清楚，别让它变成"建新域"
          showHint('这个框是「数据来源分组」；换业务域请拖到本体层的业务域框里')
        } else {
          emit('domain-new-with-object', { className: obj.className, label: obj.alias || obj.className })
        }
      }
    } else if (fromId && layerOf(fromId) === 'tab') {
      // 拖到「本体那一侧」的空白处＝新建对象
      const pane = paneAt(drag.point || { x: 0, y: 0 })
      const table = lookup.get(fromId)
      const under = domainFrames.find(frame => pointInPoly(drag.point || { x: -1, y: -1 }, frame.poly))
      if (table?.key) {
        if (under && under.layer === 'tab') {
          showHint('要「在这个域里新建对象」，请把表拖到本体层的业务域框上')
        } else if (!flattened.value || pane === paneOf('obj')) {
          // 展平时本体侧在右页；双层模式下没有"页"，拖到空白就当新建
          emit('map-new', { tableKey: table.key })
        }
      }
    }
    dirty = true
    return
  }
  const relation = !nodeId && !moved ? pickRelation(point) : null
  if (moved) {
    dirty = true
    return
  }
  if (relation) {
    sel.value = { scope: 'relation', key: relation.key, label: `关系 · ${relationLabel(relation, true) || '未命名'}` }
    dirty = true
    return
  }
  if (nodeId) {
    const item = lookup.get(nodeId)
    const name = item?.alias || item?.name || item?.className || ''
    sel.value = { scope: 'node', key: nodeId, label: `${layerOf(nodeId) === 'tab' ? '表' : '对象'} · ${name}` }
    // 点表＝展开字段（再点一次收起）：先放大这一页，再把字段卡贴在左边
    if (layerOf(nodeId) === 'tab' && item?.key) {
      const next = props.expandedKey === item.key ? '' : item.key
      emit('expand', { tableKey: next })
      if (next) nextTick(() => focusExpanded(next))
    }
  } else {
    const frame = hitDomain(point)
    if (frame && frame.layer === 'obj') {
      sel.value = { scope: 'domain', key: frame.domainKey, label: `业务域 · ${frame.label}` }
    } else if (frame && frame.layer === 'tab') {
      // 表层的大框＝数据来源分组：点它就是"聚焦这个数据来源"（其余元素按未选中透明度退后）
      const sourceId = Number(String(frame.domainKey || '').replace(/^ds:/, ''))
      sel.value = { scope: 'source', key: sourceId, label: `数据来源 · ${frame.label}` }
    } else if (pane) {
      const layer = pane === 'left' ? 'tab' : 'obj'
      sel.value = { scope: 'layer', layer, label: layer === 'tab' ? '数据来源层' : '本体层' }
    } else {
      const layer = hitPlate(point)
      sel.value = layer ? { scope: 'layer', layer, label: layer === 'tab' ? '数据来源层' : '本体层' } : null
    }
  }
  dirty = true
}

/* ---------------- 表展开卡：字段拖到右侧对象 ---------------- */
const fieldDrag = { item: null, startX: 0, startY: 0, startCanvas: { x: 0, y: 0 } }

function collapseCard() {
  emit('expand', { tableKey: '' })
}

function startFieldDrag(event, item) {
  if (event.button !== 0) return
  event.preventDefault()
  dragFieldKey.value = item.key
  fieldDrag.item = item
  fieldDrag.startX = event.clientX
  fieldDrag.startY = event.clientY
  fieldDrag.startCanvas = local(event)
  window.addEventListener('pointermove', onFieldDragMove)
  window.addEventListener('pointerup', onFieldDragUp, { once: true })
}

function onFieldDragMove(event) {
  if (!fieldDrag.item) return
  if (!link.active) {
    if (Math.hypot(event.clientX - fieldDrag.startX, event.clientY - fieldDrag.startY) < 5) return
    link.active = true
    link.fromId = ''
    link.fromField = true
    link.fromX = fieldDrag.startCanvas.x
    link.fromY = fieldDrag.startCanvas.y
    link.targetId = ''
    document.body.style.cursor = 'grabbing'
  }
  link.x = event.clientX - canvasRef.value.getBoundingClientRect().left
  link.y = event.clientY - canvasRef.value.getBoundingClientRect().top
  link.targetId = pickLayerNode({ x: link.x, y: link.y }, 'obj')
  dirty = true
}

function onFieldDragUp() {
  window.removeEventListener('pointermove', onFieldDragMove)
  const item = fieldDrag.item
  fieldDrag.item = null
  dragFieldKey.value = ''
  document.body.style.cursor = ''
  if (!item) return
  if (!link.active) {
    showHint('按住这个字段往右侧对象上拖，就能把它映射过去')
    return
  }
  const targetId = link.targetId
  link.active = false
  link.fromField = false
  link.targetId = ''
  dirty = true
  const object = targetId ? lookup.get(targetId) : null
  if (object?.className) {
    emit('map-field', {
      tableKey: props.expandedKey,
      fieldKey: item.key,
      fieldName: item.name,
      className: object.className,
    })
  } else {
    showHint('要落在右侧某个对象上才算映射；落在空白处不会新建')
  }
}

function onWheel(event) {
  const point = local(event)
  if (!flattened.value) {
    const beforeX = (point.x - W / 2 - cam.px) / cam.k
    const beforeY = (point.y - H / 2 - cam.py) / cam.k
    cam.k = Math.max(0.2, Math.min(2.6, cam.k * (event.deltaY < 0 ? 1.1 : 0.9)))
    cam.px = point.x - W / 2 - beforeX * cam.k
    cam.py = point.y - H / 2 - beforeY * cam.k
    dirty = true
    return
  }
  const pane = paneAt(point)
  if (!pane) return
  const target = camForPane(pane)
  const box = pane === 'left' ? panes.left : panes.right
  const beforeX = (point.x - box.x - box.w / 2 - target.x) / target.k
  const beforeY = (point.y - box.y - box.h / 2 - target.y) / target.k
  target.k = Math.max(0.2, Math.min(3, target.k * (event.deltaY < 0 ? 1.1 : 0.9)))
  target.x = point.x - box.x - box.w / 2 - beforeX * target.k
  target.y = point.y - box.y - box.h / 2 - beforeY * target.k
  dirty = true
}

function onDblClick(event) {
  const point = local(event)
  const id = pick(point)
  if (!id) {
    const relation = pickRelation(point)
    if (relation) openMenu(point.x, point.y, 'relation', relation.key || `${relation.from}\u0002${relation.to}`)
    return
  }
  const item = lookup.get(id)
  if (!item) return
  emit('drill', { type: layerOf(id) === 'tab' ? 'table' : 'object', key: layerOf(id) === 'tab' ? item.key : item.className })
}

/* ---------------- 右键菜单：画布只认"点到什么"，业务命令由宿主编排 ---------------- */

function pickRelation(point) {
  if (flattened.value && !pointInPoly(point, panePoly('obj'))) return null
  let best = null
  // 保持线段命中区窄；基数标签本身也能操作，不必精确点到虚线。
  let bestDist = 3.5 * 3.5
  for (const rel of props.model?.relations || []) {
    if (layerOf(rel.from) !== 'obj' || layerOf(rel.to) !== 'obj') continue
    if (relationAlpha(rel) * (relationFocused(rel) ? 1 : 0.9) <= 0.04) continue
    const geometry = relationGeometry(rel)
    if (!geometry) continue
    const { label, points } = geometry
    const badge = relationshipCardinalityBadge(rel)
    const dist = relationPathDistanceSquared(point, points)
    const score = badge && Math.abs(point.x - label.x) <= 14 && Math.abs(point.y - label.y) <= 7
      ? Math.min(dist, 4)
      : dist
    if (score < bestDist) {
      bestDist = score
      best = rel
    }
  }
  return best
}

/** 右键目标的完整身份：父级据此决定弹哪个框、调哪个既有接口 */
function targetOf(kind, key) {
  if (kind === 'table') {
    const item = lookup.get(`t:${key}`) || [...lookup.values()].find(entry => entry.key === key)
    return { kind, key, label: item?.alias || item?.name || key, tableKey: key, datasourceId: item?.datasourceId }
  }
  if (kind === 'object') {
    const item = [...lookup.values()].find(entry => entry.className === key)
    return { kind, key, label: item?.alias || key, className: key, domainKey: item?.domainKey }
  }
  if (kind === 'domain') {
    const frame = domainFrames.find(entry => entry.frameKey === key)
    return { kind, key, label: frame?.label || key, domainKey: frame?.domainKey || key, layer: frame?.layer }
  }
  if (kind === 'relation') {
    const relations = props.model?.relations || []
    let rel = relations.find(entry => String(entry.key || '') === String(key))
    if (!rel) {
      const [from, to] = String(key).split('\u0002')
      rel = relations.find(entry => entry.from === from && entry.to === to)
    }
    return { kind, key: String(rel?.key || key), label: rel?.name || '关系', from: rel?.from || '', to: rel?.to || '', name: rel?.name || '', cardinality: normalizeProjectionCardinality(rel?.cardinality), definition: rel?.definition || null, relationship_mapping: rel?.relationship_mapping || {} }
  }
  if (kind === 'source') {
    // 兼容菜单传入数据来源 id，或表层数据来源框的 frameKey（`tab|ds:<id>`）。
    const frame = domainFrames.find(entry => entry.frameKey === String(key))
    const sourceId = frame ? Number(String(frame.domainKey || '').replace(/^ds:/, '')) : Number(key)
    const source = (sources.value || []).find(entry => Number(entry.id) === sourceId)
    return {
      kind,
      key: String(sourceId),
      label: source?.name || frame?.label || `数据来源 ${sourceId}`,
      datasourceId: sourceId,
    }
  }
  return { kind: 'blank', key: '', label: '空白处' }
}

/** 内置项（进入血缘 / 展开字段 / 居中）+ 宿主编排的命令，按目标类型过滤 */
function buildMenuItems(kind) {
  const items = []
  if (kind === 'table') {
    items.push({ id: 'builtin.drill', label: '进入血缘视图', kind: 'builtin' })
    items.push({ id: 'builtin.expand', label: '展开字段 → 拖到对象', kind: 'builtin' })
  }
  if (kind === 'object') items.push({ id: 'builtin.drill', label: '在血缘视图里查看该对象', kind: 'builtin' })
  if (kind === 'table' || kind === 'object') items.push({ id: 'builtin.locate', label: '在画布里居中', kind: 'builtin' })
  const extra = (props.commands || []).filter(item => (item.kinds || []).includes(kind))
  if (extra.length) {
    if (items.length) items.push({ id: 'sep-1', divider: true })
    extra.forEach(item => items.push({ id: `cmd.${item.id}`, label: item.label, kind: 'command', command: item.id, danger: Boolean(item.danger) }))
  }
  return items
}

function openMenu(x, y, kind, key) {
  const target = targetOf(kind, key)
  const items = buildMenuItems(kind)
  if (!items.length) {
    menu.open = false
    return
  }
  menu.open = true
  menu.x = Math.max(6, Math.min(x, W - 190))
  menu.y = Math.max(6, Math.min(y, H - 26 - items.length * 24))
  menu.kind = kind
  menu.key = key
  menu.label = target.label
  menu.items = items
}

function runMenuItem(item) {
  menu.open = false
  const target = targetOf(menu.kind, menu.key)
  if (item.kind === 'command') {
    emit('command', { id: item.command, target })
    return
  }
  if (item.id === 'builtin.drill') {
    emit('drill', { type: menu.kind === 'table' ? 'table' : 'object', key: menu.kind === 'table' ? target.tableKey : target.className })
    return
  }
  if (item.id === 'builtin.expand') {
    const next = props.expandedKey === target.tableKey ? '' : target.tableKey
    emit('expand', { tableKey: next })
    if (next) nextTick(() => focusExpanded(next))
    return
  }
  if (item.id === 'builtin.locate') locateMenu(menu.key)
}

function openCanvasMenu(event) {
  const point = local(event)
  const id = pick(point)
  if (id) {
    const item = lookup.get(id)
    const kind = layerOf(id) === 'tab' ? 'table' : 'object'
    openMenu(point.x, point.y, kind, kind === 'table' ? item.key : item.className)
    return
  }
  const hit = pickRelation(point)
  if (hit) {
    openMenu(point.x, point.y, 'relation', hit.key || `${hit.from}\u0002${hit.to}`)
    return
  }
  const frame = hitDomain(point)
  if (frame && frame.layer === 'obj') {
    openMenu(point.x, point.y, 'domain', frame.frameKey)
    return
  }
  if (frame && frame.layer === 'tab') {
    // 左上角数据来源面板移除后，数据来源动作统一收进表层大框的右键菜单。
    const sourceId = Number(String(frame.domainKey || '').replace(/^ds:/, ''))
    if (Number.isFinite(sourceId)) {
      openMenu(point.x, point.y, 'source', String(sourceId))
      return
    }
  }
  openMenu(point.x, point.y, 'blank', '')
}

function locateMenu(key = menu.key) {
  menu.open = false
  const id = [...world.keys()].find(entry => (layerOf(entry) === 'tab' ? lookup.get(entry)?.key : lookup.get(entry)?.className) === key)
  if (!id) return
  const p = screenOf(id)
  if (!p) return
  if (!flattened.value) {
    cam.px += W / 2 - p.x
    cam.py += H / 2 - p.y
  } else {
    const pane = paneOf(layerOf(id))
    const target = camForPane(pane)
    const box = pane === 'left' ? panes.left : panes.right
    target.x += box.x + box.w / 2 - p.x
    target.y += box.y + box.h / 2 - p.y
  }
  dirty = true
}

let fitted = false
watch(() => props.model, () => {
  rebuild()
  nextTick(() => {
    computePanes()
    // 只做一次取景：保存/映射后模型会重建，这时如果重新 fitView，
    // 正在放大的那张表会被打回全景（用户正在拖字段，视角不能跳）
    if (!fitted && world.size) {
      fitView()
      fitted = true
    } else {
      dirty = true
    }
  })
}, { immediate: true, deep: false })

watch(() => [props.activeTableKey, props.activeClassName], () => { dirty = true })

function onKeyDown(event) {
  if (event.key === 'Escape' && menu.open) {
    menu.open = false
    return
  }
  if (event.key === 'Escape' && props.expandedKey) {
    event.stopPropagation()
    collapseCard()
  }
}

onMounted(() => {
  ctx = canvasRef.value.getContext('2d')
  resize()
  const observer = new ResizeObserver(() => resize())
  observer.observe(hostRef.value)
  onBeforeUnmount(() => observer.disconnect())
  window.addEventListener('keydown', onKeyDown)
  raf = requestAnimationFrame(tick)
  nextTick(resize)
  // 仅供本地调试与取点脚本使用（生产构建里整段会被摇掉）
  if (import.meta.env.DEV) {
    window.__projCanvas = {
      nodes: () => [...world.keys()].map(id => {
        const point = screenOf(id)
        const item = lookup.get(id)
        const info = member(id)
        return point
          ? { id, x: point.x, y: point.y, layer: layerOf(id), domainKey: info.domainKey || '', alias: item?.alias || item?.name || item?.className || '' }
          : null
      }).filter(Boolean),
      layout: () => ({ flattened: flattened.value, panes, card: cardBox.value, flatCam: { ...flatCam }, isoCam: { ...isoCam } }),
      state: () => ({ expanded: props.expandedKey, sel: sel.value, fields: props.fields.length }),
      relations: () => (props.model?.relations || []).map(rel => {
        const center = relationGeometry(rel)?.label
        return center ? { name: rel.name, key: rel.key, x: center.x, y: center.y } : null
      }).filter(Boolean),
      frames: () => domainFrames.map(frame => {
        const xs = frame.poly.map(p => p.x)
        const ys = frame.poly.map(p => p.y)
        return {
          label: frame.label,
          layer: frame.layer,
          domainKey: frame.domainKey,
          frameKey: frame.frameKey,
          x: (Math.min(...xs) + Math.max(...xs)) / 2,
          y: (Math.min(...ys) + Math.max(...ys)) / 2,
          x0: Math.min(...xs),
          x1: Math.max(...xs),
          y0: Math.min(...ys),
          y1: Math.max(...ys),
          poly: frame.poly.map(p => ({ x: p.x, y: p.y })),
        }
      }),
    }
  }
})

onBeforeUnmount(() => {
  cancelAnimationFrame(raf)
  clearCanvasDrag()
  window.removeEventListener('keydown', onKeyDown)
  window.removeEventListener('pointermove', onFieldDragMove)
  window.clearTimeout(hintTimer)
})
</script>

<style scoped>
.mcv-proj { position: relative; flex: 1 1 auto; min-height: 0; overflow: hidden; background: #fbfcfe; container-type: inline-size; }
.mcv-proj-cv { display: block; width: 100%; height: 100%; }
.mcv-proj-stats {
  position: absolute; top: 10px; left: 50%; transform: translateX(-50%); z-index: 4;
  display: flex; gap: 14px; padding: 5px 12px; border-radius: 8px;
  background: rgba(255,255,255,.95); border: 1px solid #e2e8f0; box-shadow: 0 6px 16px -14px rgba(15,23,42,.4);
  color: #475569; font-size: 12px;
}
.mcv-proj-stats .item { display: inline-flex; align-items: center; gap: 4px; }
.mcv-proj-stats b { color: #0f172a; font-size: 12px; }
.mcv-proj-stats .item.is-warn b { color: #b45309; }
.mcv-proj-stats .dot { width: 6px; height: 6px; border-radius: 50%; }
.mcv-proj-stats .dot.is-merge { background: #6366f1; }
.mcv-proj-stats .dot.is-split { background: #06b6d4; }
.mcv-proj-stats .dot.is-new { background: #10b981; }
.mcv-proj-stats .dot.is-derive { background: #d946ef; }
.mcv-proj-stats .dot.is-out { background: #94a3b8; }
.mcv-proj-stats .dot.is-idle { background: #cbd5e1; }
.mcv-proj-legend i.is-merge { background: #8b5cf6; height: 2px; border-radius: 0; }
.mcv-proj-legend i.is-split { background: #06b6d4; height: 2px; border-radius: 0; }
.mcv-proj-legend i.is-derive { background: transparent; border-top: 1px dashed #d946ef; height: 0; border-radius: 0; }
.mcv-proj-junction { position:absolute; z-index:5; inset:auto 12px 12px auto; max-width:min(440px, calc(100% - 24px)); max-height:30%; overflow:auto; padding:10px 12px; border:1px solid #cbd5e1; border-radius:6px; background:#fff; color:#334155; font-size:12px; overflow-wrap:anywhere; }
.mcv-proj-junction > div + div { display:flex; flex-wrap:wrap; gap:4px 10px; margin-top:4px; }
.mcv-proj-tip-anchor { position: absolute; width: 1px; height: 1px; pointer-events: none; }
.mcv-proj-tip-content { display: grid; gap: 2px; }
:global(.mcv-proj-hover-tooltip) { pointer-events: none; }
.mcv-proj-menu {
  position: absolute; z-index: 6; min-width: 150px; padding: 4px; border-radius: 8px;
  background: #fff; border: 1px solid var(--color-border, #e2e8f0); box-shadow: 0 12px 26px -14px rgba(15, 23, 42, .35);
}
.mcv-proj-menu-head { padding: 4px 7px 5px; color: #94a3b8; font-size: 12px; }
.mcv-proj-menu button {
  display: block; width: 100%; padding: 5px 7px; border: 0; border-radius: 5px;
  background: transparent; color: #334155; font-size: 13px; text-align: left; cursor: pointer;
}
.mcv-proj-menu button:hover { background: #eef2ff; color: #4338ca; }
.mcv-proj-menu button.is-danger { color: #b91c1c; }
.mcv-proj-menu button.is-danger:hover { background: #fef2f2; color: #991b1b; }
.mcv-proj-menu-sep { height: 1px; margin: 3px 4px; background: #eef2f7; }
.mcv-proj-legend {
  position: absolute; right: 14px; top: 12px; display: grid; gap: 3px; padding: 6px 9px;
  background: rgba(255, 255, 255, .94); border: 1px solid var(--color-border, #e2e8f0); border-radius: 8px;
  color: #64748b; font-size: 12px;
}
.mcv-proj-legend-row { display: flex; flex-wrap: wrap; align-items: center; gap: 4px 6px; }
.mcv-proj-legend { max-width: 250px; }
.mcv-proj-legend i { width: 8px; height: 8px; border-radius: 2px; display: inline-block; }
.mcv-proj-legend i.is-tab { background: #10b981; border: 1px solid #0f9f74; }
.mcv-proj-legend i.is-obj { background: #10b981; border: 1px solid #0f9f74; border-radius: 50%; }
.mcv-proj-legend i.is-ok { background: #10b981; border-radius: 50%; }
.mcv-proj-legend i.is-un { background: #b45309; border-radius: 50%; }
.mcv-proj-legend i.is-cf { background: #e11d48; border-radius: 50%; }
.mcv-proj-legend i.is-association { width: 7px; height: 7px; border: 1px solid #6366f1; border-radius: 0; transform: rotate(45deg); }
.mcv-proj-hint {
  position: absolute; right: 14px; bottom: 12px; display: flex; gap: 10px; padding: 6px 10px;
  background: rgba(255, 255, 255, .94); border: 1px solid var(--color-border, #e2e8f0); border-radius: 8px;
  color: #94a3b8; font-size: 12px;
}
.mcv-proj-hint-strong { color: #4338ca; }

/* 中等宽度先给右上图例留位，避免统计条与图例相撞。 */
@container (min-width: 761px) and (max-width: 920px) {
  .mcv-proj-stats {
    right: 242px;
    left: 12px;
    transform: none;
    justify-content: center;
  }
}

/* 画布变窄时，统计条铺满顶部，图例移到左下，避免两块覆盖层互相压住。 */
@container (max-width: 760px) {
  .mcv-proj-stats {
    left: 12px;
    right: 12px;
    transform: none;
    flex-wrap: wrap;
    justify-content: center;
    gap: 4px 12px;
  }
  .mcv-proj-legend {
    top: auto;
    right: auto;
    bottom: 76px;
    left: 14px;
    max-width: calc(100% - 28px);
  }
  .mcv-proj-hint {
    left: 14px;
    right: 14px;
    flex-wrap: wrap;
    justify-content: flex-end;
    gap: 4px 10px;
  }
}

@container (max-width: 480px) {
  .mcv-proj-stats { font-size: 11px; gap: 3px 8px; }
  .mcv-proj-legend { bottom: 92px; }
}

/* 表展开卡：点一张表后贴在左侧页面上，字段可直接拖到右边对象 */
.mcv-fcard {
  position: absolute; z-index: 5; display: flex; flex-direction: column;
  background: rgba(255, 255, 255, .97); border: 1px solid #c7d2fe; border-radius: 10px;
  box-shadow: 0 18px 40px -26px rgba(15, 23, 42, .55);
}
.mcv-fcard-head {
  flex: none; display: flex; align-items: center; gap: 8px; padding: 7px 9px 6px;
  border-bottom: 1px solid #eef2ff;
}
.mcv-fcard-title { color: #1e293b; font-size: 13px; font-weight: 600; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.mcv-fcard-meta { margin-left: auto; flex: none; color: #94a3b8; font-size: 11px; }
.mcv-fcard-close {
  flex: none; width: 18px; height: 18px; padding: 0; border: 0; border-radius: 4px;
  background: transparent; color: #94a3b8; font-size: 13px; line-height: 1; cursor: pointer;
}
.mcv-fcard-close:hover { background: #f1f5f9; color: #475569; }
.mcv-fcard-list { flex: 1 1 auto; min-height: 0; overflow-y: auto; padding: 3px 4px; }
.mcv-frow {
  display: flex; align-items: center; gap: 6px; height: 22px; padding: 0 5px; border-radius: 5px;
  color: #334155; font-size: 12px; cursor: grab; user-select: none;
}
.mcv-frow:hover { background: #eef2ff; }
.mcv-frow.is-dragging { background: #e0e7ff; box-shadow: inset 0 0 0 1px #a5b4fc; }
.mcv-frow-dot { flex: none; width: 6px; height: 6px; border-radius: 50%; background: #cbd5e1; }
.mcv-frow.is-ok .mcv-frow-dot { background: #10b981; }
.mcv-frow.is-un .mcv-frow-dot { background: #f59e0b; }
.mcv-frow.is-cf .mcv-frow-dot { background: #e11d48; }
.mcv-frow.is-ig .mcv-frow-dot { background: #94a3b8; }
.mcv-frow-name { flex: 1 1 auto; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.mcv-frow-type { flex: none; color: #a3b0c2; font-size: 11px; }
.mcv-frow-target { flex: none; max-width: 96px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; color: #6366f1; font-size: 11px; }
.mcv-frow-target.is-un { color: #b45309; }
.mcv-frow-target.is-ig { color: #94a3b8; }
.mcv-frow.is-empty { color: #94a3b8; cursor: default; }
.mcv-fcard-foot {
  flex: none; padding: 5px 9px 6px; border-top: 1px solid #eef2ff;
  color: #94a3b8; font-size: 11px; line-height: 1.4;
}
.mcv-proj-toast {
  position: absolute; left: 50%; bottom: 46px; transform: translateX(-50%); z-index: 6;
  padding: 6px 12px; border-radius: 7px; background: rgba(30, 41, 59, .94);
  color: #e2e8f0; font-size: 12px; pointer-events: none;
}
</style>
