<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { Handle, MarkerType, Position, VueFlow, useVueFlow } from '@vue-flow/core'
import api from '@/api'
import WorkbenchCanvasZoom from './components/WorkbenchCanvasZoom.vue'
import { buildDomainProcessLayout, buildOntologyProcessGraph, PROCESS_NODE_HEIGHT as NODE_HEIGHT, PROCESS_NODE_WIDTH, processNeighbors, resolveProcessDomainBands } from './workbenchProcessGraph.js'
import { ReloadOutlined } from '@ant-design/icons-vue'
import { t } from '@/i18n'
import '@vue-flow/core/dist/style.css'
import '@vue-flow/core/dist/theme-default.css'

/**
 * 本体「业务流程」视图（2026-11-25，vue-flow 重写）。
 *
 * 上一版用 cytoscape 画，边做不出自然弧度、节点只能是 canvas 图形。这一版换 vue-flow：
 * - 节点是 HTML 卡片，展示对象名称和起点等状态；
 * - 边是原生贝塞尔曲线，标签单独渲染，不会被线压住；
 * - 拖拽、缩放、fitView 都是内置能力，坐标仍按 `view_key=process` 存服务端。
 *
 * 读法层（全量建图、引用方向、结构起点、分层折行）全部在 workbenchProcessGraph.js，这里只负责画。
 */
const props = defineProps({
  graphData: { type: Object, default: () => ({}) },
  getDomainColor: { type: Function, default: () => '#64748b' },
  getDomainName: { type: Function, default: key => key },
  domainFilter: { type: String, default: '' },
  selectedClassName: { type: String, default: '' },
  projectId: { type: [Number, String], default: 0 },
  ontologyId: { type: [Number, String], default: 0 },
})

const emit = defineEmits(['select-node', 'open-detail', 'overrides-change'])

const { fitView, setCenter, zoomIn, zoomOut, getViewport, setViewport, getNodes } = useVueFlow()

const canvasRef = ref(null)
const zoomLabel = ref(1)
const viewportState = ref({ x: 0, y: 0, zoom: 1 })
const layoutLoaded = ref(false)
const serverLayoutLoaded = ref(false)
const inspectedObject = ref('')
const hoveredEdge = ref('')
const saveState = ref('idle')
const savedPositions = ref({})

// ── 人工纠偏 ──────────────────────────────────────────────
const OVERRIDES_STORAGE_KEY = 'workbench:process-overrides'
const overrides = ref(loadOverrides())
const contextMenu = ref(null)
const contextMenuRef = ref(null)
const healthOpen = ref(false)
// 聚焦：只看某个对象的上下游（临时读法，不写库）
const focusState = ref({ className: '', direction: 'downstream' })
let saveTimer = 0
let fitTimer = 0
let canvasResizeObserver = null
let lastCanvasSize = ''
const LAYOUT_VERSION = 6

function overridesStorageKey() {
  return `${OVERRIDES_STORAGE_KEY}:${props.projectId || 0}:${props.ontologyId || 0}`
}

function normalizeOverrides(raw = {}) {
  return {
    startClassName: String(raw?.startClassName || ''),
    reversedEdgeIds: Array.isArray(raw?.reversedEdgeIds) ? raw.reversedEdgeIds.map(String) : [],
    hiddenEdgeIds: Array.isArray(raw?.hiddenEdgeIds) ? raw.hiddenEdgeIds.map(String) : [],
    hiddenVerbs: Array.isArray(raw?.hiddenVerbs) ? raw.hiddenVerbs.map(String) : [],
    hiddenClassNames: Array.isArray(raw?.hiddenClassNames) ? raw.hiddenClassNames.map(String) : [],
  }
}

function emptyOverrides() {
  return normalizeOverrides({})
}

function loadOverrides() {
  try {
    const raw = window.localStorage.getItem(`${OVERRIDES_STORAGE_KEY}:${props.projectId || 0}:${props.ontologyId || 0}`)
    return raw ? normalizeOverrides(JSON.parse(raw)) : emptyOverrides()
  } catch (error) {
    return emptyOverrides()
  }
}

function persistOverrides() {
  try {
    window.localStorage.setItem(overridesStorageKey(), JSON.stringify(overrides.value))
  } catch (error) {
    // 隐私模式下只影响本机兜底，服务端仍是事实源
  }
  emit('overrides-change', overrides.value)
}

function updateOverrides(patch = {}) {
  overrides.value = { ...overrides.value, ...patch }
  persistOverrides()
  scheduleSave()
}

function resetOverrides() {
  overrides.value = emptyOverrides()
  persistOverrides()
  scheduleSave()
}

const healthIssueCount = computed(() => {
  const health = layoutSummary.value?.health
  if (!health) return 0
  // 只报「需要有人看一眼」的事实：自环、回边、多入口。
  // 未连接对象单独统计（它不代表流程有问题，只是还没建关系）。
  return (health.selfLoopRelations?.length || 0)
    + (health.backEdges?.length || 0)
    + (health.multiStartComponents?.length || 0)
})

const overrideCount = computed(() => {
  const value = overrides.value
  return (value.startClassName ? 1 : 0)
    + value.reversedEdgeIds.length
    + value.hiddenEdgeIds.length
    + value.hiddenVerbs.length
    + value.hiddenClassNames.length
})

const saveStateLabel = computed(() => {
  if (saveState.value === 'saving') return t('保存中…')
  if (saveState.value === 'saved') return t('布局已保存')
  if (saveState.value === 'error') return t('保存失败（已暂存本地）')
  return ''
})

const processGraph = computed(() => buildOntologyProcessGraph({
  classes: props.graphData?.classes || [],
  relationships: props.graphData?.relationships || [],
  domainFilter: props.domainFilter,
  focusClassName: focusState.value.className,
  focusDirection: focusState.value.direction,
  overrides: overrides.value,
}))
const layoutSummary = computed(() => processGraph.value)
const connectedGroupCount = computed(() => processGraph.value.components.filter(component => !component.unconnected).length)
const labelResizeObservers = new WeakMap()

function updateProcessLabelScroll(el) {
  const text = el.firstElementChild
  if (!text) return
  const distance = Math.max(0, text.scrollWidth - el.clientWidth)
  el.style.setProperty('--process-label-scroll-distance', `${distance}px`)
  el.style.setProperty('--process-label-scroll-duration', `${Math.max(4, distance / 24)}s`)
  text.classList.toggle('is-overflowing', distance > 0)
}

const vProcessLabelScroll = {
  mounted(el) {
    updateProcessLabelScroll(el)
    const observer = new ResizeObserver(() => updateProcessLabelScroll(el))
    observer.observe(el)
    observer.observe(el.firstElementChild)
    labelResizeObservers.set(el, observer)
  },
  updated: updateProcessLabelScroll,
  beforeUnmount(el) {
    labelResizeObservers.get(el)?.disconnect()
    labelResizeObservers.delete(el)
  },
}
const autoPositions = computed(() => buildDomainProcessLayout(processGraph.value.nodes, processGraph.value.edges, {
  startClassName: overrides.value.startClassName,
  nodeHeight: NODE_HEIGHT,
}))
const domainLayout = computed(() => {
  const automatic = autoPositions.value
  const custom = savedPositions.value
  const positions = new Map(processGraph.value.nodes.map(node => {
    const point = !isPartialView.value && custom[node.id] ? custom[node.id] : automatic.get(node.id)
    const fallback = automatic.get(node.id) || { x: 0, y: 0, width: PROCESS_NODE_WIDTH }
    return [node.id, { ...fallback, ...point }]
  }))
  return resolveProcessDomainBands(processGraph.value.nodes, positions, automatic, {
    nodeHeight: NODE_HEIGHT,
  })
})
const neighbors = computed(() => processNeighbors(processGraph.value.edges, inspectedObject.value))
const isPartialView = computed(() => Boolean(focusState.value.className || props.domainFilter))

// ── 画布数据 ──────────────────────────────────────────────
const NODE_HALF_HEIGHT = NODE_HEIGHT / 2

const flowNodes = computed(() => {
  const graph = processGraph.value
  const positions = autoPositions.value
  const resolved = domainLayout.value.positions
  const items = []

  const pointOf = node => resolved.get(node.id) || positions.get(node.id) || { x: 0, y: 0 }

  graph.nodes.forEach(node => {
    const point = pointOf(node)
    const width = positions.get(node.id)?.width || PROCESS_NODE_WIDTH
    items.push({
      id: node.id,
      type: 'process-node',
      // vue-flow 的 position 是节点左上角；算法层给的是中心点
      position: { x: point.x - width / 2, y: point.y - NODE_HALF_HEIGHT },
      data: {
        label: node.label,
        isStart: node.isStart,
        unconnected: Boolean(node.unconnected),
        selected: String(node.id) === String(props.selectedClassName || ''),
        className: node.id,
        width,
      },
      draggable: !isPartialView.value,
      zIndex: 2,
    })
  })
  return items
})

/** 域背景及防碰撞位移使用同一布局结果，确保背景矩形不相互重叠。 */
const bands = computed(() => domainLayout.value.bands.map(band => ({
  ...band,
  tone: props.getDomainColor(band.id) || '#64748b',
  label: (band.id && props.getDomainName(band.id)) || t('未分域'),
})))

function bandStyle(band = {}) {
  const view = viewportState.value
  const zoom = Number(view.zoom) || 1
  return {
    left: `${band.x * zoom + view.x}px`,
    top: `${band.y * zoom + view.y}px`,
    width: `${band.width * zoom}px`,
    height: `${band.height * zoom}px`,
  }
}

const flowEdges = computed(() => processGraph.value.edges.map(edge => {
  const classes = ['process-edge']
  if (edge.backEdge) classes.push('is-back')
  if (edge.manualReversed) classes.push('is-flipped')
  if (edge.crossDomain) classes.push('is-cross-domain')
  const edgeLabel = edge.manualReversed ? `⇄ ${edge.label}` : edge.label
  const inspected = inspectedObject.value
  const related = inspected && (edge.from === inspected || edge.to === inspected)
  if (related) classes.push('is-flowing')
  const emphasized = related || hoveredEdge.value === edge.id
  const showLabel = emphasized || (!inspected && zoomLabel.value >= 0.62 && !edge.crossDomain)
  const sourcePoint = autoPositions.value.get(edge.from)
  const targetPoint = autoPositions.value.get(edge.to)
  const sourceY = domainLayout.value.positions.get(edge.from)?.y ?? sourcePoint?.y ?? 0
  const targetY = domainLayout.value.positions.get(edge.to)?.y ?? targetPoint?.y ?? 0
  const down = Number(sourceY) < Number(targetY)
  const stroke = emphasized
    ? (related && edge.to === inspected ? '#7951cf' : '#4263dc')
    : edge.backEdge ? '#fb923c' : edge.crossDomain ? '#aab8cb' : '#94a3b8'
  return {
    id: edge.id,
    source: edge.from,
    target: edge.to,
    // 内置贝塞尔：源在右端口、目标在左端口，跨层时自然起弧
    sourceHandle: edge.crossDomain ? (down ? 'out-bottom' : 'out-top') : 'out-right',
    targetHandle: edge.crossDomain ? (down ? 'in-top' : 'in-bottom') : 'in-left',
    type: edge.crossDomain ? 'smoothstep' : 'default',
    pathOptions: edge.crossDomain ? { borderRadius: 7, offset: 13 } : { curvature: 0.28 },
    label: showLabel ? edgeLabel : '',
    markerEnd: { type: MarkerType.ArrowClosed, color: stroke },
    class: classes.join(' '),
    animated: false,
    zIndex: emphasized ? 1 : 0,
    data: { fullLabel: edge.label },
    style: {
      stroke,
      opacity: inspected && !emphasized ? 0.22 : edge.crossDomain && !emphasized ? 0.64 : 1,
      strokeWidth: emphasized ? 2.2 : 1.4,
      strokeDasharray: related ? '7 5' : edge.backEdge || edge.crossDomain ? '5 4' : undefined,
    },
    labelStyle: {
      fill: edge.backEdge ? '#ea580c' : '#94a3b8',
      fontSize: '10.5px',
      fontWeight: 500,
    },
    labelBgStyle: { fill: '#ffffff', fillOpacity: 0.86 },
    labelBgPadding: [3, 2],
    labelBgBorderRadius: 3,
  }
}))

// ── 交互 ─────────────────────────────────────────────────
function resourceOfNode(node = {}) {
  const className = String(node.id || '')
  const cls = (props.graphData?.classes || []).find(item => String(item.class_name || item.entity_key || '') === className) || {}
  const domainKey = String(cls.domain || cls.domain_key || '')
  return {
    type: 'ontology-object',
    key: className,
    className,
    title: cls.class_alias || cls.alias || cls.display_name || cls.name_zh || className,
    kind: t('本体对象'),
    summary: t('{0} 个属性 · {1}', [Array.isArray(cls.attributes) ? cls.attributes.length : 0, props.getDomainName(domainKey) || t('未分域')]),
    defaultDrawerTab: 'detail',
    payload: cls,
  }
}

function onNodeClick({ node }) {
  contextMenu.value = null
  inspectedObject.value = inspectedObject.value === node.id ? '' : node.id
  emit('select-node', null)
}

function onNodeDoubleClick({ node }) {
  emit('open-detail', resourceOfNode(node))
}

function onPaneClick() {
  contextMenu.value = null
  inspectedObject.value = ''
  emit('select-node', null)
}

async function openContextMenu(event, details) {
  const inset = 6
  const { clientX, clientY } = event
  const menu = { ...details, x: 0, y: 0, positioned: false }
  contextMenu.value = menu
  const activeMenu = contextMenu.value
  await nextTick()
  if (contextMenu.value !== activeMenu || !contextMenuRef.value) return
  const { width, height } = contextMenuRef.value.getBoundingClientRect()
  const { clientWidth, clientHeight } = document.documentElement
  const place = (cursor, size, limit) => {
    const preferred = cursor + inset + size <= limit - inset ? cursor + inset : cursor - inset - size
    return Math.max(inset, Math.min(preferred, limit - size - inset))
  }
  contextMenu.value.x = place(clientX, width, clientWidth)
  contextMenu.value.y = place(clientY, height, clientHeight)
  contextMenu.value.positioned = true
}

function onCanvasContextMenu() {
  contextMenu.value = null
}

function onNodeContextMenu({ event, node }) {
  void openContextMenu(event, {
    kind: 'node',
    id: node.id,
    label: String(node.data?.label || ''),
    isStart: Boolean(node.data?.isStart),
  })
}

function onEdgeContextMenu({ event, edge }) {
  const sourceLabel = flowNodes.value.find(node => node.id === edge.source)?.data?.label || edge.source
  const targetLabel = flowNodes.value.find(node => node.id === edge.target)?.data?.label || edge.target
  void openContextMenu(event, {
    kind: 'edge',
    id: edge.id,
    label: String(edge.data?.fullLabel || ''),
    title: `${sourceLabel} · ${edge.data?.fullLabel || ''} · ${targetLabel}`,
  })
}

function toggleListValue(list = [], value = '') {
  const text = String(value || '')
  if (!text) return list
  return list.includes(text) ? list.filter(item => item !== text) : [...list, text]
}

function menuSetStart() {
  const id = contextMenu.value?.id
  contextMenu.value = null
  if (!id) return
  updateOverrides({ startClassName: overrides.value.startClassName === id ? '' : id })
}

/** 聚焦：只看这个对象的下游 / 上游（临时读法，不写库） */
function menuFocus(direction = 'downstream') {
  const id = contextMenu.value?.id
  contextMenu.value = null
  if (!id) return
  inspectedObject.value = ''
  focusState.value = { className: id, direction: direction === 'upstream' ? 'upstream' : 'downstream' }
  nextTick(() => fitAll())
}

function clearFocus() {
  if (!focusState.value.className) return
  focusState.value = { className: '', direction: 'downstream' }
  inspectedObject.value = ''
  nextTick(() => fitAll())
}

function menuClearFocus() {
  contextMenu.value = null
  clearFocus()
}

function menuExcludeNode() {
  const id = contextMenu.value?.id
  contextMenu.value = null
  if (!id) return
  updateOverrides({ hiddenClassNames: toggleListValue(overrides.value.hiddenClassNames, id) })
}

function menuFlipEdge() {
  const id = contextMenu.value?.id
  contextMenu.value = null
  if (!id) return
  updateOverrides({ reversedEdgeIds: toggleListValue(overrides.value.reversedEdgeIds, id) })
}

function menuHideEdge() {
  const id = contextMenu.value?.id
  contextMenu.value = null
  if (!id) return
  updateOverrides({ hiddenEdgeIds: toggleListValue(overrides.value.hiddenEdgeIds, id) })
}

function menuHideVerb() {
  const verb = contextMenu.value?.label
  contextMenu.value = null
  if (!verb) return
  updateOverrides({ hiddenVerbs: toggleListValue(overrides.value.hiddenVerbs, verb) })
}

/** 体检项定位：边定位到两端节点，节点直接居中。 */
function focusHealthTarget(kind = '', id = '') {
  if (kind === 'edge') {
    const edge = flowEdges.value.find(item => item.id === String(id))
    if (!edge) return
    const nodes = flowNodes.value.filter(node => node.id === edge.source || node.id === edge.target)
    if (nodes.length) fitView({ nodes, padding: 0.6, duration: 300 })
    return
  }
  const node = flowNodes.value.find(item => item.id === String(id))
  if (node) setCenter(node.position.x, node.position.y, { zoom: 1, duration: 300 })
}

// ── 布局持久化 ────────────────────────────────────────────
function syncPositionsFromGraph() {
  const next = { ...savedPositions.value }
  getNodes.value.forEach(node => {
    const width = Number(node.data?.width || PROCESS_NODE_WIDTH)
    next[node.id] = {
      x: Number(node.position.x) + width / 2,
      y: Number(node.position.y) + NODE_HALF_HEIGHT,
    }
  })
  savedPositions.value = next
}

function scheduleSave() {
  if (!layoutLoaded.value || !serverLayoutLoaded.value || isPartialView.value) return
  saveState.value = 'saving'
  window.clearTimeout(saveTimer)
  saveTimer = window.setTimeout(() => { void saveLayoutNow() }, 900)
}

async function saveLayoutNow() {
  const projectId = Number(props.projectId)
  const ontologyId = Number(props.ontologyId)
  if (!projectId || !ontologyId || isPartialView.value || !serverLayoutLoaded.value) {
    saveState.value = 'idle'
    return
  }
  syncPositionsFromGraph()
  const current = getViewport()
  try {
    await api.ontology.saveLayout(projectId, ontologyId, {
      nodes: savedPositions.value,
      viewport: {
        zoom: current.zoom,
        pan: { x: current.x, y: current.y },
        process_view: {
          version: 1,
          layoutVersion: LAYOUT_VERSION,
          overrides: overrides.value,
        },
      },
    }, 'process')
    saveState.value = 'saved'
  } catch (error) {
    saveState.value = 'error'
    console.warn('[ProjectWorkbench] 保存业务流程布局失败', error)
  }
}

function normalizeSavedNodes(raw) {
  if (Array.isArray(raw)) {
    return Object.fromEntries(raw
      .filter(item => item && item.id)
      .map(item => [String(item.id), { x: Number(item.x), y: Number(item.y) }]))
  }
  if (raw && typeof raw === 'object') {
    const result = {}
    Object.entries(raw).forEach(([id, point]) => {
      if (!point || !Number.isFinite(Number(point.x)) || !Number.isFinite(Number(point.y))) return
      result[String(id)] = { x: Number(point.x), y: Number(point.y) }
    })
    return result
  }
  return {}
}

async function loadSavedLayout() {
  const projectId = Number(props.projectId)
  const ontologyId = Number(props.ontologyId)
  window.clearTimeout(saveTimer)
  saveState.value = 'idle'
  inspectedObject.value = ''
  hoveredEdge.value = ''
  layoutLoaded.value = false
  serverLayoutLoaded.value = false
  savedPositions.value = {}
  focusState.value = { className: '', direction: 'downstream' }
  overrides.value = loadOverrides()
  if (!projectId || !ontologyId) {
    layoutLoaded.value = true
    return
  }
  try {
    const res = await api.ontology.getLayout(projectId, ontologyId, { view_key: 'process' })
    if (projectId !== Number(props.projectId) || ontologyId !== Number(props.ontologyId)) return
    const payload = res?.data ?? res ?? null
    if (payload && typeof payload === 'object') {
      const view = payload.viewport?.process_view
      const sameVersion = Number(view?.layoutVersion || 0) === LAYOUT_VERSION
      savedPositions.value = sameVersion ? normalizeSavedNodes(payload.nodes) : {}
      if (view?.overrides) overrides.value = normalizeOverrides(view.overrides)
      serverLayoutLoaded.value = true
      persistOverrides()
    }
  } catch (error) {
    console.warn('[ProjectWorkbench] 读取业务流程布局失败', error)
  }
  layoutLoaded.value = true
}

function resetLayout() {
  if (!isPartialView.value) savedPositions.value = {}
  nextTick(() => {
    fitAll()
    scheduleSave()
  })
}

// ── 视图 ─────────────────────────────────────────────────
const MIN_ZOOM = 0.1
const MAX_FIT_ZOOM = 0.95
const FIT_DELAY_MS = 140
const RESIZE_FIT_DELAY_MS = 120

/**
 * 自己算 fit，不用 fitView：
 * 这个页面里画布被左树 + AI 面板夹窄，vue-flow 的 fitView 在动态重建节点时
 * 经常按 0 尺寸算出 100%，内容直接溢出到画布外。
 */
/**
 * 适配视图：用**算法层坐标**算包围盒，不读 DOM。
 * vue-flow 的 fitView 对 HTML 卡片节点经常量到 0 尺寸，结果永远 100%、内容溢出；
 * 算法坐标是确定的（层距 + 卡片估算宽度），算出来的缩放稳定可预期。
 * 视口计算放进防抖定时器：动态重建节点时连续 fit 会互相覆盖，只保留最后一帧。
 */
function fitAll(delay = FIT_DELAY_MS) {
  window.clearTimeout(fitTimer)
  fitTimer = window.setTimeout(() => {
    const el = canvasRef.value
    const graph = processGraph.value
    if (!el || !graph.nodes.length) return
    const width = el.clientWidth
    const height = el.clientHeight
    // 隐藏页签或布局尚未完成时不要用 0 尺寸计算视口。
    if (width <= 0 || height <= 0) return
    const positions = autoPositions.value
    const resolved = domainLayout.value.positions
    const boxes = graph.nodes.map(node => {
      const auto = positions.get(node.id) || { x: 0, y: 0, width: PROCESS_NODE_WIDTH }
      const point = resolved.get(node.id) || auto
      return { x: point.x, y: point.y, width: auto.width || PROCESS_NODE_WIDTH }
    })
    const minX = Math.min(...boxes.map(box => box.x - box.width / 2))
    const maxX = Math.max(...boxes.map(box => box.x + box.width / 2))
    const minY = Math.min(...boxes.map(box => box.y - NODE_HALF_HEIGHT))
    const maxY = Math.max(...boxes.map(box => box.y + NODE_HALF_HEIGHT))
    // 小画布按比例缩小留白，避免固定 padding 把可用区域挤成负数。
    const padding = {
      top: Math.min(70, Math.max(40, height * 0.14)) + (connectedGroupCount.value > 1 ? 40 : 0),
      right: Math.min(76, Math.max(20, width * 0.16)),
      bottom: Math.min(64, Math.max(20, height * 0.1)),
      left: Math.min(48, Math.max(16, width * 0.1)),
    }
    const contentW = Math.max(1, maxX - minX)
    const contentH = Math.max(1, maxY - minY)
    const availableW = Math.max(1, width - padding.left - padding.right)
    const availableH = Math.max(1, height - padding.top - padding.bottom)
    const zoom = Math.max(MIN_ZOOM, Math.min(
      availableW / contentW,
      availableH / contentH,
      MAX_FIT_ZOOM,
    ))
    const pan = {
      x: padding.left + (availableW - contentW * zoom) / 2 - minX * zoom,
      y: padding.top - minY * zoom,
    }
    setViewport({ ...pan, zoom })
    viewportState.value = { ...pan, zoom }
    zoomLabel.value = zoom
  }, delay)
}

/** 侧栏拖拽或窗口缩放后自动重新适配；观察器本身做防抖，避免拖动时反复计算。 */
function observeCanvasResize() {
  if (canvasResizeObserver || typeof ResizeObserver === 'undefined' || !canvasRef.value) return
  canvasResizeObserver = new ResizeObserver(entries => {
    const rect = entries[0]?.contentRect
    if (!rect || rect.width <= 0 || rect.height <= 0) return
    const signature = `${Math.round(rect.width)}x${Math.round(rect.height)}`
    if (signature === lastCanvasSize) return
    lastCanvasSize = signature
    fitAll(RESIZE_FIT_DELAY_MS)
  })
  canvasResizeObserver.observe(canvasRef.value)
}

function onViewportChange(view = {}) {
  viewportState.value = {
    x: Number(view.x) || 0,
    y: Number(view.y) || 0,
    zoom: Number(view.zoom) || 1,
  }
  zoomLabel.value = viewportState.value.zoom
}

function zoomInStep() { zoomIn({ duration: 120 }); window.setTimeout(() => { zoomLabel.value = getViewport().zoom }, 140) }
function zoomOutStep() { zoomOut({ duration: 120 }); window.setTimeout(() => { zoomLabel.value = getViewport().zoom }, 140) }

/**
 * 自己接管滚轮缩放：vue-flow 只有 zoomOnScroll 开关，没有灵敏度参数。
 * 指数缩放在不同 deltaY 下更线性，且以鼠标位置为锚点，观感上不会「越缩越飘」。
 */
function onCanvasWheel(event) {
  if (!event || event.ctrlKey || event.metaKey) return
  const el = canvasRef.value
  if (!el) return
  event.preventDefault()
  const rect = el.getBoundingClientRect()
  const pointerX = event.clientX - rect.left
  const pointerY = event.clientY - rect.top
  const factor = 0.0016
  const current = getViewport()
  const rawScale = Math.exp(-event.deltaY * factor)
  const zoom = Math.min(1.6, Math.max(MIN_ZOOM, current.zoom * rawScale))
  const scale = zoom / (current.zoom || 1)
  const x = pointerX - (pointerX - current.x) * scale
  const y = pointerY - (pointerY - current.y) * scale
  setViewport({ x, y, zoom, duration: 0 })
  viewportState.value = { x, y, zoom }
  zoomLabel.value = zoom
}

/**
 * vue-flow 要等节点 DOM 量完尺寸才有正确的 bounds；
 * 太早 fitView 会算成默认 100%，内容直接被推出画布。
 */
function onNodesInitialized() {
  // 节点尺寸量完后再等一拍：这一帧的 flowNodes 可能还是上一批坐标
  window.setTimeout(() => fitAll(), 260)
}

async function onNodeDragStop() {
  if (isPartialView.value) return
  // 收下用户位置后，若所属数据域扩张造成碰撞，布局器只会平移受影响的整域；
  // 下一帧再读取 Vue Flow 的坐标，使避让和自定义位置一并持久化。
  syncPositionsFromGraph()
  await nextTick()
  syncPositionsFromGraph()
  scheduleSave()
}

/**
 * 进入视图一律重新 fit：节点坐标会随卡片尺寸/排布方式变化，硬恢复旧视口容易把内容推出画布。
 * 保存的 viewport 仍写库（换渲染层时可回放），但读的时候不拿它定位。
 */
async function applySavedViewport() {
  fitAll()
}

onMounted(async () => {
  observeCanvasResize()
  await loadSavedLayout()
  nextTick(() => { void applySavedViewport() })
  // 兜底：卡片尺寸要等字体/布局稳定才量得准，晚一点再 fit 一次
  window.setTimeout(() => fitAll(), 1400)
})

onBeforeUnmount(() => {
  window.clearTimeout(fitTimer)
  window.clearTimeout(saveTimer)
  canvasResizeObserver?.disconnect()
  canvasResizeObserver = null
})

watch(() => processGraph.value, () => {
  nextTick(() => {
    if (!Object.keys(savedPositions.value).length) fitAll()
  })
}, { deep: false })

// 节点从 0 变成 N（本体数据异步到达）时补一次 fit —— 首屏 fit 常常跑在数据之前，
// 结果是内容缩成一小块、下方全空。
watch(() => flowNodes.value.length, (count) => {
  if (count) nextTick(() => fitAll())
})

watch(() => [props.projectId, props.ontologyId], async () => {
  contextMenu.value = null
  await loadSavedLayout()
  nextTick(() => { void applySavedViewport() })
})

defineExpose({ fitAll, resetLayout, saveLayoutNow })
</script>

<template>
  <div class="workbench-process-graph-wrap" @contextmenu.capture.prevent="onCanvasContextMenu">
    <div class="process-actions">
      <span class="process-toolbar__counts">{{ $t('对象 {0} 个 · 关系 {1} 条', [processGraph.stats.objectCount, processGraph.stats.edgeCount]) }}</span>
      <em v-if="saveStateLabel" class="process-toolbar__save" :class="`is-${saveState}`">{{ saveStateLabel }}</em>
      <button
        v-if="focusState.className"
        type="button"
        class="process-toolbar__chip"
        :title="$t('退出聚焦，回到全部对象')"
        @click="clearFocus"
      >
        {{ $t('只看「{0}」{1} · {2} 个对象', [
          layoutSummary?.stats?.focus?.label || focusState.className,
          focusState.direction === 'upstream' ? $t('上游') : $t('下游'),
          layoutSummary?.stats?.focus?.objectCount || 0,
        ]) }}
        <span aria-hidden="true">✕</span>
      </button>
      <a-tooltip v-if="!isPartialView" :title="$t('重算布局（清除手动拖动的坐标）')">
        <button type="button" class="process-toolbar__icon" :aria-label="$t('重算布局')" @click="resetLayout">
          <ReloadOutlined />
        </button>
      </a-tooltip>
      <button
        v-if="overrideCount"
        type="button"
        class="process-toolbar__action"
        @click="resetOverrides"
      >
        {{ $t('恢复自动（已调整 {0} 处）', [overrideCount]) }}
      </button>
    </div>

    <div ref="canvasRef" class="process-flow-canvas" @wheel.capture="onCanvasWheel">
      <div class="process-band-layer" aria-hidden="true">
        <div
          v-for="band in bands"
          :key="band.id"
          class="process-band"
          :style="{ ...bandStyle(band), '--domain-color': band.tone }"
        >
          <span class="process-band__title">{{ band.label }}</span>
        </div>
      </div>

      <VueFlow
        :style="{ background: 'transparent' }"
        :nodes="flowNodes"
        :edges="flowEdges"
        :min-zoom="MIN_ZOOM"
        :max-zoom="1.6"
        :zoom-on-scroll="false"
        :pan-on-scroll="false"
        :pan-on-drag="[0]"
        :selection-key-code="null"
        :selection-on-drag="false"
        :nodes-draggable="!isPartialView"
        :nodes-connectable="false"
        :elements-selectable="true"
        :delete-key-code="null"
        :zoom-on-double-click="false"
        :elevate-nodes-on-select="false"
        @node-click="onNodeClick"
        @node-double-click="onNodeDoubleClick"
        @node-context-menu="onNodeContextMenu"
        @edge-context-menu="onEdgeContextMenu"
        @edge-mouse-enter="({ edge }) => hoveredEdge = edge.id"
        @edge-mouse-leave="hoveredEdge = ''"
        @pane-click="onPaneClick"
        @node-drag-stop="onNodeDragStop"
        @nodes-initialized="onNodesInitialized"
        @viewport-change="onViewportChange"
      >
        <template #node-process-node="{ data }">
          <div
            class="process-card"
            :class="{
              'is-start': data.isStart,
              'is-selected': inspectedObject ? inspectedObject === data.className : data.selected,
              'is-incoming': neighbors.incoming.has(data.className),
              'is-outgoing': neighbors.outgoing.has(data.className),
              'is-muted': inspectedObject && inspectedObject !== data.className
                && !neighbors.incoming.has(data.className) && !neighbors.outgoing.has(data.className),
            }"
            :style="{ width: `${data.width}px` }"
          >
            <Handle id="in-left" type="target" :position="Position.Left" class="process-handle" />
            <Handle id="out-right" type="source" :position="Position.Right" class="process-handle" />
            <Handle id="out-top" type="source" :position="Position.Top" class="process-handle process-handle--route" />
            <Handle id="out-bottom" type="source" :position="Position.Bottom" class="process-handle process-handle--route" />
            <Handle id="in-top" type="target" :position="Position.Top" class="process-handle process-handle--route" />
            <Handle id="in-bottom" type="target" :position="Position.Bottom" class="process-handle process-handle--route" />
            <span v-if="data.isStart" class="process-card__badge">{{ $t('起点') }}</span>
            <div class="process-card__body">
              <span v-process-label-scroll class="process-card__name" :title="data.label">
                <span class="process-card__name-text">{{ data.label }}</span>
              </span>
              <span
                v-if="data.unconnected"
                class="process-card__note"
              >{{ $t('没有关联关系') }}</span>
            </div>
          </div>
        </template>
      </VueFlow>
    </div>

    <p v-if="connectedGroupCount > 1" class="process-group-note">
      {{ $t('当前视图分为 {0} 组，组与组之间没有关系路径。', [connectedGroupCount]) }}
    </p>

    <!-- 右下角体检入口 -->
    <button
      type="button"
      class="process-health-trigger"
      :class="{ 'is-open': healthOpen }"
      :aria-expanded="healthOpen ? 'true' : 'false'"
      @click="healthOpen = !healthOpen"
    >
      {{ $t('流程体检') }}
      <em v-if="healthIssueCount" class="process-health-trigger__badge">{{ healthIssueCount }}</em>
      <span class="process-health-trigger__caret">{{ healthOpen ? '▾' : '▴' }}</span>
    </button>

    <div v-if="healthOpen" class="process-health-panel">
      <p class="process-health-overview">
        {{ $t('对象 {0} 个 · 关系 {1} 条', [layoutSummary?.stats?.objectCount || 0, layoutSummary?.stats?.sourceEdgeCount ?? layoutSummary?.stats?.edgeCount ?? 0]) }}
        <template v-if="layoutSummary?.stats?.focus">
          · {{ $t('只看「{0}」{1}', [
            layoutSummary.stats.focus.label,
            layoutSummary.stats.focus.direction === 'upstream' ? $t('上游') : $t('下游'),
          ]) }}
        </template>
        <template v-if="layoutSummary?.stats?.overriddenCount">
          · {{ $t('人工调整 {0} 处', [layoutSummary.stats.overriddenCount]) }}
        </template>
      </p>

      <section v-if="(layoutSummary?.health?.selfLoopRelations || []).length" class="process-health-group">
        <header>{{ $t('自环关系 {0} 条', [layoutSummary.health.selfLoopRelations.length]) }}</header>
        <p class="process-health-tip">{{ $t('关系的两端是同一个对象（例如「隶属」指向自己），画不成边；这是数据本身要修正的地方。') }}</p>
        <button
          v-for="item in layoutSummary.health.selfLoopRelations.slice(0, 6)"
          :key="'loop-' + item.id"
          type="button"
          class="process-health-item"
          @click="focusHealthTarget('node', item.className)"
        >{{ $t('{0} · {1}', [item.classLabel, item.label]) }}</button>
      </section>

      <section v-if="(layoutSummary?.health?.backEdges || []).length" class="process-health-group">
        <header>{{ $t('业务闭环 {0} 处', [layoutSummary.health.backEdges.length]) }}</header>
        <p class="process-health-tip">{{ $t('沿箭头方向成环；闭环不一定是错（退货、复诊本就该回环），确认它是有意为之即可。') }}</p>
        <button
          v-for="item in layoutSummary.health.backEdges.slice(0, 6)"
          :key="'back-' + item.id"
          type="button"
          class="process-health-item"
          @click="focusHealthTarget('edge', item.id)"
        >{{ $t('{0} · {1} · {2}', [item.from, item.label, item.to]) }}</button>
      </section>

      <section v-if="(layoutSummary?.health?.crossDomainEdges || []).length" class="process-health-group">
        <header>{{ $t('跨域关系 {0} 处', [layoutSummary.health.crossDomainEdges.length]) }}</header>
        <p class="process-health-tip">{{ $t('关系跨了业务域（画布上是虚线）；确认交接点有明确的责任对象。') }}</p>
        <button
          v-for="item in layoutSummary.health.crossDomainEdges.slice(0, 6)"
          :key="'cross-' + item.id"
          type="button"
          class="process-health-item"
          @click="focusHealthTarget('edge', item.id)"
        >{{ $t('{0} · {1} · {2}', [item.from, item.label, item.to]) }}</button>
      </section>

      <section v-if="(layoutSummary?.health?.multiStartComponents || []).length" class="process-health-group">
        <header>{{ $t('多入口流程 {0} 条', [layoutSummary.health.multiStartComponents.length]) }}</header>
        <p class="process-health-tip">{{ $t('一条流程有多个入度为 0 的入口，可能缺一条上游关系；也可右键指定唯一起点。') }}</p>
        <div
          v-for="(item, index) in layoutSummary.health.multiStartComponents"
          :key="'multi-' + index"
          class="process-health-item process-health-item--static"
        >{{ item.entries.join(' / ') }}</div>
      </section>

      <section v-if="(layoutSummary?.health?.unconnectedObjects || []).length" class="process-health-group">
        <header>
          {{ $t('没有关系的对象 {0} 个', [layoutSummary.health.unconnectedObjects.length]) }}
        </header>
        <p class="process-health-tip">
          {{ $t('这些对象没有任何关系，画在最后一条「未连接对象」带里；补上关系后会自动并入分层。') }}
        </p>
        <div class="process-health-chips">
          <span
            v-for="item in layoutSummary.health.unconnectedObjects.slice(0, 12)"
            :key="'iso-' + item.id"
            class="process-health-chip"
          >{{ item.label }}</span>
          <span v-if="layoutSummary.health.unconnectedObjects.length > 12" class="process-health-chip">+{{ layoutSummary.health.unconnectedObjects.length - 12 }}</span>
        </div>
      </section>

      <p v-if="!healthIssueCount && !(layoutSummary?.health?.unconnectedObjects || []).length" class="process-health-ok">{{ $t('没有发现明显的结构问题。') }}</p>
    </div>

    <Teleport to="body">
    <div
      v-if="contextMenu"
      ref="contextMenuRef"
      class="process-graph-menu"
      @contextmenu.prevent
      :style="{ left: contextMenu.x + 'px', top: contextMenu.y + 'px', visibility: contextMenu.positioned ? 'visible' : 'hidden' }"
      role="menu"
    >
      <template v-if="contextMenu.kind === 'node'">
        <div class="process-graph-menu__title">{{ contextMenu.label }}</div>
          <button type="button" role="menuitem" @click="menuSetStart">
            {{ contextMenu.isStart ? $t('取消起点标记') : $t('设为流程起点') }}
          </button>
          <button type="button" role="menuitem" @click="menuFocus('downstream')">{{ $t('只看它的下游') }}</button>
          <button type="button" role="menuitem" @click="menuFocus('upstream')">{{ $t('只看它的上游') }}</button>
          <button v-if="focusState.className" type="button" role="menuitem" @click="menuClearFocus">{{ $t('退出聚焦') }}</button>
          <button type="button" role="menuitem" @click="menuExcludeNode">{{ $t('排除该对象（含关系）') }}</button>
      </template>
      <template v-else>
        <div class="process-graph-menu__title">{{ contextMenu.title || contextMenu.label }}</div>
        <button type="button" role="menuitem" @click="menuFlipEdge">{{ $t('翻转这条关系的方向') }}</button>
        <button type="button" role="menuitem" @click="menuHideEdge">{{ $t('排除这条关系') }}</button>
        <button type="button" role="menuitem" @click="menuHideVerb">{{ $t('排除「{0}」这一类', [contextMenu.label]) }}</button>
      </template>
    </div>
    </Teleport>

    <div v-if="!layoutSummary?.nodes?.length" class="process-graph-empty">
      <strong>{{ $t('这张本体还没有对象') }}</strong>
      <p>{{ $t('业务流程视图会把本体里的所有对象和关系都画出来；先建对象，或检查业务域过滤与「排除」设置。') }}</p>
    </div>

    <WorkbenchCanvasZoom
      floating
      :value="zoomLabel"
      :top="54"
      @zoom-in="zoomInStep"
      @zoom-out="zoomOutStep"
      @reset="fitAll"
    />
  </div>
</template>

<style scoped>
.workbench-process-graph-wrap {
  position: absolute;
  /* 外层工具栏占 66~98px，画布从它下面开始，但工具条悬浮、不再占额外高度 */
  inset: calc(var(--workbench-title-row-height, 56px) + 50px) 0 0 0;
  width: 100%;
  height: 100%;
  min-height: 0;
  background:
    radial-gradient(circle at 1px 1px, #eef2f7 1px, transparent 0) 0 0 / 26px 26px,
    #fff;
}

.process-flow-canvas {
  position: absolute;
  inset: 0;
}

/* 底板层在 VueFlow 之下：只做视觉分组，不拦鼠标 */
.process-band-layer {
  position: absolute;
  inset: 0;
  z-index: 0;
  overflow: hidden;
  pointer-events: none;
}

.process-flow-canvas :deep(.vue-flow) {
  z-index: 1;
  width: 100%;
  height: 100%;
}

/* vue-flow 默认画布是浅灰底，这里去掉，用自己的点阵 */
.process-flow-canvas :deep(.vue-flow),
.process-flow-canvas :deep(.vue-flow__pane),
.process-flow-canvas :deep(.vue-flow__background) {
  background: transparent !important;
}
.process-flow-canvas :deep(.vue-flow__node) {
  cursor: grab;
}
.process-flow-canvas :deep(.vue-flow__node:active) {
  cursor: grabbing;
}
.process-flow-canvas :deep(.vue-flow__edge-path) {
  transition: stroke .12s;
}
.process-flow-canvas :deep(.vue-flow__edge:hover .vue-flow__edge-path) {
  stroke: #94a3b8;
}

/* 流程带底板 */
.process-band {
  position: absolute;
  border: 1px solid #e9eef6;
  border-radius: 14px;
  background: #f8fafc;
  box-shadow: inset 0 1px 0 rgba(255, 255, 255, 0.8);
}
.process-band__title {
  position: absolute;
  top: -10px;
  left: 16px;
  padding: 1px 8px;
  border: 1px solid #e9eef6;
  border-radius: 999px;
  background: #fff;
  color: var(--domain-color, #475569);
  font-size: 12px;
  font-weight: 650;
  line-height: 18px;
  white-space: nowrap;
}

/* 对象卡片 */
.process-card {
  position: relative;
  display: flex;
  align-items: stretch;
  width: 168px;
  height: 48px;
  box-sizing: border-box;
  border: 1px solid #e2e8f0;
  border-radius: 12px;
  background: #fff;
  box-shadow: 0 2px 6px rgba(15, 23, 42, 0.06);
  transition: border-color .12s, box-shadow .12s, opacity .16s;
}
.process-card:hover {
  border-color: #c7d2fe;
  box-shadow: 0 4px 14px rgba(79, 70, 229, 0.12);
}
.process-card.is-start {
  border-color: #c7d2fe;
  background: #fbfcff;
  box-shadow: 0 4px 14px rgba(79, 70, 229, 0.14);
}
.process-card.is-selected {
  border-color: #4f46e5;
  box-shadow: 0 0 0 3px rgba(79, 70, 229, 0.14);
}
.process-card.is-incoming:not(.is-selected) {
  border-color: #7951cf;
  background: #f6f1ff;
}
.process-card.is-outgoing:not(.is-selected) {
  border-color: #4263dc;
  background: #eef3ff;
}
.process-card.is-incoming.is-outgoing:not(.is-selected) { box-shadow: 0 0 0 2px #c4b5fd; }
.process-card.is-muted {
  opacity: .1;
  box-shadow: none;
}
.process-flow-canvas :deep(.is-flowing .vue-flow__edge-path) {
  animation: process-relation-flow .65s linear infinite;
}
@keyframes process-relation-flow {
  from { stroke-dashoffset: 0; }
  to { stroke-dashoffset: -12; }
}
@media (prefers-reduced-motion: reduce) {
  .process-flow-canvas :deep(.is-flowing .vue-flow__edge-path) { animation: none; }
}
.process-card :deep(.process-handle.process-handle--route) { opacity: 0; pointer-events: none; }
.process-card :deep(.process-handle) {
  width: 7px;
  height: 7px;
  border: 1.5px solid #c7d2fe;
  background: #fff;
  opacity: 0;
  transition: opacity .12s;
}
.process-card:hover :deep(.process-handle) {
  opacity: 1;
}

.process-card :deep(.process-handle) {
  width: 7px;
  height: 7px;
  border: 1.5px solid #c7d2fe;
  background: #fff;
  opacity: 0;
  transition: opacity .12s;
}
.process-card:hover :deep(.process-handle) {
  opacity: 1;
}

.process-group-note {
  position: absolute;
  top: 50px;
  left: 14px;
  z-index: 3;
  max-width: calc(100% - 28px);
  margin: 0;
  padding: 4px 8px;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  background: #fff;
  color: #475569;
  font-size: 12px;
  line-height: 18px;
  pointer-events: none;
}
.process-card__body {
  display: flex;
  flex-direction: column;
  justify-content: center;
  gap: 2px;
  width: 100%;
  min-width: 0;
  overflow: hidden;
  padding: 4px 10px;
}
.process-card__name {
  display: block;
  width: 100%;
  min-width: 0;
  color: #0f172a;
  font-size: 13px;
  font-weight: 550;
  line-height: 18px;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: clip;
}
.process-card__name-text {
  display: inline-block;
  min-width: 100%;
}
.process-card__name-text.is-overflowing {
  animation: process-label-scroll var(--process-label-scroll-duration) linear infinite alternate;
}
@keyframes process-label-scroll {
  0%, 10% { transform: translateX(0); }
  90%, 100% { transform: translateX(calc(-1 * var(--process-label-scroll-distance))); }
}
@media (prefers-reduced-motion: reduce) {
  .process-card__name-text.is-overflowing { animation: none; }
}
.process-card.is-start .process-card__name {
  font-weight: 650;
}
.process-card__note {
  color: #a3adbd;
  font-size: 10.5px;
  line-height: 14px;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.process-card__badge {
  position: absolute;
  top: -9px;
  left: 8px;
  padding: 0 7px;
  border-radius: 999px;
  background: #4f46e5;
  color: #fff;
  font-size: 10px;
  font-weight: 600;
  line-height: 17px;
  box-shadow: 0 2px 6px rgba(79, 70, 229, 0.3);
}

/* ── 摘要 / 体检 / 菜单（沿用上一版） ─────────────────── */
/* 顶部工具条：与画布分开，不遮挡内容 */
.process-toolbar,
.process-actions {
  position: absolute;
  top: 10px;
  z-index: 24;
  display: flex;
  align-items: center;
  gap: 10px;
  height: 34px;
  padding: 0 12px;
  border: 1px solid #e9eef6;
  border-radius: 10px;
  background: rgba(255, 255, 255, 0.94);
  box-shadow: 0 4px 14px rgba(15, 23, 42, 0.06);
  backdrop-filter: blur(6px);
  color: #475569;
  font-size: 12px;
}
.process-toolbar {
  left: 12px;
  max-width: calc(100% - 300px);
  overflow: hidden;
}
.process-actions {
  /* 和外层「去建模画布」那一行顶部对齐：用同一个 top 表达式，并脱离 wrap 的偏移 */
  position: fixed;
  /* 左侧「去建模画布」那一行实际落点是 标题行 + 50，不是 +10（外层还有一层内边距） */
  top: calc(var(--workbench-title-row-height, 56px) + 50px);
  right: 12px;
  gap: 8px;
}
.process-toolbar__title {
  color: #0f172a;
  font-size: 13px;
  font-weight: 650;
  white-space: nowrap;
}
.process-toolbar__stat,
.process-toolbar__starts {
  color: #64748b;
  white-space: nowrap;
}
.process-toolbar__starts {
  max-width: 320px;
  overflow: hidden;
  text-overflow: ellipsis;
}
.process-toolbar__spacer {
  flex: 1 1 auto;
}
.process-toolbar__save {
  color: #94a3b8;
  font-size: 11px;
  font-style: normal;
  white-space: nowrap;
}
.process-toolbar__save.is-error { color: #dc2626; }
.process-toolbar__save.is-saved { color: #059669; }
.process-toolbar__icon {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 26px;
  height: 26px;
  border: 1px solid transparent;
  border-radius: 6px;
  background: transparent;
  color: #64748b;
  cursor: pointer;
  font-size: 13px;
}
.process-toolbar__icon:hover {
  border-color: #e9eef6;
  background: #f8fafc;
  color: #4338ca;
}
.process-toolbar__action {
  height: 24px;
  padding: 0 9px;
  border: 1px solid #e9eef6;
  border-radius: 6px;
  background: #fff;
  color: #4f46e5;
  cursor: pointer;
  font-size: 11.5px;
  white-space: nowrap;
}
.process-toolbar__action:hover {
  border-color: #c7d2fe;
  background: #eef2ff;
}
.process-toolbar__chip {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  height: 24px;
  padding: 0 9px;
  border: 1px solid #c7d2fe;
  border-radius: 6px;
  background: #eef2ff;
  color: #4338ca;
  cursor: pointer;
  font-size: 11.5px;
  white-space: nowrap;
}
.process-toolbar__chip:hover { background: #e0e7ff; }
.process-toolbar__chip span { color: #94a3b8; font-size: 10px; }

/* 画布左下角图例：解释「附属对象」到底是什么 */
.process-legend {
  position: absolute;
  left: 12px;
  bottom: 46px;
  z-index: 5;
  max-width: calc(100% - 220px);
  padding: 3px 9px;
  border-radius: 7px;
  background: rgba(255, 255, 255, 0.9);
  color: #a3adbd;
  font-size: 10.5px;
  line-height: 16px;
  pointer-events: none;
}

/* 右下角体检入口 */
.workbench-process-graph-wrap :deep(.workbench-canvas-zoom) {
  /* 与关系图谱一致：固定到窗口右下角。组件把 top 写成内联样式，必须 !important 才压得住 */
  position: fixed !important;
  right: 12px !important;
  bottom: 14px !important;
  top: auto !important;
  left: auto !important;
  z-index: 30;
}

.process-health-trigger {
  position: absolute;
  right: 12px;
  bottom: 58px;
  z-index: 13;
  display: inline-flex;
  align-items: center;
  gap: 6px;
  height: 32px;
  padding: 0 12px;
  border: 1px solid #e9eef6;
  border-radius: 999px;
  background: rgba(255, 255, 255, 0.96);
  box-shadow: 0 4px 14px rgba(15, 23, 42, 0.08);
  color: #4338ca;
  cursor: pointer;
  font-size: 12px;
}
.process-health-trigger:hover {
  border-color: #c7d2fe;
  background: #eef2ff;
}
.process-health-trigger.is-open {
  border-color: #c7d2fe;
  background: #eef2ff;
}
.process-health-trigger__badge {
  min-width: 16px;
  padding: 0 4px;
  border-radius: 8px;
  background: #f59e0b;
  color: #fff;
  font-size: 10px;
  font-style: normal;
  line-height: 16px;
  text-align: center;
}
.process-health-trigger__caret {
  color: #94a3b8;
  font-size: 10px;
}

.process-health-panel {
  position: absolute;
  right: 12px;
  bottom: 98px;
  z-index: 12;
  width: min(360px, calc(100% - 32px));
  max-height: min(52%, 460px);
  overflow-y: auto;
  padding: 10px 12px;
  border: 1px solid #e2e8f0;
  border-radius: 10px;
  background: rgba(255, 255, 255, 0.97);
  box-shadow: 0 6px 18px rgba(15, 23, 42, 0.08);
  color: #475569;
  font-size: 12px;
  line-height: 18px;
}
.process-health-overview {
  margin: 0 0 8px;
  color: #94a3b8;
  font-size: 11px;
}
.process-health-group + .process-health-group {
  margin-top: 10px;
  padding-top: 9px;
  border-top: 1px dashed #e2e8f0;
}
.process-health-group header {
  color: #0f172a;
  font-weight: 650;
}
.process-health-tip {
  margin: 3px 0 5px;
  color: #94a3b8;
  font-size: 11px;
  line-height: 16px;
}
.process-health-item {
  display: block;
  width: 100%;
  margin-top: 2px;
  padding: 3px 6px;
  border: 0;
  border-radius: 5px;
  background: transparent;
  color: #334155;
  cursor: pointer;
  font-size: 12px;
  line-height: 18px;
  text-align: left;
}
.process-health-item:hover { background: #f1f5f9; }
.process-health-item--static { cursor: default; color: #64748b; }
.process-health-chips {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
  margin-top: 4px;
}
.process-health-chip {
  padding: 1px 7px;
  border-radius: 9px;
  background: #f1f5f9;
  color: #475569;
  font-size: 11px;
  line-height: 17px;
}
.process-health-ok {
  margin: 2px 0 0;
  color: #059669;
}

.process-graph-menu {
  position: fixed;
  z-index: 1100;
  box-sizing: border-box;
  min-width: min(168px, calc(100vw - 12px));
  max-width: min(320px, calc(100vw - 12px));
  max-height: calc(100dvh - 12px);
  overflow: auto;
  overflow-wrap: anywhere;
  padding: 4px;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  background: #fff;
  box-shadow: 0 10px 26px rgba(15, 23, 42, 0.16);
}
.process-graph-menu__title {
  padding: 4px 8px 6px;
  color: #94a3b8;
  font-size: 11px;
  line-height: 16px;
}
.process-graph-menu button {
  display: block;
  width: 100%;
  padding: 6px 9px;
  border: 0;
  border-radius: 6px;
  background: transparent;
  color: #334155;
  cursor: pointer;
  font-size: 12.5px;
  text-align: left;
}
.process-graph-menu button:hover {
  background: #eef2ff;
  color: #4338ca;
}

.process-graph-empty {
  position: absolute;
  top: 50%;
  left: 50%;
  z-index: 12;
  width: min(460px, calc(100% - 48px));
  transform: translate(-50%, -50%);
  padding: 18px 20px;
  border: 1px solid #e2e8f0;
  border-radius: 10px;
  background: #fff;
  color: #64748b;
  font-size: 13px;
  line-height: 21px;
}
.process-graph-empty strong {
  display: block;
  margin-bottom: 6px;
  color: #0f172a;
  font-size: 14px;
  font-weight: 650;
}
.process-graph-empty p { margin: 0; }
</style>
