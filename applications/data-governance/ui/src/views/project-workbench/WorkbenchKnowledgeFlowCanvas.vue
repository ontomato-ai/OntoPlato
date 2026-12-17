<script setup>
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue'
import { message, Modal } from 'ant-design-vue'
import {
  AimOutlined,
  ArrowLeftOutlined,
  ApartmentOutlined,
  CheckOutlined,
  DeleteOutlined,
  EditOutlined,
  PlusOutlined,
  QuestionCircleOutlined,
  RedoOutlined,
  ThunderboltOutlined,
  UndoOutlined,
} from '@ant-design/icons-vue'
// 注意：@vue-flow/core 1.48 不导出 NodeResizer（需 @vue-flow/node-resizer 扩展包），
// 移除未使用的导入以避免 Vite 预构建后模块加载失败。
import { BaseEdge, ConnectionLineType, ConnectionMode, EdgeLabelRenderer, Handle, MarkerType, Position, VueFlow, getBezierPath, useVueFlow } from '@vue-flow/core'
import { Controls } from '@vue-flow/controls'
import api from '@/api'
import FlowCanvasGuideModal from './FlowCanvasGuideModal.vue'
import { resolveFlowLaneNames as resolveLaneNames } from './knowledgeFlowList.js'
import '@vue-flow/core/dist/style.css'
import '@vue-flow/core/dist/theme-default.css'
import '@vue-flow/controls/dist/style.css'
import { t } from '@/i18n'

const props = defineProps({
  flow: { type: Object, default: null },
  // 流程切换/新增/重命名集中在画布左上角的流程名称块：
  // 工作区把流程列表与当前选中流程传进来，切换与新建通过事件回传
  flowOptions: { type: Array, default: () => [] },
  selectedFlowId: { type: [Number, String], default: null },
  knowledgeObjects: { type: Array, default: () => [] },
  projectId: { type: Number, default: 0 },
})

const emit = defineEmits(['open-detail', 'open-object', 'flow-saved', 'ai-complete-flow', 'edit-mode-change', 'switch-flow', 'create-flow', 'delete-flow', 'back-to-list'])

// ── 常量 ────────────────────────────────────────────────
const LANE_HEADER = 46
const LANE_PAD_X = 44
const LANE_PAD_BOTTOM = 42
// 泳道默认宽度（瘦一点）：更接近泳道竖列填流程的习惯，内容超出时按内容撑大
const LANE_MIN_WIDTH = 320
// 泳道默认高度（高一点）：能放下更长的节点链再滚动，内容超出时按内容撑大
const DEFAULT_LANE_HEIGHT = 420
// 泳道内容区默认左边距（布局槽位的起始 x）
const LANE_BASE_X = 150
// 相邻泳道竖列之间的固定间距（泳道竖列自左向右排列、绝不重叠）
const LANE_LANE_GAP = 60

// 参照主流流程图工具：节点宽度随文字自适应（中文按字形宽估算，超长自动折成两行，避免文字显示不全）
const FLOW_NODE_MAX_WIDTH = 340

function flowNodeTextWidth(name = '') {
  return Array.from(String(name)).reduce(
    (sum, ch) => sum + (/[\u2e80-\u9fff\uf900-\ufaff\uff00-\uffef\u3000-\u303f]/.test(ch) ? 14 : 8),
    0,
  )
}

function flowNodeWidth(node = {}) {
  if (node.kind === 'gateway') return 120
  if (node.kind === 'start' || node.kind === 'end') {
    // 开始/结束胶囊按名称宽度自适应，只显示名称，不再空荡
    const natural = 32 + flowNodeTextWidth(node.name)
    return Math.min(FLOW_NODE_MAX_WIDTH, Math.max(96, Math.ceil(natural)))
  }
  const natural = 36 + flowNodeTextWidth(node.name)
  return Math.min(FLOW_NODE_MAX_WIDTH, Math.max(160, Math.ceil(natural)))
}

function flowNodeHeight(node = {}) {
  if (node.kind === 'gateway') return 120
  if (node.kind === 'start' || node.kind === 'end') return 44
  // 名字超出一行容量时节点加高，内部两行折行显示
  const natural = 36 + flowNodeTextWidth(node.name)
  return natural > FLOW_NODE_MAX_WIDTH + 4 ? 84 : 66
}

// 流转说明文字两端留白（标签感知间距）
const EDGE_LABEL_PAD = 12

// 流转说明文字的估算宽度：标签字号小于节点名，按中文 12px/字、其他 6.5px/字估算
function flowEdgeLabelWidth(label = '') {
  return Array.from(String(label || '')).reduce(
    (sum, ch) => sum + (/[\u2e80-\u9fff\uf900-\ufaff\uff00-\uffef\u3000-\u303f]/.test(ch) ? 12 : 6.5),
    0,
  )
}

// 流转标签锚点：标签放在两节点之间的走廊（纵向的上下留白 / 横向的间距）里，
// 不被两端节点压住；走廊放不下时退回连线中点
function flowEdgeLabelAnchor(edge = {}, positioned = new Map()) {
  const source = positioned.get(edge.source)
  const target = positioned.get(edge.target)
  if (!source?.position || !target?.position) return null
  const sx = source.position.x + source.width / 2
  const sy = source.position.y + source.height / 2
  const tx = target.position.x + target.width / 2
  const ty = target.position.y + target.height / 2
  const midX = (sx + tx) / 2
  const midY = (sy + ty) / 2
  const labelWidth = edge.label ? flowEdgeLabelWidth(edge.label) + EDGE_LABEL_PAD : 0
  const labelHeight = 18
  // 垂直走廊：两节点上下之间的行距留白区（整行横向都空着）
  const verticalBand = (() => {
    const top = source.position.y < target.position.y ? source : target
    const bottom = source.position.y < target.position.y ? target : source
    const bandTop = top.position.y + top.height
    const bandBottom = bottom.position.y
    if (bandBottom - bandTop >= labelHeight + 12) {
      const y = Math.min(Math.max(midY, bandTop + labelHeight / 2 + 6), bandBottom - labelHeight / 2 - 6)
      return { x: midX, y }
    }
    return null
  })()
  // 横向走廊：两节点左右之间的间距（宽度要装得下标签）
  const horizontalCorridor = (() => {
    const left = source.position.x < target.position.x ? source : target
    const right = source.position.x < target.position.x ? target : source
    const leftEdge = left.position.x + left.width + 6
    const rightEdge = right.position.x - 6
    if (rightEdge - leftEdge >= labelWidth) {
      const x = Math.min(Math.max(midX, leftEdge + labelWidth / 2), rightEdge - labelWidth / 2)
      return { x, y: midY }
    }
    return null
  })()
  // 纵向为主的流转优先放垂直走廊，其次横向走廊，最后退回连线中点
  if (Math.abs(ty - sy) >= Math.abs(tx - sx) && verticalBand) return verticalBand
  if (horizontalCorridor) return horizontalCorridor
  if (verticalBand) return verticalBand
  return { x: midX, y: midY }
}

const FLOW_NODE_KINDS = {
  activity: { label: t('任务'), tone: 'activity' },
  state: { label: t('状态'), tone: 'state' },
  event: { label: t('事件'), tone: 'event' },
  gateway: { label: t('判断'), tone: 'gateway' },
  start: { label: t('开始'), tone: 'start' },
  end: { label: t('结束'), tone: 'end' },
  participant: { label: t('对象'), tone: 'participant' },
}

const EDGE_KINDS = {
  sequence: { label: t('顺序'), stroke: '#64748b', dashed: false },
  decision: { label: t('判断'), stroke: '#d97706', dashed: false },
  trigger: { label: t('触发'), stroke: '#7c3aed', dashed: true },
}

// 流转连接点（节点四向 Handle）：用户可在流转属性面板中手动切换起点/终点的连接侧，
// 连接点只随用户调整变化，拖动节点时保持不动
const FLOW_HANDLE_OPTIONS = [
  { value: 'top', label: t('上侧') },
  { value: 'right', label: t('右侧') },
  { value: 'bottom', label: t('下侧') },
  { value: 'left', label: t('左侧') },
]

// 泳道布局只有一种：纵向泳道。泳道竖列自左向右排列、绝不重叠，泳道本身不能自由拖动
// （拖动泳道 = 重排顺序）；泳道内的节点可以自由拖动摆放。
// 历史流程保存的 lane_positions._mode（含 'free'）一律忽略，不再有「自由布局」模式。

// 用户可选线条颜色：预置常用色 + 取色器自由选择；未选择时按流转类型默认色显示
const EDGE_COLOR_PALETTE = ['#64748b', '#0ea5e9', '#10b981', '#f59e0b', '#ef4444', '#8b5cf6', '#ec4899', '#334155']

// ── 本地编辑状态 ────────────────────────────────────────
const flowCanvasRef = ref(null)
const isEditing = ref(false)
// 流程画布说明弹框：与本体建模/知识资产的关联、系统用法、重要性与建模方法、实例流程图
const guideOpen = ref(false)
// 查看模式下的流程重命名（只在流程名称块内就地编辑名称，不动画布内容）
const flowNameEditing = ref(false)
const flowNameInputRef = ref(null)
const dirty = ref(false)
const saving = ref(false)
const selectedNodeId = ref('')
const selectedEdgeId = ref('')
const selectedLaneId = ref('')
const localNodes = ref([])
const localEdges = ref([])
const participants = ref([])
// 项目级共享参与者（泳道）：来自后端 flow-participants，跨流程复用、重命名全局传播
const projectParticipants = ref([])
const flowName = ref('')
const flowDescription = ref('')
// 泳道自定义布局：{泳道名: {y?, width?, height?}}，随流程一起保存（lane_positions）。
// - 自定义尺寸（width/height 均有值）的泳道不再按成员节点自动包裹；
// - 空泳道拖动时记录绝对 y，避免回到默认槽位；
// - 有成员且未自定义尺寸的泳道仍按成员坐标包裹。
const laneLayout = ref({})
const undoStack = ref([])
const redoStack = ref([])
const newLaneName = ref('')

const { viewport, fitView, updateNode: updateFlowGraphNode } = useVueFlow()

// 适配视图：左侧留出常驻工具条、顶部留出工具栏的位置
const FLOW_FIT_VIEW = { padding: { top: 70, right: 60, bottom: 60, left: 180 } }

// ── 归一化 ──────────────────────────────────────────────
function normalizeFlowKind(value = '') {
  const kind = String(value || '').trim().toLowerCase()
  return FLOW_NODE_KINDS[kind] ? kind : 'activity'
}

// 归一化泳道自定义布局：条目形如 {泳道名: {y?, width?, height?}}，只保留有限数值字段
function normalizeLanePositions(value = {}) {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return {}
  const result = {}
  for (const [name, entry] of Object.entries(value)) {
    if (!name) continue
    if (typeof entry !== 'object' || entry === null || Array.isArray(entry)) continue
    const normalized = {}
    for (const key of ['x', 'y', 'width', 'height']) {
      if (Number.isFinite(Number(entry[key]))) normalized[key] = Number(entry[key])
    }
    if (Object.keys(normalized).length) result[String(name)] = normalized
  }
  return result
}

// 泳道是否拥有用户自定义尺寸（宽高同时存在才视为自定义，避免半截数据误判）
function isCustomLaneSize(entry = {}) {
  return Number.isFinite(Number(entry?.width)) && Number(entry.width) > 0
    && Number.isFinite(Number(entry?.height)) && Number(entry.height) > 0
}

function normalizeFlowNodes(flow = {}) {
  const raw = Array.isArray(flow?.nodes) ? flow.nodes : []
  const seen = new Set()
  return raw.map((node, index) => {
    const base = typeof node === 'string' ? { name: node } : { ...node }
    const rawId = String(base.id || base.node_id || base.key || `step_${index + 1}`)
    let id = rawId
    let suffix = 2
    while (seen.has(id)) id = `${rawId}_${suffix++}`
    seen.add(id)
    // 用户拖放标记随节点归一化保留（_user_placed 为本口径，placed 为并发会话同义标记）；
    // 加载时只保留用户摆放节点的坐标，其余（AI/历史/算法补位）坐标一律丢弃，
    // 由确定性布局重新补位——避免散乱坐标把泳道撑宽
    const userPlaced = Boolean(base._user_placed || base.placed)
    return {
      id,
      name: String(base.name || base.action || base.label || base.title || base.step_name || base.step || t('节点{0}', [index + 1])).trim(),
      kind: normalizeFlowKind(base.kind || base.node_type || base.type || base.role),
      actor: String(base.actor || base.owner || '').trim(),
      description: String(base.description || base.definition || '').trim(),
      position: userPlaced
        && base.position
        && Number.isFinite(Number(base.position?.x))
        && Number.isFinite(Number(base.position?.y))
        ? { x: Number(base.position.x), y: Number(base.position.y) }
        : null,
      _user_placed: userPlaced,
      placed: userPlaced,
    }
  })
}

// 历史/AI 提取流转的 type 别名归一化到画布三类（branch/condition → decision 等）
const EDGE_TYPE_ALIASES = {
  branch: 'decision',
  condition: 'decision',
  judge: 'decision',
  event: 'trigger',
  message: 'trigger',
  flow: 'sequence',
  default: 'sequence',
}

// 合法的线条颜色：仅接受 hex（3/6/8 位），其余回退类型默认色
function sanitizeEdgeColor(value = '') {
  const text = String(value || '').trim()
  return /^#([0-9a-fA-F]{3}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})$/.test(text) ? text : ''
}

function normalizeFlowEdges(flow = {}, nodes = []) {
  const raw = Array.isArray(flow?.edges) ? flow.edges : []
  const nodeIds = new Set(nodes.map(node => node.id))
  // 历史数据端点可能填节点名称（from/to），按名称回退解析到节点 id
  const nameToId = new Map(nodes.map(node => [String(node.name).trim(), node.id]))
  const resolveEndpoint = value => {
    const text = String(value || '').trim()
    if (!text) return ''
    return nodeIds.has(text) ? text : (nameToId.get(text) || text)
  }
  const syntheticSeen = new Set()
  const edges = raw.map((edge, index) => {
    const rawType = String(edge.type || edge.edge_type || 'sequence').toLowerCase()
    return {
      id: String(edge.id || `edge_${index + 1}`),
      source: resolveEndpoint(edge.source || edge.from || edge.source_id || ''),
      target: resolveEndpoint(edge.target || edge.to || edge.target_id || ''),
      label: String(edge.label || edge.name || edge.condition || edge.action || '').trim(),
      type: EDGE_TYPE_ALIASES[rawType] || (EDGE_KINDS[rawType] ? rawType : 'sequence'),
      // 用户自定义线条颜色（AI 提取时如附带颜色同样生效）
      color: sanitizeEdgeColor(edge.color || edge.stroke) || undefined,
      synthetic: false,
      // 四向连线方向（旧数据可能没有，渲染时按节点位置推导）
      sourceHandle: String(edge.sourceHandle || edge.source_handle || '').trim() || undefined,
      targetHandle: String(edge.targetHandle || edge.target_handle || '').trim() || undefined,
    }
  }).filter(edge => nodeIds.has(edge.source) && nodeIds.has(edge.target))
  // 旧数据没有显式流转时，按泳道内节点顺序补 sequence 流转，保证图形可读
  if (!edges.length && nodes.length > 1) {
    const laneNames = resolveLaneNames(nodes, [])
    for (const lane of laneNames) {
      const chain = laneChain(nodes.filter(node => (node.actor || (laneNames.length ? '未归属' : '')) === lane), [])
      for (let index = 0; index < chain.length - 1; index++) {
        const pairKey = `${chain[index].id}->${chain[index + 1].id}`
        if (syntheticSeen.has(pairKey)) continue
        syntheticSeen.add(pairKey)
        edges.push({ id: `edge-seq-${index + 1}`, source: chain[index].id, target: chain[index + 1].id, label: '', type: 'sequence', synthetic: true })
      }
    }
  }
  const deduped = []
  const seenPairs = new Set()
  for (const edge of edges) {
    const pairKey = `${edge.source}->${edge.target}`
    if (seenPairs.has(pairKey)) continue
    seenPairs.add(pairKey)
    deduped.push(edge)
  }
  return deduped
}

function resetFromFlow() {
  const flow = props.flow || {}
  const wasEditing = isEditing.value
  localNodes.value = normalizeFlowNodes(flow)
  localEdges.value = normalizeFlowEdges(flow, localNodes.value)
  participants.value = Array.isArray(flow.participants) ? [...flow.participants] : []
  laneLayout.value = normalizeLanePositions(flow.lane_positions)
  // 切换流程后清空上一流程的泳道列盒缓存，避免跨流程误用偏移
  previousLaneBoxes.clear()
  flowName.value = flow.name || flow.flow_name || '未命名流程'
  flowDescription.value = flow.description || ''
  isEditing.value = false
  dirty.value = false
  selectedNodeId.value = ''
  selectedEdgeId.value = ''
  selectedLaneId.value = ''
  undoStack.value = []
  redoStack.value = []
  // 切换流程等导致编辑态被重置时，同步通知外层恢复侧边栏（避免画布已退出编辑而侧栏仍收起）
  if (wasEditing) emit('edit-mode-change', false)
}

// 流程载荷更新（刷新/AI 修改）时，未处于编辑态就重新同步本地画布状态。
// 编辑态下不重置画布：修改已自动保存，本地状态即为最新；外部/AI 修改由保存时的
// 覆盖确认（见 saveFlow）与退出编辑后的下一次刷新接管。
// 上一次布局的泳道列盒（name → {x, width}）：泳道拖动重排后，
// 用户摆放的节点跟随泳道移动、保持相对泳道的横向偏移不变。
// 注意：resetFromFlow 会清空它，而下面的 immediate watcher 在组件初始化时就会触发，
// 因此该声明必须放在 watcher 之前（否则 TDZ：const 在初始化前被访问）。
const previousLaneBoxes = new Map()

watch(() => props.flow, (flow) => {
  if (!flow?.id) {
    resetFromFlow()
    return
  }
  if (isEditing.value) return
  resetFromFlow()
  // 等图节点就绪后再适配视图（fitView 需要节点已注册）
  nextTick(() => {
    setTimeout(() => {
      try {
        fitView(FLOW_FIT_VIEW)
      } catch {
        // 画布尚未就绪时忽略
      }
    }, 150)
  })
}, { immediate: true })

function handlePaneReady() {
  try {
    fitView(FLOW_FIT_VIEW)
  } catch {
    // 画布尚未就绪时忽略
  }
}

// 进入编辑时记录服务端最近更新时间；保存时若已变化则先确认覆盖
const editingStartedUpdatedAt = ref(null)
let justSavedFlow = false

// ── 图内就地编辑（参照主流流程图工具：双击改名、双击边标签、空白处双击加节点）──
const editingLabelNodeId = ref('')
const editingLabelValue = ref('')
const flowNodeLabelInputRef = ref(null)
const flowEdgeLabelInputRef = ref(null)
const flowLaneNameInputRef = ref(null)
const editingEdgeId = ref('')
const editingEdgeLabelValue = ref('')
const editingLaneName = ref('')
const editingLaneValue = ref('')

// ── 画布右键菜单与泳道快捷添加（类似本体建模画布的工具常驻交互）──
const contextMenu = ref({ open: false, x: 0, y: 0, kind: '', nodeId: '', edgeId: '', laneName: '' })
const showLaneAdder = ref(false)
const laneDragStart = new Map()
// ── 拖拽对齐辅助线（Figma / draw.io 风格）──────────────────
// 拖动节点时与其它节点/泳道的边缘（left/right/top/bottom）与中心（centerX/centerY）对齐，
// 命中阈值内显示对齐线（屏幕像素阈值，缩放无关），松手时按最近对齐线吸附；等距时显示间距徽标
const ALIGN_THRESHOLD_PX = 6
const alignGuides = ref({ vertical: [], horizontal: [], spacing: [] })

function clearAlignGuides() {
  alignGuides.value = { vertical: [], horizontal: [], spacing: [] }
}

// 节点类型 → 图例形状（添加面板按钮直接显示真实图形，图例与添加二合一）
const LEGEND_SHAPE_BY_KIND = {
  activity: 'legend-shape--activity',
  state: 'legend-shape--state',
  event: 'legend-shape--event',
  gateway: 'legend-shape--gateway',
  start: 'legend-shape--startend',
  end: 'legend-shape--startend',
  participant: 'legend-shape--participant',
}
function flowNodeLegendShape(kind = '') {
  return LEGEND_SHAPE_BY_KIND[String(kind || '').toLowerCase()] || 'legend-shape--activity'
}

function closeContextMenu() {
  contextMenu.value = { open: false, x: 0, y: 0, kind: '', nodeId: '', edgeId: '', laneName: '' }
}

function onNodeContextMenu({ event, node }) {
  if (!isEditing.value) return
  event.preventDefault()
  if (String(node.id).startsWith('lane-')) {
    contextMenu.value = { open: true, x: event.clientX, y: event.clientY, kind: 'lane', laneName: node.data?.name || '' }
    return
  }
  contextMenu.value = { open: true, x: event.clientX, y: event.clientY, kind: 'node', nodeId: node.id }
}

function onEdgeContextMenu({ event, edge }) {
  if (!isEditing.value) return
  event.preventDefault()
  contextMenu.value = { open: true, x: event.clientX, y: event.clientY, kind: 'edge', edgeId: edge.id }
}

function onPaneContextMenu({ event }) {
  if (!isEditing.value) return
  event.preventDefault()
  contextMenu.value = { open: true, x: event.clientX, y: event.clientY, kind: 'pane' }
}

function runContextAction(key) {
  const menu = contextMenu.value
  closeContextMenu()
  if (key === 'delete-node') {
    selectedNodeId.value = menu.nodeId
    removeSelectedNode()
    return
  }
  if (key === 'delete-edge') {
    selectedEdgeId.value = menu.edgeId
    removeSelectedEdge()
    return
  }
  if (key === 'delete-lane') {
    removeLane(menu.laneName)
    return
  }
  if (key === 'rename-lane') {
    startLaneLabelEdit(menu.laneName)
    return
  }
  if (key === 'add-lane') {
    showLaneAdder.value = !showLaneAdder.value
    return
  }
  if (['activity', 'state', 'event', 'gateway', 'start', 'end'].includes(key)) {
    addNode(key, { x: menu.x, y: menu.y })
  }
}

function startLaneLabelEdit(name = '') {
  if (!isEditing.value || !name || name === '未归属') return
  editingLaneName.value = name
  editingLaneValue.value = name
  // 显式聚焦泳道名输入框，双击后可直接输入
  nextTick(() => {
    flowLaneNameInputRef.value?.focus?.()
    flowLaneNameInputRef.value?.select?.()
  })
}

function commitLaneLabel() {
  const name = editingLaneName.value
  const next = editingLaneValue.value.trim()
  if (name && next && next !== name) renameLane(name, next)
  editingLaneName.value = ''
}

function cancelLaneLabel() {
  editingLaneName.value = ''
}

function startNodeLabelEdit(node = {}) {
  if (!isEditing.value) return
  pushUndo()
  selectedNodeId.value = node.id
  selectedEdgeId.value = ''
  editingLabelNodeId.value = node.id
  editingLabelValue.value = node.name || ''
  // 动态插入的输入框 autofocus 属性不可靠：显式聚焦并全选，保证双击后可直接输入
  nextTick(() => {
    flowNodeLabelInputRef.value?.focus?.()
    flowNodeLabelInputRef.value?.select?.()
  })
}

function commitNodeLabel() {
  const node = localNodes.value.find(item => item.id === editingLabelNodeId.value)
  if (node) {
    const next = editingLabelValue.value.trim()
    if (next && next !== node.name) {
      node.name = next
      dirty.value = true
    }
  }
  editingLabelNodeId.value = ''
}

function cancelNodeLabel() {
  editingLabelNodeId.value = ''
}

// 点击流转标签即选中该流转（线条本身只有 3px 热区不易点中，
// 标签是更大的目标，选中后可在右侧面板改名/改类型/切换连接点）
function selectEdgeByClick(edge = {}) {
  if (!isEditing.value) return
  if (!edge?.id) return
  selectedEdgeId.value = edge.id
  selectedNodeId.value = ''
  selectedLaneId.value = ''
}

function startEdgeLabelEdit(edge = {}) {
  if (!isEditing.value) return
  pushUndo()
  selectedEdgeId.value = edge.id
  selectedNodeId.value = ''
  editingEdgeId.value = edge.id
  editingEdgeLabelValue.value = edge.label || ''
  // 显式聚焦流转标签输入框，双击后可直接输入
  nextTick(() => {
    flowEdgeLabelInputRef.value?.focus?.()
    flowEdgeLabelInputRef.value?.select?.()
  })
}

function commitEdgeLabel() {
  const edge = localEdges.value.find(item => item.id === editingEdgeId.value)
  if (edge) {
    edge.label = editingEdgeLabelValue.value.trim()
    dirty.value = true
  }
  editingEdgeId.value = ''
}

function cancelEdgeLabel() {
  editingEdgeId.value = ''
}

function onCanvasDoubleClick(event) {
  if (!isEditing.value) return
  if (event.target.closest('.vue-flow__node') || event.target.closest('.vue-flow__edge')) return
  const vp = viewport.value || { x: 0, y: 0, zoom: 1 }
  const zoom = Number(vp.zoom) || 1
  const rect = flowCanvasRef.value?.getBoundingClientRect?.()
  if (!rect) return
  const screenX = event.clientX - rect.left
  const screenY = event.clientY - rect.top
  pushUndo()
  const id = `node-${Date.now()}`
  localNodes.value.push({
    id,
    name: '任务节点',
    kind: 'activity',
    actor: '',
    description: '',
    position: {
      x: Math.round((screenX - Number(vp.x || 0)) / zoom - 60),
      y: Math.round((screenY - Number(vp.y || 0)) / zoom - 33),
    },
    // 双击画布 = 在指定位置摆放：坐标随流程保存
    _user_placed: true,
    placed: true,
  })
  selectedNodeId.value = id
  selectedEdgeId.value = ''
  dirty.value = true
}

// ── 泳道与布局 ──────────────────────────────────────────
const laneNames = computed(() => {
  const names = resolveLaneNames(localNodes.value, participants.value)
  // 未指定参与者的业务节点进入「未归属」泳道；start/end 归属其连线节点的泳道，不单独生成泳道
  if (localNodes.value.some(node => node.kind !== 'start' && node.kind !== 'end' && !node.actor) && !names.includes('未归属')) names.push('未归属')
  return names
})

// start/end 归属泳道：start 归属其下游第一个业务节点所在泳道，end 归属其上游最后一个业务节点所在泳道。
// 开始/结束是流程边界，但按 BPMN 惯例起止事件属于泳道（发起方/完成方泳道），落在泳道内更符合人类阅读习惯，
// 不再漂浮在泳道网格外侧。
function boundaryLaneOf(node, nodes, edges, names) {
  let connectedId = null
  if (node.kind === 'start') {
    connectedId = (edges.find(edge => edge.source === node.id) || {}).target
  } else if (node.kind === 'end') {
    connectedId = (edges.find(edge => edge.target === node.id) || {}).source
  }
  if (connectedId) {
    const connected = nodes.find(item => item.id === connectedId)
    if (connected) {
      if (connected.actor) return connected.actor
      if (names.includes('未归属')) return t('未归属')
    }
  }
  // 兜底：没有连线依据时归属第一条泳道，避免开始/结束游离在泳道外
  return names[0] || t('未归属')
}

function laneOf(node) {
  if (node.kind === 'start' || node.kind === 'end') {
    return boundaryLaneOf(node, localNodes.value, localEdges.value, laneNames.value)
  }
  if (node.actor) return node.actor
  return laneNames.value.length ? t('未归属') : ''
}

function laneChain(nodes = [], edges = []) {
  const ids = new Set(nodes.map(node => node.id))
  const indegree = new Map(nodes.map(node => [node.id, 0]))
  const adjacency = new Map(nodes.map(node => [node.id, []]))
  edges.forEach(edge => {
    if (!ids.has(edge.source) || !ids.has(edge.target) || edge.source === edge.target) return
    adjacency.get(edge.source).push(edge.target)
    indegree.set(edge.target, indegree.get(edge.target) + 1)
  })
  const order = []
  const visited = new Set()
  const queue = nodes.filter(node => !indegree.get(node.id)).map(node => node.id)
  while (queue.length) {
    const id = queue.shift()
    if (visited.has(id)) continue
    visited.add(id)
    order.push(id)
    adjacency.get(id).forEach(next => {
      indegree.set(next, indegree.get(next) - 1)
      if (!indegree.get(next)) queue.push(next)
    })
  }
  nodes.forEach(node => {
    if (!visited.has(node.id)) order.push(node.id)
  })
  return order.map(id => nodes.find(node => node.id === id)).filter(Boolean)
}

// 分层排布常量：无坐标节点按「拓扑层」分行（同层同 y、行内 x 递增），
// 分支/汇聚自然成行，避免 AI 提取的大流程被排成单条长链或叠在一起
// 行距为流转说明文字留出可读空间（单行文字约 16px 高，48px 行距不挤压）
const FLOW_ROW_GAP = 48

// 最长路分层（Kahn 拓扑 + 松弛）：每条流转都从浅层指向深层，行列排布后连线不回折
function computeFlowLayers(nodes = [], edges = []) {
  const ids = new Set(nodes.map(node => node.id))
  const indegree = new Map(nodes.map(node => [node.id, 0]))
  const adjacency = new Map(nodes.map(node => [node.id, []]))
  edges.forEach(edge => {
    if (!ids.has(edge.source) || !ids.has(edge.target) || edge.source === edge.target) return
    adjacency.get(edge.source).push(edge.target)
    indegree.set(edge.target, indegree.get(edge.target) + 1)
  })
  const pending = new Map()
  const layer = new Map()
  const queue = nodes.filter(node => !indegree.get(node.id)).map(node => node.id)
  queue.forEach(id => pending.set(id, 0))
  const visited = new Set()
  while (queue.length) {
    const id = queue.shift()
    if (visited.has(id)) continue
    visited.add(id)
    const current = pending.get(id) ?? 0
    layer.set(id, current)
    adjacency.get(id).forEach(next => {
      pending.set(next, Math.max(pending.get(next) ?? 0, current + 1))
      indegree.set(next, indegree.get(next) - 1)
      if (!indegree.get(next)) queue.push(next)
    })
  }
  nodes.forEach(node => {
    if (!layer.has(node.id)) layer.set(node.id, 0)
  })
  return layer
}

// 泳道盒子尺寸（自动布局）：默认宽度/高度兜底，内容超出时按内容撑大；
// 用户自定义缩放过的泳道保持保存的尺寸
function laneGridSize(plan = {}, saved = {}) {
  if (isCustomLaneSize(saved)) {
    return {
      width: Math.max(220, Number(saved.width)),
      height: Math.max(120, Number(saved.height)),
    }
  }
  return {
    width: Math.max(LANE_MIN_WIDTH, plan.contentCross + LANE_PAD_X * 2),
    height: Math.max(DEFAULT_LANE_HEIGHT, plan.contentDepth + LANE_HEADER + LANE_PAD_BOTTOM),
  }
}

// 纵向泳道（唯一布局）：每条泳道占一列，泳道竖列自左向右按各自宽度顺序排列、绝不重叠。
// 泳道本身不能自由拖动（拖动 = 重排顺序），泳道内的节点可以自由拖动摆放：
// - 用户拖放过的节点（_user_placed）保留坐标（松手时已收敛到本泳道列内），泳道按实际占用撑大；
// - 其余节点按拓扑层自上而下堆叠在列内，堆叠起点越过已摆放节点，绝不互相重叠。
function layoutLanesVerticalGrid(lanes = [], laneNodesByName = new Map(), layers = new Map(), edges = [], lanePositions = {}) {
  const gridTop = 110
  const gridLeft = LANE_BASE_X - LANE_PAD_X
  // 每条泳道先按内容估宽：已摆放节点的相对跨度与堆叠节点宽度取并集（默认宽度兜底）
  const plans = lanes.map(lane => {
    const laneNodes = laneNodesByName.get(lane.name) || []
    const positioned = laneNodes.filter(node => node.position)
    const rest = laneNodes.filter(node => !node.position)
    // 节点按拓扑层排序（同层保持原顺序），一条泳道一列从上到下堆叠；
    // 开始/结束是流程边界：开始永远在泳道最上、结束永远在泳道最下，其余按拓扑层
    const ordered = [...rest].sort((a, b) => {
      const aRank = a.kind === 'start' ? Number.NEGATIVE_INFINITY : (a.kind === 'end' ? Number.POSITIVE_INFINITY : (layers.get(a.id) ?? 0))
      const bRank = b.kind === 'start' ? Number.NEGATIVE_INFINITY : (b.kind === 'end' ? Number.POSITIVE_INFINITY : (layers.get(b.id) ?? 0))
      return aRank - bRank
    })
    const stackedCross = ordered.reduce((max, node) => Math.max(max, flowNodeWidth(node)), 0)
    const stackedDepth = ordered.reduce((sum, node) => sum + flowNodeHeight(node) + FLOW_ROW_GAP, ordered.length ? -FLOW_ROW_GAP : 0)
    // 已摆放节点相对泳道左缘/头部的占用（松手时已收敛在列内，这里按相对跨度估算）
    let placedCross = 0
    let placedDepth = 0
    for (const node of positioned) {
      placedCross = Math.max(placedCross, flowNodeWidth(node))
      placedDepth = Math.max(placedDepth, node.position.y + flowNodeHeight(node) - (gridTop + LANE_HEADER))
    }
    return {
      lane,
      positioned,
      ordered,
      contentCross: Math.max(stackedCross, placedCross),
      contentDepth: Math.max(stackedDepth, placedDepth),
    }
  })
  let cursorX = gridLeft
  plans.forEach(plan => {
    const lane = plan.lane
    const saved = lanePositions[lane.name] || {}
    const size = laneGridSize(plan, saved)
    const box = {
      x: cursorX,
      y: gridTop,
      width: size.width,
      height: size.height,
    }
    lane.gridBox = box
    const customSized = isCustomLaneSize(saved)
    // 1) 已摆放节点：坐标收敛到本泳道列内（拖放时已收敛，这里兜底旧数据）。
    // 自动尺寸泳道按实际占用撑大（被撑大的泳道就按撑大的来）；自定义尺寸泳道保持尺寸，节点收敛在盒内
    for (const node of plan.positioned) {
      const nodeW = flowNodeWidth(node)
      const nodeH = flowNodeHeight(node)
      const minY = box.y + LANE_HEADER
      const maxY = Math.max(minY, box.y + box.height - nodeH)
      const userPlaced = Boolean(node._user_placed || node.placed)
      let x = node.position.x
      if (!userPlaced) {
        // 自动堆叠坐标：每次布局都在泳道内重新水平居中——泳道重排/宽度变化后，节点相对泳道的位置保持不变
        x = box.x + Math.max(LANE_PAD_X, Math.round((box.width - nodeW) / 2))
      } else {
        // 用户摆放：泳道列移动（拖动重排）时保持相对泳道的横向偏移不变；
        // 横向只约束左边界（列左锚定）：自动尺寸泳道允许节点越出右边界，泳道随之拓宽
        const prev = previousLaneBoxes.get(lane.name)
        const relativeX = prev ? node.position.x - prev.x : null
        const minX = box.x + LANE_PAD_X
        let nextX = relativeX == null ? node.position.x : box.x + relativeX
        nextX = Math.max(nextX, minX)
        if (customSized) {
          const maxX = Math.max(minX, box.x + box.width - LANE_PAD_X - nodeW)
          nextX = Math.min(nextX, maxX)
        }
        x = nextX
      }
      node.position = {
        x,
        y: customSized
          ? Math.min(Math.max(node.position.y, minY), maxY)
          : Math.max(node.position.y, minY),
      }
      if (!customSized) {
        const overX = node.position.x + nodeW + LANE_PAD_X - (box.x + box.width)
        const overY = node.position.y + nodeH + LANE_PAD_BOTTOM - (box.y + box.height)
        if (overX > 0) box.width += overX
        if (overY > 0) box.height += overY
      }
    }
    // 2) 未摆放节点：按拓扑层在列内自上而下堆叠，起点越过已摆放节点最低点（不重叠）。
    // 泳道内水平平衡：堆叠节点在泳道内水平居中（左右留白对称），一列居中、多列同理按各自宽度居中
    let slotY = box.y + LANE_HEADER
    if (plan.positioned.length) {
      const positionedBottom = Math.max(...plan.positioned.map(node => node.position.y + flowNodeHeight(node)))
      slotY = Math.max(slotY, positionedBottom + FLOW_ROW_GAP)
    }
    for (const node of plan.ordered) {
      const centeredX = box.x + Math.max(LANE_PAD_X, Math.round((box.width - flowNodeWidth(node)) / 2))
      node.position = { x: centeredX, y: slotY }
      slotY += flowNodeHeight(node) + FLOW_ROW_GAP
    }
    // 列盒定稿后再推进下一个泳道列：被内容拓宽的泳道会把后续泳道整体右移，绝不重叠
    cursorX += box.width + LANE_LANE_GAP
  })
  // 记录本次泳道列盒，供下一次布局在泳道重排后保持节点相对泳道的横向偏移
  for (const lane of lanes) {
    previousLaneBoxes.set(lane.name, { x: lane.gridBox.x, width: lane.gridBox.width })
  }
}

function computeFlowLayout(nodes = [], edges = [], participantsList = [], lanePositions = {}) {
  const businessNodes = nodes.filter(node => node.kind !== 'start' && node.kind !== 'end')
  const resolvedNames = resolveLaneNames(businessNodes, participantsList)
  const names = resolvedNames.length ? [...resolvedNames] : ['未归属']
  // 未指定参与者的业务节点进入「未归属」泳道
  if (businessNodes.some(node => !node.actor) && !names.includes('未归属')) names.push('未归属')
  // 节点「自己动自己」：已有坐标的节点（用户拖放过、或算法在上一次布局补位过）一律保持，
  // 只有完全没有坐标的新节点才由算法按拓扑层补位——拖动一个节点绝不牵连其它节点；
  // 历史/AI 散乱坐标在加载归一化时已丢弃（仅保留用户摆放标记的坐标），不会把泳道撑宽
  const resolved = nodes.map(node => ({
    ...node,
    position: node.position ? { ...node.position } : null,
  }))
  const lanes = names.map((name, index) => ({
    name,
    index,
  }))
  const laneNodesByName = new Map(names.map(name => [name, resolved.filter(node => {
    if (node.kind === 'start' || node.kind === 'end') return boundaryLaneOf(node, nodes, edges, names) === name
    if (node.actor) return node.actor === name
    return name === '未归属'
  })]))
  const unpositioned = resolved.filter(node => !node.position)
  const layers = computeFlowLayers(unpositioned, edges)
  layoutLanesVerticalGrid(lanes, laneNodesByName, layers, edges, lanePositions)
  return {
    nodes: resolved,
    lanes: lanes.map(lane => {
      const box = lane.gridBox
      return {
        name: lane.name,
        index: lane.index,
        position: { x: box.x, y: box.y },
        width: box.width,
        height: box.height,
      }
    }),
  }
}

const layoutResult = computed(() => computeFlowLayout(localNodes.value, localEdges.value, participants.value, { ...laneLayout.value, _mode: 'vertical' }))

// 布局结果回写（仅内存）：
// 1) 算法补位出来的坐标写回本地节点（不标记用户摆放），后续布局保持这些坐标——
//    拖动一个节点时其它节点位置不动，绝不“牵连”；
// 2) 无连接点记录的历史流转按当前布局推导一次并物化写回，
//    之后拖动节点线条只跟随节点走，不再自动动态切换连接侧（只有用户手动调整才变化）
watch(layoutResult, result => {
  const byId = new Map(result.nodes.map(node => [node.id, node]))
  for (const node of localNodes.value) {
    if (node._user_placed || node.placed) continue
    const computed = byId.get(node.id)
    if (!computed?.position) continue
    if (!node.position || node.position.x !== computed.position.x || node.position.y !== computed.position.y) {
      node.position = { ...computed.position }
    }
  }
  const positioned = new Map(result.nodes.map(node => [
    node.id,
    { position: node.position, width: flowNodeWidth(node), height: flowNodeHeight(node) },
  ]))
  for (const edge of localEdges.value) {
    if (edge.sourceHandle && edge.targetHandle) continue
    const derived = resolveEdgeHandles(edge, positioned)
    if (derived.sourceHandle && derived.targetHandle) {
      edge.sourceHandle = derived.sourceHandle
      edge.targetHandle = derived.targetHandle
      // 编辑态下才标脏触发自动保存；查看态只物化到内存，进入编辑后的任何保存都会带上
      if (isEditing.value) dirty.value = true
    }
  }
}, { immediate: true })

// ── Vue Flow 模型 ───────────────────────────────────────
// 层级：泳道(0) < 流转边(1) < 流程节点(2)，保证泳道内的连线可见且节点盖在连线上方
const vfNodes = computed(() => {
  const positioned = new Map(layoutResult.value.nodes.map(node => [node.id, node.position]))
  const flowNodes = localNodes.value.map(node => ({
    id: node.id,
    type: 'flow-node',
    position: positioned.get(node.id) || { x: 150, y: 110 },
    zIndex: 2,
    draggable: isEditing.value,
    selectable: isEditing.value,
    connectable: isEditing.value,
    sourcePosition: Position.Right,
    targetPosition: Position.Left,
    width: flowNodeWidth(node),
    height: flowNodeHeight(node),
    data: {
      node,
      kindLabel: FLOW_NODE_KINDS[node.kind]?.label || t('任务'),
      kindTone: FLOW_NODE_KINDS[node.kind]?.tone || 'activity',
      selected: selectedNodeId.value === node.id,
      laneName: laneOf(node),
      editingLabel: editingLabelNodeId.value === node.id,
    },
  }))
  const laneNodes = layoutResult.value.lanes.map(lane => {
    const laneId = `lane-${normalizeLaneId(lane.name)}`
    return {
      id: laneId,
      type: 'flow-lane',
      position: lane.position,
      zIndex: 0,
      draggable: isEditing.value,
      selectable: isEditing.value,
      connectable: false,
      width: lane.width,
      height: lane.height,
      data: {
        name: lane.name,
        isUnassigned: lane.name === '未归属',
        width: lane.width,
        height: lane.height,
        // 泳道选中态：点击选中、拖动保持，画布上给出高亮样式
        selected: selectedLaneId.value === laneId,
      },
    }
  })
  return [...laneNodes, ...flowNodes]
})

const vfEdges = computed(() => {
  // 供旧数据推导连线端点的节点位置索引（含宽度，计算中心点）
  const positioned = new Map(layoutResult.value.nodes.map(node => [
    node.id,
    { position: node.position, width: flowNodeWidth(node), height: flowNodeHeight(node) },
  ]))
  return localEdges.value.map(edge => {
    const meta = EDGE_KINDS[edge.type] || EDGE_KINDS.sequence
    // 线条颜色：用户自定义色 > 类型默认色（AI 提取附带颜色同样生效）
    const stroke = edge.color || meta.stroke
    return {
      id: edge.id,
      source: edge.source,
      target: edge.target,
      ...resolveEdgeHandles(edge, positioned),
      type: 'flow-edge',
      zIndex: 1,
      // 收窄流转的隐形点击热区（默认 20px 会在画布缩放后横穿节点文字，
      // 吞掉节点的双击命名与点击选中）；流转仍可通过标签与可见线条选中
      interactionWidth: 3,
      animated: edge.type === 'trigger',
      // 方向箭头：所有流转都从起点指向终点，箭头颜色随线条颜色
      markerEnd: { type: MarkerType.ArrowClosed, color: stroke, width: 14, height: 14 },
      data: {
        edge,
        selected: selectedEdgeId.value === edge.id,
        stroke,
        dashed: meta.dashed,
        synthetic: edge.synthetic,
        // 标签锚点：放在两节点之间的走廊里，避免说明文字压住节点
        labelAnchor: flowEdgeLabelAnchor(edge, positioned),
      },
    }
  })
})

// 连线端点选择：优先使用连线创建时记录的连接点；旧数据没有记录时按两节点中心相对位置推导，
// 保证左右/上下/斜向布局都能从最合适的一侧进出。
function resolveEdgeHandles(edge = {}, positioned = new Map()) {
  const sourceHandle = String(edge.sourceHandle || '').trim()
  const targetHandle = String(edge.targetHandle || '').trim()
  if (sourceHandle && targetHandle) {
    return { sourceHandle, targetHandle }
  }
  const source = positioned.get(edge.source)
  const target = positioned.get(edge.target)
  if (!source?.position || !target?.position) {
    return sourceHandle || targetHandle
      ? {
          sourceHandle: sourceHandle || undefined,
          targetHandle: targetHandle || undefined,
        }
      : {}
  }
  const sourceCenter = {
    x: source.position.x + source.width / 2,
    y: source.position.y + source.height / 2,
  }
  const targetCenter = {
    x: target.position.x + target.width / 2,
    y: target.position.y + target.height / 2,
  }
  const dx = targetCenter.x - sourceCenter.x
  const dy = targetCenter.y - sourceCenter.y
  if (Math.abs(dx) >= Math.abs(dy)) {
    // 水平主导：起点从左右侧出，终点从对侧进
    return dx >= 0
      ? { sourceHandle: 'right', targetHandle: 'left' }
      : { sourceHandle: 'left', targetHandle: 'right' }
  }
  // 垂直主导：起点从上/下侧出，终点从对侧进
  return dy >= 0
    ? { sourceHandle: 'bottom', targetHandle: 'top' }
    : { sourceHandle: 'top', targetHandle: 'bottom' }
}

function normalizeLaneId(name = '') {
  return String(name || 'unassigned').replace(/[^\w\u4e00-\u9fa5]/g, '_').slice(0, 60) || 'unassigned'
}

function edgeBezierGeometry(edgeProps = {}) {
  return getBezierPath({
    sourceX: edgeProps.sourceX,
    sourceY: edgeProps.sourceY,
    sourcePosition: edgeProps.sourcePosition,
    targetX: edgeProps.targetX,
    targetY: edgeProps.targetY,
    targetPosition: edgeProps.targetPosition,
  })
}

function edgeBezierPath(edgeProps = {}) {
  return edgeBezierGeometry(edgeProps)[0]
}

function edgeVisualStyle(data = {}) {
  return {
    stroke: data.selected ? '#6366f1' : (data.stroke || '#64748b'),
    strokeWidth: data.selected ? 3 : 2,
    strokeDasharray: data.dashed ? '6 4' : undefined,
    opacity: data.synthetic ? 0.55 : 1,
  }
}

function edgeLabelStyle(edgeProps = {}) {
  const anchor = edgeProps.data?.labelAnchor
  const [, labelX, labelY] = anchor
    ? [null, anchor.x, anchor.y]
    : edgeBezierGeometry(edgeProps)
  return {
    transform: `translate(-50%, -50%) translate(${labelX}px, ${labelY}px)`,
    pointerEvents: isEditing.value ? 'all' : 'none',
  }
}

// ── 撤销/重做 ───────────────────────────────────────────
function pushUndo() {
  undoStack.value.push(JSON.parse(JSON.stringify({
    nodes: localNodes.value,
    edges: localEdges.value,
    participants: participants.value,
    laneLayout: laneLayout.value,
    flowName: flowName.value,
    flowDescription: flowDescription.value,
  })))
  if (undoStack.value.length > 60) undoStack.value.shift()
  redoStack.value = []
}

function restoreSnapshot(snapshot) {
  localNodes.value = snapshot.nodes
  localEdges.value = snapshot.edges
  participants.value = snapshot.participants
  laneLayout.value = normalizeLanePositions(snapshot.laneLayout)
  flowName.value = snapshot.flowName
  flowDescription.value = snapshot.flowDescription
  dirty.value = true
}

function undo() {
  const snapshot = undoStack.value.pop()
  if (!snapshot) return
  redoStack.value.push(JSON.parse(JSON.stringify({
    nodes: localNodes.value,
    edges: localEdges.value,
    participants: participants.value,
    laneLayout: laneLayout.value,
    flowName: flowName.value,
    flowDescription: flowDescription.value,
  })))
  restoreSnapshot(snapshot)
}

function redo() {
  const snapshot = redoStack.value.pop()
  if (!snapshot) return
  pushUndo()
  restoreSnapshot(snapshot)
}

// ── 交互 ────────────────────────────────────────────────
// 自动保存：编辑模式下的所有修改在防抖后实时保存（与全系统「点击即保存」的交互一致），
// 工具栏不再提供显式保存/放弃按钮，退出编辑（完成）前会先落盘待保存的修改。
const autoSaveTimer = ref(null)
const saveState = ref('idle') // idle | saving | saved | error

function scheduleAutoSave() {
  if (!isEditing.value || !dirty.value) return
  clearTimeout(autoSaveTimer.value)
  autoSaveTimer.value = setTimeout(() => void saveFlow({ silent: true }), 800)
}

watch(dirty, value => {
  if (value && isEditing.value) scheduleAutoSave()
})

async function flushAutoSave() {
  clearTimeout(autoSaveTimer.value)
  if (dirty.value) await saveFlow({ silent: true })
}

function toggleEditMode() {
  if (!isEditing.value) {
    pushUndo()
    // 记录进入编辑时的服务端更新时间，保存时检测编辑期间的外部/AI 修改
    editingStartedUpdatedAt.value = props.flow?.updated_at || props.flow?.updatedAt || null
    justSavedFlow = false
    // 拉取项目级共享参与者（泳道），供泳道管理面板跨流程复用
    void refreshProjectParticipants()
  }
  isEditing.value = true
  selectedNodeId.value = ''
  selectedEdgeId.value = ''
  selectedLaneId.value = ''
  // 进入编辑时通知外层收起左右侧栏，给画布留出空间；退出时还原
  emit('edit-mode-change', true)
}

async function finishEdit() {
  // 完成编辑：先落盘自动保存的待处理修改，再退出编辑并还原侧栏
  await flushAutoSave()
  isEditing.value = false
  selectedNodeId.value = ''
  selectedEdgeId.value = ''
  selectedLaneId.value = ''
  emit('edit-mode-change', false)
}

// ── 流程名称块：切换 / 新建 / 重命名 ────────────────────────
function startFlowNameEdit() {
  if (isEditing.value) return
  flowNameEditing.value = true
  nextTick(() => flowNameInputRef.value?.focus?.())
}

async function commitFlowNameEdit() {
  if (!flowNameEditing.value) return
  flowNameEditing.value = false
  // 名称修改即时保存（与全系统「点击即保存」一致）
  await saveFlow({ silent: true })
}

function onNodeClick({ node }) {
  const data = node.data || {}
  // 泳道：编辑模式下点击即选中，显示选中样式；拖动过程中保持高亮
  if (String(node.id).startsWith('lane-')) {
    if (isEditing.value) {
      selectedLaneId.value = selectedLaneId.value === node.id ? '' : node.id
      selectedNodeId.value = ''
      selectedEdgeId.value = ''
    }
    return
  }
  if (!data.node) return
  if (isEditing.value) {
    selectedNodeId.value = selectedNodeId.value === data.node.id ? '' : data.node.id
    selectedEdgeId.value = ''
    selectedLaneId.value = ''
    return
  }
  emit('open-detail', buildNodeDetailPayload(data.node))
}

function onEdgeClick({ edge }) {
  const data = edge.data || {}
  if (!data.edge) return
  if (isEditing.value) {
    selectedEdgeId.value = selectedEdgeId.value === data.edge.id ? '' : data.edge.id
    selectedNodeId.value = ''
    selectedLaneId.value = ''
    return
  }
  emit('open-detail', buildEdgeDetailPayload(data.edge))
}

function onPaneClick() {
  selectedNodeId.value = ''
  selectedEdgeId.value = ''
  selectedLaneId.value = ''
  closeContextMenu()
  clearAlignGuides()
}

function onNodeDragStart({ node }) {
  clearAlignGuides()
  if (String(node.id).startsWith('lane-')) {
    const laneName = node.data?.name || ''
    // 泳道不能自由拖动：拖动泳道 = 重排顺序（网格拥有全部坐标，成员节点不跟随移动）
    laneDragStart.set(node.id, { x: node.position.x, y: node.position.y, laneName })
    // 拖动泳道时同步选中，保证拖动全程有高亮反馈
    selectedLaneId.value = node.id
    return
  }
  if (!dirty.value) pushUndo()
}

// 对齐计算核心：给定拖拽节点与目标的屏幕矩形，返回对齐线（屏幕坐标）、最近吸附差与等距提示。
// 拖动过程中用于画线；松手时用最终 DOM 矩形再算一次，取权威吸附差（避免依赖可能滞后一帧的缓存）
function computeAlignGuidesForRect(dragged, nodeRects, targetRects, zoom) {
  const verticalLines = []
  const horizontalLines = []
  let snapX = null
  let snapY = null
  const pushVertical = (x, y1, y2) => {
    const existing = verticalLines.find(line => Math.abs(line.x - x) < 0.5)
    if (existing) {
      existing.y1 = Math.min(existing.y1, y1)
      existing.y2 = Math.max(existing.y2, y2)
    } else {
      verticalLines.push({ x, y1, y2 })
    }
  }
  const pushHorizontal = (y, x1, x2) => {
    const existing = horizontalLines.find(line => Math.abs(line.y - y) < 0.5)
    if (existing) {
      existing.x1 = Math.min(existing.x1, x1)
      existing.x2 = Math.max(existing.x2, x2)
    } else {
      horizontalLines.push({ y, x1, x2 })
    }
  }
  const draggedKeys = {
    left: dragged.left,
    centerX: dragged.left + dragged.width / 2,
    right: dragged.right,
    top: dragged.top,
    centerY: dragged.top + dragged.height / 2,
    bottom: dragged.bottom,
  }
  for (const target of targetRects) {
    const keys = {
      left: target.left,
      centerX: target.left + target.width / 2,
      right: target.right,
      top: target.top,
      centerY: target.top + target.height / 2,
      bottom: target.bottom,
    }
    for (const kind of ['left', 'centerX', 'right']) {
      const delta = keys[kind] - draggedKeys[kind]
      if (Math.abs(delta) <= ALIGN_THRESHOLD_PX) {
        pushVertical(keys[kind], Math.min(dragged.top, target.top) - 10, Math.max(dragged.bottom, target.bottom) + 10)
        if (snapX === null || Math.abs(delta) < Math.abs(snapX)) snapX = delta
      }
    }
    for (const kind of ['top', 'centerY', 'bottom']) {
      const delta = keys[kind] - draggedKeys[kind]
      if (Math.abs(delta) <= ALIGN_THRESHOLD_PX) {
        pushHorizontal(keys[kind], Math.min(dragged.left, target.left) - 10, Math.max(dragged.right, target.right) + 10)
        if (snapY === null || Math.abs(delta) < Math.abs(snapY)) snapY = delta
      }
    }
  }

  // 等距提示：拖拽节点与同排/同列相邻节点间距相等时显示间距徽标（Figma 风格）
  const spacing = []
  const draggedCy = dragged.top + dragged.height / 2
  const horizontalNeighbors = nodeRects.filter(rect => (
    dragged.top < rect.bottom - 1 && rect.top < dragged.bottom - 1
    && (rect.right <= dragged.left + 1 || rect.left >= dragged.right - 1)
  ))
  const lefts = horizontalNeighbors.filter(rect => rect.right <= dragged.left + 1).sort((a, b) => b.right - a.right)
  const rights = horizontalNeighbors.filter(rect => rect.left >= dragged.right - 1).sort((a, b) => a.left - b.left)
  if (lefts.length && rights.length) {
    const gapL = dragged.left - lefts[0].right
    const gapR = rights[0].left - dragged.right
    if (Math.abs(gapL - gapR) <= 3) {
      const label = String(Math.max(0, Math.round((gapL + gapR) / 2 / zoom)))
      spacing.push({ x: (lefts[0].right + dragged.left) / 2, y: draggedCy, label })
      spacing.push({ x: (dragged.right + rights[0].left) / 2, y: draggedCy, label })
    }
  }
  const draggedCx = dragged.left + dragged.width / 2
  const verticalNeighbors = nodeRects.filter(rect => (
    dragged.left < rect.right - 1 && rect.left < dragged.right - 1
    && (rect.bottom <= dragged.top + 1 || rect.top >= dragged.bottom - 1)
  ))
  const aboves = verticalNeighbors.filter(rect => rect.bottom <= dragged.top + 1).sort((a, b) => b.bottom - a.bottom)
  const belows = verticalNeighbors.filter(rect => rect.top >= dragged.bottom - 1).sort((a, b) => a.top - b.top)
  if (aboves.length && belows.length) {
    const gapT = dragged.top - aboves[0].bottom
    const gapB = belows[0].top - dragged.bottom
    if (Math.abs(gapT - gapB) <= 3) {
      const label = String(Math.max(0, Math.round((gapT + gapB) / 2 / zoom)))
      spacing.push({ x: draggedCx, y: (aboves[0].bottom + dragged.top) / 2, label })
      spacing.push({ x: draggedCx, y: (dragged.bottom + belows[0].top) / 2, label })
    }
  }
  return { verticalLines, horizontalLines, snapX, snapY, spacing }
}

// 收集画布上除拖拽节点外的对齐目标矩形（其它流程节点 + 泳道盒）
function collectAlignTargetRects(draggedEl) {
  const nodeRects = []
  const targetRects = []
  document.querySelectorAll('.vue-flow__node').forEach(el => {
    if (el === draggedEl) return
    const rect = el.getBoundingClientRect()
    if (!rect.width || !rect.height) return
    nodeRects.push(rect)
    targetRects.push(rect)
  })
  document.querySelectorAll('.vue-flow__node-flow-lane').forEach(el => {
    const rect = el.getBoundingClientRect()
    if (rect.width && rect.height) targetRects.push(rect)
  })
  return { nodeRects, targetRects }
}

// 拖动节点时的对齐辅助线计算（业界做法：Figma/draw.io 风格）：
// 与全画布其它节点及泳道的边缘（左右上下）与中心（水平/垂直）比对，命中阈值显示对齐线
function onNodeDragAlign({ node }) {
  if (String(node.id).startsWith('lane-')) {
    clearAlignGuides()
    return
  }
  const canvasRect = flowCanvasRef.value?.getBoundingClientRect?.()
  if (!canvasRect || !canvasRect.width) return
  const draggedEl = document.querySelector(`.vue-flow__node[data-id="${CSS.escape(String(node.id))}"]`)
  if (!draggedEl) return
  const dragged = draggedEl.getBoundingClientRect()
  if (!dragged.width || !dragged.height) return
  const { nodeRects, targetRects } = collectAlignTargetRects(draggedEl)
  const zoom = Number(viewport.value?.zoom) || 1
  const guide = computeAlignGuidesForRect(dragged, nodeRects, targetRects, zoom)
  alignGuides.value = {
    vertical: guide.verticalLines.map(line => ({
      x: line.x - canvasRect.left,
      y1: line.y1 - canvasRect.top,
      y2: line.y2 - canvasRect.top,
    })),
    horizontal: guide.horizontalLines.map(line => ({
      y: line.y - canvasRect.top,
      x1: line.x1 - canvasRect.left,
      x2: line.x2 - canvasRect.left,
    })),
    spacing: guide.spacing.map(pill => ({
      x: pill.x - canvasRect.left,
      y: pill.y - canvasRect.top,
      label: pill.label,
    })),
  }
}

// 拖动泳道 = 重排顺序：按松开位置（盒子中心落在哪两条泳道之间）调整参与者顺序，
// 网格重新堆叠后泳道卡片永远不重叠（业界泳道编辑器的常见交互）
function reorderLaneByDrop(laneName = '', node = {}) {
  const center = node.position.x + node.width / 2
  const others = layoutResult.value.lanes.filter(item => item.name !== '未归属' && item.name !== laneName)
  let insertIndex = 0
  for (const lane of others) {
    const laneCenter = lane.position.x + lane.width / 2
    if (center > laneCenter) insertIndex += 1
    else break
  }
  const currentIndex = participants.value.indexOf(laneName)
  if (currentIndex < 0) return // 泳道名不在参与者列表（仅由节点 actor 产生）时保持原序
  if (currentIndex === insertIndex || currentIndex + 1 === insertIndex) return // 顺序未变化
  pushUndo()
  participants.value.splice(currentIndex, 1)
  const adjusted = currentIndex < insertIndex ? insertIndex - 1 : insertIndex
  participants.value.splice(adjusted, 0, laneName)
  dirty.value = true
}

function onNodeDragStop({ node }) {
  // 泳道拖动：按松开位置重排泳道顺序（泳道不落绝对坐标）
  if (String(node.id).startsWith('lane-')) {
    const start = laneDragStart.get(node.id)
    const laneName = node.data?.name || ''
    const deltaX = Math.round(node.position.x - (start?.x ?? node.position.x))
    const deltaY = Math.round(node.position.y - (start?.y ?? node.position.y))
    laneDragStart.delete(node.id)
    clearAlignGuides()
    if (!deltaX && !deltaY) return
    reorderLaneByDrop(laneName, node)
    // 立即把重排后的网格位置写回 Vue Flow 内部节点（全部泳道），
    // 否则松手后要再点一下，泳道才会跳回网格列
    for (const lane of layoutResult.value.lanes) {
      updateFlowGraphNode(`lane-${normalizeLaneId(lane.name)}`, { position: { ...lane.position } })
    }
    return
  }
  const target = localNodes.value.find(item => item.id === node.id)
  if (!target) return
  pushUndo()
  // 节点只能在泳道内自由摆放：松手位置收敛到所属泳道列内（横向不越出泳道、纵向不高于泳道头），
  // 并标记为用户摆放（_user_placed），布局与保存都以该坐标为准；
  // start/end 同样归属其连线节点的泳道，拖拽收敛到泳道内（BPMN 起止事件属于泳道）
  const lane = layoutResult.value.lanes.find(item => item.name === laneOf(target))
  const nodeW = flowNodeWidth(target)
  const zoom = Number(viewport.value?.zoom) || 1
  const vp = viewport.value || { x: 0, y: 0, zoom: 1 }
  const canvasRect = flowCanvasRef.value?.getBoundingClientRect?.()
  const draggedEl = document.querySelector(`.vue-flow__node[data-id="${CSS.escape(String(node.id))}"]`)
  const rect = draggedEl?.getBoundingClientRect?.()
  // 对齐吸附：松手时用最终 DOM 矩形重算最近对齐差（与辅助线同一屏幕坐标系），
  // 不依赖拖动中可能滞后一帧的缓存
  let snap = { dx: 0, dy: 0 }
  if (rect && canvasRect && rect.width) {
    const { nodeRects, targetRects } = collectAlignTargetRects(draggedEl)
    const guide = computeAlignGuidesForRect(rect, nodeRects, targetRects, zoom)
    snap = { dx: guide.snapX ?? 0, dy: guide.snapY ?? 0 }
  }
  // 以 DOM 实际位置换算流程坐标（避免 node.position 的 8px 网格取整残差），再叠加吸附差
  let x = Math.round(node.position.x + (snap.dx ? snap.dx / zoom : 0))
  let y = Math.round(node.position.y + (snap.dy ? snap.dy / zoom : 0))
  if (rect && canvasRect && rect.width) {
    x = Math.round((rect.left - canvasRect.left - Number(vp.x || 0)) / zoom + (snap.dx ? snap.dx / zoom : 0))
    y = Math.round((rect.top - canvasRect.top - Number(vp.y || 0)) / zoom + (snap.dy ? snap.dy / zoom : 0))
  }
  if (lane) {
    // 泳道内元素可以拖到泳道右边界之外：自动尺寸泳道随之拓宽（向右，被撑大就按撑大的来），
    // 元素仍归属本泳道；自定义尺寸泳道保持尺寸，节点收敛在泳道内
    const minX = lane.position.x + LANE_PAD_X
    x = Math.max(x, minX)
    if (isCustomLaneSize(laneLayout.value[lane.name] || {})) {
      const maxX = Math.max(minX, lane.position.x + lane.width - LANE_PAD_X - nodeW)
      x = Math.min(x, maxX)
    }
    y = Math.max(y, lane.position.y + LANE_HEADER)
  }
  target.position = { x, y }
  // 用户摆放标记：_user_placed 为本口径；placed 为并发会话同义标记，两个都写，双方构建互相兼容
  target._user_placed = true
  target.placed = true
  dirty.value = true
  clearAlignGuides()
  // 立即把收敛后的位置写回 Vue Flow 内部节点：此前只改本地数据时，
  // 松手后节点停留在原始落点，要再点击一下才会归位到泳道内的收敛位置
  updateFlowGraphNode(node.id, { position: { x, y } })
}

// ── 泳道自定义缩放（选中泳道出现 8 向缩放手柄）──────────────────
// 缩放实时写入泳道自定义布局（lane_positions）并随流程保存。
// 自定义尺寸后泳道保持该尺寸（内容不再自动撑大，节点仍被约束在泳道列内摆放）。
const laneResizeState = ref(null)

const LANE_RESIZE_HANDLES = ['nw', 'n', 'ne', 'e', 'se', 's', 'sw', 'w']

function startLaneResize(event, handle, laneName) {
  if (!isEditing.value || !laneName) return
  event.preventDefault()
  event.stopPropagation()
  const lane = layoutResult.value.lanes.find(item => item.name === laneName)
  if (!lane) return
  pushUndo()
  laneResizeState.value = {
    laneName,
    handle,
    startMouse: { x: event.clientX, y: event.clientY },
    startLayout: {
      x: lane.position.x,
      y: lane.position.y,
      width: lane.width,
      height: lane.height,
    },
    zoom: Number(viewport.value?.zoom) || 1,
    onMove: null,
    onUp: null,
  }
  const onMove = moveEvent => onLaneResizeMove(moveEvent)
  // mouseup 用捕获阶段注册：缩放手柄上有 @mouseup.stop，冒泡阶段的 document 监听
  // 收不到松手事件，会导致缩放永远跟鼠标跑；捕获阶段在目标处理之前触发，不受 stop 影响
  const onUp = () => endLaneResize(onMove, onUp, onBlur)
  // 切窗/失焦时也终止缩放，避免拖到窗口外松开后状态残留
  const onBlur = () => endLaneResize(onMove, onUp, onBlur)
  laneResizeState.value.onMove = onMove
  laneResizeState.value.onUp = onUp
  laneResizeState.value.onBlur = onBlur
  document.addEventListener('mousemove', onMove)
  document.addEventListener('mouseup', onUp, true)
  window.addEventListener('blur', onBlur)
}

function onLaneResizeMove(event) {
  const state = laneResizeState.value
  if (!state) return
  const zoom = state.zoom || 1
  const dx = (event.clientX - state.startMouse.x) / zoom
  const dy = (event.clientY - state.startMouse.y) / zoom
  const { x: startX, y: startY, width: startWidth, height: startHeight } = state.startLayout
  let x = startX
  let y = startY
  let width = startWidth
  let height = startHeight
  if (state.handle.includes('w')) width = startWidth - dx
  if (state.handle.includes('e')) width = startWidth + dx
  if (state.handle.includes('n')) height = startHeight - dy
  if (state.handle.includes('s')) height = startHeight + dy
  width = Math.max(220, Math.round(width))
  height = Math.max(120, Math.round(height))
  // 最小尺寸钳制后按固定边反推 x/y，避免上/左边缘拉伸越过最小尺寸时漂移
  if (state.handle.includes('w')) x = startX + startWidth - width
  if (state.handle.includes('n')) y = startY + startHeight - height
  laneLayout.value = {
    ...laneLayout.value,
    [state.laneName]: { x: Math.round(x), y: Math.round(y), width, height },
  }
  dirty.value = true
}

function endLaneResize(onMove, onUp, onBlur = null) {
  document.removeEventListener('mousemove', onMove)
  document.removeEventListener('mouseup', onUp, true)
  if (onBlur) window.removeEventListener('blur', onBlur)
  laneResizeState.value = null
}

function onConnect(connection = {}) {
  if (!isEditing.value) return
  const source = String(connection.source || '').trim()
  const target = String(connection.target || '').trim()
  if (!source || !target || source === target) return
  justConnected = true
  addFlowEdge(
    source,
    String(connection.sourceHandle || '').trim() || undefined,
    target,
    String(connection.targetHandle || '').trim() || undefined,
  )
}

// 连线手势状态：拖线开始时记录起点连接点；松手未命中连接点时，
// 若落在节点主体上则自动吸附该节点距离指针最近的连接点（业界惯例：拖到图形上即可连线）
const connectionGesture = ref(null)
let justConnected = false

function onConnectStart(params = {}) {
  connectionGesture.value = { nodeId: String(params.nodeId || ''), handleId: String(params.handleId || '') }
  justConnected = false
}

function onConnectEnd(event = {}) {
  if (justConnected) {
    justConnected = false
    return
  }
  const gesture = connectionGesture.value
  connectionGesture.value = null
  const source = gesture?.nodeId
  if (!source || !isEditing.value) return
  const pointer = event && event.clientX != null ? event : (event?.event || null)
  if (!pointer || pointer.clientX == null) return
  const el = document.elementFromPoint(pointer.clientX, pointer.clientY)
  const nodeEl = el?.closest?.('.vue-flow__node') || null
  const target = nodeEl?.getAttribute('data-id')
  if (!target || target === source) return
  const handleEls = nodeEl.querySelectorAll('.vue-flow__handle')
  if (!handleEls.length) return
  let bestHandle = null
  let bestDist = Infinity
  handleEls.forEach(handleEl => {
    const rect = handleEl.getBoundingClientRect()
    const distance = Math.hypot(
      rect.x + rect.width / 2 - pointer.clientX,
      rect.y + rect.height / 2 - pointer.clientY,
    )
    if (distance < bestDist) {
      bestDist = distance
      bestHandle = handleEl
    }
  })
  addFlowEdge(
    source,
    gesture.handleId || undefined,
    target,
    bestHandle?.getAttribute('data-handleid') || undefined,
  )
}

// 统一建边入口：连接点拖线与「落到节点主体自动吸附」共用同一套校验与持久化逻辑
function addFlowEdge(source, sourceHandle, target, targetHandle) {
  if (localEdges.value.some(edge => edge.source === source && edge.target === target)) {
    message.info(t('这两个节点之间已有流转'))
    return
  }
  pushUndo()
  localEdges.value.push({
    id: `edge-${Date.now()}`,
    source,
    target,
    // 记录用户拖线时实际使用的连接点（上下左右），保存后还原同一方向
    sourceHandle: sourceHandle || undefined,
    targetHandle: targetHandle || undefined,
    label: '',
    type: 'sequence',
    synthetic: false,
  })
  dirty.value = true
}

function addNode(kind = 'activity', screenPos = null, actor = '') {
  if (!isEditing.value) return
  pushUndo()
  const id = `node-${Date.now()}`
  const vp = viewport.value || { x: 0, y: 0, zoom: 1 }
  const zoom = Number(vp.zoom) || 1
  const canvas = flowCanvasRef.value
  const rect = canvas?.getBoundingClientRect?.()
  // 带屏幕坐标的添加（双击/右键菜单/图例拖放）= 用户在指定位置摆放：记录坐标并标记用户摆放；
  // 无坐标的添加（图例点击）= 交给确定性布局补位堆叠，不再随机落点
  const hasScreenPos = screenPos && Number.isFinite(Number(screenPos.x)) && Number.isFinite(Number(screenPos.y))
  const position = hasScreenPos
    ? {
        x: Math.round((Number(screenPos.x) - (rect?.left || 0) - Number(vp.x || 0)) / zoom),
        y: Math.round((Number(screenPos.y) - (rect?.top || 0) - Number(vp.y || 0)) / zoom),
      }
    : null
  localNodes.value.push({
    id,
    name: `${FLOW_NODE_KINDS[kind]?.label || '任务'}节点`,
    kind,
    actor: actor || '',
    description: '',
    position,
    ...(position ? { _user_placed: true, placed: true } : {}),
  })
  selectedNodeId.value = id
  selectedEdgeId.value = ''
  dirty.value = true
}

// ── 图例拖拽添加节点（从左侧工具条拖到画布）──────────────────
function onLegendDragStart(event = {}, kind = '') {
  if (!isEditing.value) return
  event.dataTransfer?.setData?.('text/plain', kind)
  if (event.dataTransfer) event.dataTransfer.effectAllowed = 'copy'
}

function onLegendDrop(event = {}) {
  if (!isEditing.value) return
  const kind = String(event.dataTransfer?.getData?.('text/plain') || '').trim()
  if (!FLOW_NODE_KINDS[kind]) return
  const vp = viewport.value || { x: 0, y: 0, zoom: 1 }
  const zoom = Number(vp.zoom) || 1
  const rect = flowCanvasRef.value?.getBoundingClientRect?.()
  const flowX = (event.clientX - (rect?.left || 0) - Number(vp.x || 0)) / zoom
  const flowY = (event.clientY - (rect?.top || 0) - Number(vp.y || 0)) / zoom
  // 命中泳道：落在某条泳道内则归属该泳道（「未归属」泳道除外）；否则进入「未归属」泳道
  const lane = layoutResult.value.lanes.find(item => (
    flowX >= item.position.x
    && flowX <= item.position.x + item.width
    && flowY >= item.position.y
    && flowY <= item.position.y + item.height
  ))
  const actor = lane && lane.name !== '未归属' ? lane.name : ''
  addNode(kind, { x: event.clientX, y: event.clientY }, actor)
}

function removeSelectedNode() {
  const id = selectedNodeId.value
  if (!id) return
  const node = localNodes.value.find(item => item.id === id)
  Modal.confirm({
    title: t('删除节点'),
    content: t('确定删除节点「{0}」吗？与该节点相连的流转会一并删除。', [node?.name || t('未命名节点')]),
    okText: t('删除'),
    okType: 'danger',
    cancelText: t('取消'),
    onOk: () => {
      pushUndo()
      localNodes.value = localNodes.value.filter(item => item.id !== id)
      localEdges.value = localEdges.value.filter(edge => edge.source !== id && edge.target !== id)
      selectedNodeId.value = ''
      dirty.value = true
    },
  })
}

function removeSelectedEdge() {
  const id = selectedEdgeId.value
  if (!id) return
  Modal.confirm({
    title: t('删除流转'),
    content: t('确定删除这条流转吗？'),
    okText: t('删除'),
    okType: 'danger',
    cancelText: t('取消'),
    onOk: () => {
      pushUndo()
      localEdges.value = localEdges.value.filter(edge => edge.id !== id)
      selectedEdgeId.value = ''
      dirty.value = true
    },
  })
}

function updateNodeField(field, value) {
  const node = localNodes.value.find(item => item.id === selectedNodeId.value)
  if (!node) return
  pushUndo()
  node[field] = typeof value === 'string' ? value.trim() : value
  dirty.value = true
}

function updateEdgeField(field, value) {
  const edge = localEdges.value.find(item => item.id === selectedEdgeId.value)
  if (!edge) return
  pushUndo()
  edge[field] = typeof value === 'string' ? value.trim() : value
  dirty.value = true
}

// 流转当前生效的线条颜色：自定义色 > 类型默认色
function edgeColorOf(edge = null) {
  if (!edge) return ''
  return edge.color || EDGE_KINDS[edge.type]?.stroke || '#64748b'
}

function clearEdgeColor() {
  updateEdgeField('color', '')
}

// ── 项目级共享参与者（泳道）────────────────────────────────
function participantByName(name = '') {
  return projectParticipants.value.find(item => item.name === String(name)) || null
}

async function refreshProjectParticipants() {
  if (!props.projectId) return
  try {
    // 先补登记历史流程中已使用但未登记的参与者名称（幂等），再拉取项目级共享参与者
    await api.knowledge.syncFlowParticipants(props.projectId).catch(() => null)
    const res = await api.knowledge.listFlowParticipants(props.projectId)
    projectParticipants.value = Array.isArray(res?.items) ? res.items : []
  } catch {
    // 参与者列表加载失败不阻塞画布编辑，泳道仍按流程本地名称工作
  }
}

function applyLocalLaneRename(oldName, next) {
  const index = participants.value.indexOf(oldName)
  if (index >= 0) participants.value.splice(index, 1, next)
  localNodes.value.forEach(node => {
    if (node.actor === oldName) node.actor = next
  })
  // 泳道自定义布局按名称键控，重命名时同步改键
  if (laneLayout.value[oldName]) {
    const nextLayout = { ...laneLayout.value }
    nextLayout[next] = nextLayout[oldName]
    delete nextLayout[oldName]
    laneLayout.value = nextLayout
  }
}

function nextLaneName() {
  let index = 1
  let name = `参与者${index}`
  while (participants.value.includes(name) || laneNames.value.includes(name)) {
    index += 1
    name = `参与者${index}`
  }
  return name
}

// 登记项目级共享参与者（后台执行，不阻塞画布交互）
function registerSharedParticipant(name) {
  if (participantByName(name)) return
  api.knowledge.createFlowParticipant(props.projectId, name)
    .then(created => {
      const item = created?.data || created
      if (item?.id) projectParticipants.value = [...projectParticipants.value, { id: item.id, name }]
    })
    .catch(() => {
      // 登记失败时保持流程本地泳道，不阻塞添加
    })
}

async function addLaneByName(name) {
  if (participants.value.includes(name) || laneNames.value.includes(name)) {
    message.info(t('该泳道已存在'))
    return
  }
  pushUndo()
  participants.value.push(name)
  registerSharedParticipant(name)
  dirty.value = true
}

// 在指定位置插入新泳道（网格模式下相邻泳道之间/末尾的快捷按钮），插入后立即进入就地改名。
// 新增泳道默认排在末尾（纵向=最右侧），也可以点缝隙按钮在中间/最前面插入，插入后随时可拖动重排。
function insertLaneAt(index) {
  if (!isEditing.value) return
  const name = nextLaneName()
  pushUndo()
  participants.value.splice(index, 0, name)
  registerSharedParticipant(name)
  dirty.value = true
  startLaneLabelEdit(name)
}

// 泳道插入快捷按钮：
// 位于相邻泳道之间的分隔带中点 + 末尾追加按钮，业界泳道编辑器的常见交互。
// 按钮层与画布容器同原点（都 inset:0），坐标 = 流程坐标 × 缩放 + 视口平移，
// 随画布缩放/平移实时跟随（viewport 每次缩放事件都会被替换为新值，computed 自动重算）
const laneDividerButtons = computed(() => {
  if (!isEditing.value) return []
  const vp = viewport.value || { x: 0, y: 0, zoom: 1 }
  const rect = flowCanvasRef.value?.getBoundingClientRect?.()
  if (!rect || !rect.width) return []
  const zoom = Number(vp.zoom) || 1
  const lanes = layoutResult.value.lanes.filter(item => item.name !== '未归属')
  const buttons = []
  // 与 TODO 列式看板一致：最前面 / 缝隙中间 / 末尾 三个位置都可以添加泳道
  const pushButton = (kind, insertIndex, flowX, flowY) => {
    buttons.push({
      key: `${kind}-${insertIndex}`,
      insertIndex,
      kind, // head | mid | end
      x: flowX * zoom + vp.x,
      y: flowY * zoom + vp.y,
    })
  }
  lanes.forEach((lane, index) => {
    const flowY = lane.position.y + lane.height / 2
    if (index === 0) {
      // 最前面（第一条泳道左侧）
      pushButton('head', 0, lane.position.x - LANE_LANE_GAP / 2, flowY)
    }
    if (index < lanes.length - 1) {
      // 相邻泳道之间的缝隙中点：横向取两列边界中点，纵向取两泳道垂直中心的中点（高度不同时也在缝隙正中）
      const next = lanes[index + 1]
      const nextY = next.position.y + next.height / 2
      pushButton('mid', index + 1, (lane.position.x + lane.width + next.position.x) / 2, (flowY + nextY) / 2)
    } else {
      // 末尾（最后一条泳道右侧）
      pushButton('end', lanes.length, lane.position.x + lane.width + LANE_LANE_GAP / 2, flowY)
    }
  })
  return buttons
})

async function addLane() {
  // 泳道管理面板的添加路径（可选择共享参与者或输入新名称）
  const name = newLaneName.value.trim()
  if (!name) {
    message.info(t('请输入参与者名称'))
    return
  }
  await addLaneByName(name)
  newLaneName.value = ''
  showLaneAdder.value = false
}

async function addLaneDirect() {
  // 图例点击路径：与其他图例一致——点击即添加，添加后立即进入就地改名
  const name = nextLaneName()
  await addLaneByName(name)
  startLaneLabelEdit(name)
}

async function renameLane(oldName, newName) {
  const next = String(newName || '').trim()
  if (!next || next === oldName) return
  const shared = participantByName(oldName)
  if (shared) {
    // 项目级共享参与者：重命名传播到引用它的所有流程（后端统一改写），本地再同步画布状态
    try {
      const renamed = await api.knowledge.renameFlowParticipant(props.projectId, shared.id, next)
      projectParticipants.value = projectParticipants.value.map(item => (
        item.id === shared.id ? { ...item, name: next } : item
      ))
      pushUndo()
      applyLocalLaneRename(oldName, next)
      dirty.value = true
      const propagated = renamed?.data?.propagated_flows ?? 0
      message.success(t('参与者已重命名{0}', [propagated > 0 ? t('，同步到 {0} 个流程', [propagated]) : '']))
      // 让父级刷新知识资产树与流程列表，其他流程的泳道名称同步可见
      emit('flow-saved')
      return
    } catch (error) {
      message.error(error?.response?.data?.detail || error?.response?.data?.message || t('参与者重命名失败'))
      return
    }
  }
  pushUndo()
  applyLocalLaneRename(oldName, next)
  dirty.value = true
}

function removeLane(name) {
  Modal.confirm({
    title: t('删除参与者泳道'),
    content: t('确定删除泳道「{0}」吗？泳道内的节点会变为未归属（参与者本身不会被删除）。', [name]),
    okText: t('删除'),
    okType: 'danger',
    cancelText: t('取消'),
    onOk: () => {
      pushUndo()
      participants.value = participants.value.filter(item => item !== name)
      localNodes.value.forEach(node => {
        if (node.actor === name) node.actor = ''
      })
      dirty.value = true
    },
  })
}

function relayout() {
  pushUndo()
  // 重新对齐：清除用户摆放标记与坐标，节点按拓扑层重新堆叠；泳道尺寸恢复默认
  localNodes.value.forEach(node => {
    node.position = null
    delete node._user_placed
    delete node.placed
  })
  laneLayout.value = {}
  dirty.value = true
}

// 保存成功提示：带出后端自动沉淀的知识资产候选统计（设计文档 §17）
function candidateStatsText(stats = null) {
  if (!stats || typeof stats !== 'object') return ''
  const parts = [
    stats.objects ? t('对象 {0}', [stats.objects]) : '',
    stats.actions ? t('动作 {0}', [stats.actions]) : '',
    stats.attributes ? t('状态属性 {0}', [stats.attributes]) : '',
    stats.rules ? t('决策规则 {0}', [stats.rules]) : '',
    stats.relations ? t('关系 {0}', [stats.relations]) : '',
  ].filter(Boolean)
  return parts.length ? t('，已沉淀 {0}', [parts.join('、')]) : ''
}

async function saveFlow({ silent = false } = {}) {
  if (!props.flow?.id || !props.projectId) {
    if (!silent) message.warning(t('缺少流程或项目信息，无法保存'))
    return false
  }
  // 编辑期间被 AI 或其他会话修改过：保存前一次性确认覆盖，而不是做素材版本管理
  if (!justSavedFlow && editingStartedUpdatedAt.value) {
    const currentUpdatedAt = props.flow?.updated_at || props.flow?.updatedAt || ''
    if (currentUpdatedAt && currentUpdatedAt !== editingStartedUpdatedAt.value) {
      const proceed = await new Promise(resolve => {
        Modal.confirm({
          title: t('流程已被修改'),
          content: t('该流程在编辑期间被 AI 或其他会话修改过，继续保存将覆盖对方的改动。'),
          okText: t('继续保存'),
          cancelText: t('取消'),
          onOk: () => resolve(true),
          onCancel: () => resolve(false),
        })
      })
      if (!proceed) return false
    }
  }
  saving.value = true
  saveState.value = 'saving'
  try {
    const payload = {
      name: flowName.value.trim() || props.flow.name,
      description: flowDescription.value.trim(),
      participants: participants.value,
      // 泳道自定义布局（空泳道位置 + 用户缩放尺寸）随流程一起保存；布局方式固定为纵向泳道
      lane_positions: { ...laneLayout.value, _mode: 'vertical' },
      nodes: layoutResult.value.nodes.map(node => ({
        id: node.id,
        name: node.name,
        kind: node.kind,
        actor: node.actor,
        description: node.description,
        position: node.position || undefined,
        // 用户拖放过的节点标记随流程保存，重新打开后保持摆放位置（AI/历史坐标仍被布局忽略）；
        // _user_placed 为本口径，placed 为并发会话同义标记，两个都保存
        _user_placed: node._user_placed || undefined,
        placed: node.placed || undefined,
      })),
      edges: localEdges.value.map(edge => ({
        source: edge.source,
        target: edge.target,
        label: edge.label,
        type: edge.type,
        // 用户自定义线条颜色（未选择时不上送，保持类型默认色）
        color: edge.color || undefined,
        // 四向连线方向随边一起保存，重新打开后保持用户连线时的进出口
        sourceHandle: edge.sourceHandle || undefined,
        targetHandle: edge.targetHandle || undefined,
      })),
    }
    const saved = await api.knowledge.updateFlow(props.projectId, props.flow.id, payload)
    dirty.value = false
    justSavedFlow = true
    saveState.value = 'saved'
    if (!silent) {
      const stats = saved?.candidates_synced || saved?.data?.candidates_synced || null
      message.success(t('业务流程已保存{0}', [candidateStatsText(stats)]))
    }
    // 通知父级刷新流程列表与知识资产树（编辑期间画布不重置，只刷新树/列表数据）
    emit('flow-saved', props.flow.id)
    return true
  } catch (error) {
    saveState.value = 'error'
    message.error(error?.response?.data?.detail || error?.response?.data?.message || error.message || t('业务流程保存失败'))
    return false
  } finally {
    saving.value = false
  }
}

function onKeydown(event) {
  if (!isEditing.value) return
  if (event.key === 'Escape') {
    cancelNodeLabel()
    cancelEdgeLabel()
    selectedNodeId.value = ''
    selectedEdgeId.value = ''
    return
  }
  const target = event.target
  if (target && (target.tagName === 'INPUT' || target.tagName === 'TEXTAREA' || target.isContentEditable)) return
  if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'z') {
    event.preventDefault()
    if (event.shiftKey) redo()
    else undo()
    return
  }
  if (event.key === 'Delete' || event.key === 'Backspace') {
    if (selectedEdgeId.value) removeSelectedEdge()
    else if (selectedNodeId.value) removeSelectedNode()
  }
}

window.addEventListener('keydown', onKeydown)
onBeforeUnmount(() => {
  window.removeEventListener('keydown', onKeydown)
  // 清理泳道缩放过程中挂到 document 上的监听器，避免组件卸载后遗留全局事件
  const resize = laneResizeState.value
  if (resize?.onMove && resize?.onUp) {
    document.removeEventListener('mousemove', resize.onMove)
    document.removeEventListener('mouseup', resize.onUp, true)
    if (resize.onBlur) window.removeEventListener('blur', resize.onBlur)
  }
  // 卸载前把自动保存的待处理修改落盘（组件随页面离开时不让修改丢失）
  clearTimeout(autoSaveTimer.value)
  if (isEditing.value) {
    if (dirty.value && !saving.value) void saveFlow({ silent: true })
    emit('edit-mode-change', false)
  }
})
// ── 详情载荷 ────────────────────────────────────────────
function buildNodeDetailPayload(node = {}) {
  return {
    type: 'knowledge-flow-node',
    key: `knowledge-flow-node-${props.flow?.id || 'flow'}-${node.id}`,
    title: node.name,
    kind: t('业务流程节点'),
    summary: node.description || '',
    defaultDrawerTab: 'detail',
    flowId: props.flow?.id ?? null,
    flowName: props.flow?.name || '',
    payload: { ...node, flow_id: props.flow?.id ?? null, flow_name: props.flow?.name || '' },
  }
}

function buildEdgeDetailPayload(edge = {}) {
  return {
    type: 'knowledge-flow-edge',
    key: `knowledge-flow-edge-${props.flow?.id || 'flow'}-${edge.id}`,
    title: edge.label || t('流转'),
    kind: t('业务流程流转'),
    summary: `${nodeNameById(edge.source)} → ${nodeNameById(edge.target)}`,
    defaultDrawerTab: 'detail',
    flowId: props.flow?.id ?? null,
    flowName: props.flow?.name || '',
    payload: { ...edge, flow_id: props.flow?.id ?? null, flow_name: props.flow?.name || '' },
  }
}

function nodeNameById(id = '') {
  const node = localNodes.value.find(item => item.id === id)
  return node?.name || id || t('未解析节点')
}

const selectedNode = computed(() => localNodes.value.find(node => node.id === selectedNodeId.value) || null)

// 判断节点的决策规则实时预览：保存流程后会按 §17 口径沉淀为知识资产里的决策规则
// （规则名=判断名，条件=各出边流转标签），这里把沉淀口径透明化，方便建模前检查
const gatewayRuleConditions = computed(() => {
  if (!selectedNode.value || selectedNode.value.kind !== 'gateway') return []
  return localEdges.value
    .filter(edge => edge.source === selectedNode.value.id)
    .map(edge => String(edge.label || '').trim())
})

// 按流转方向自动调整泳道顺序（泳道级 DAG 拓扑排序）：把上游泳道排到左侧、
// 下游泳道排到右侧，连线整体从左向右、跨泳道交叉更少。只重排参与者顺序（可撤销），
// 不改变节点坐标；「未归属」泳道保持最后
function optimizeLaneOrder() {
  if (!isEditing.value) return
  const laneNames = layoutResult.value.lanes
    .map(lane => lane.name)
    .filter(name => name !== '未归属')
  if (laneNames.length < 2) {
    message.info(t('泳道少于两条，无需优化顺序'))
    return
  }
  const laneOfNode = nodeId => {
    const node = localNodes.value.find(item => item.id === nodeId)
    return node?.actor || t('未归属')
  }
  // 泳道间连接图（忽略同泳道内部连线与未归属连线）
  const indegree = new Map(laneNames.map(name => [name, 0]))
  const adjacency = new Map(laneNames.map(name => [name, []]))
  for (const edge of localEdges.value) {
    const sourceLane = laneOfNode(edge.source)
    const targetLane = laneOfNode(edge.target)
    if (sourceLane === targetLane || sourceLane === '未归属' || targetLane === '未归属') continue
    if (!indegree.has(sourceLane) || !indegree.has(targetLane)) continue
    if (adjacency.get(sourceLane).includes(targetLane)) continue
    adjacency.get(sourceLane).push(targetLane)
    indegree.set(targetLane, indegree.get(targetLane) + 1)
  }
  // Kahn 拓扑排序（零入度泳道在前，保持原顺序稳定）
  const order = []
  const queue = laneNames.filter(name => !indegree.get(name))
  while (queue.length) {
    const name = queue.shift()
    order.push(name)
    for (const next of adjacency.get(name) || []) {
      indegree.set(next, indegree.get(next) - 1)
      if (!indegree.get(next)) queue.push(next)
    }
  }
  // 泳道图存在环时，未入序的泳道按原顺序补在最后
  for (const name of laneNames) {
    if (!order.includes(name)) order.push(name)
  }
  const changed = order.some((name, index) => participants.value[index] !== name)
  if (!changed) {
    message.info(t('当前泳道顺序已符合流转方向'))
    return
  }
  pushUndo()
  // 仅由节点 actor 产生、不在参与者列表中的泳道保持在最后
  const extras = participants.value.filter(name => !laneNames.includes(name))
  participants.value = [...order, ...extras]
  dirty.value = true
  message.success(t('已按流转方向优化泳道顺序，连线交叉更少'))
}
const selectedEdge = computed(() => localEdges.value.find(edge => edge.id === selectedEdgeId.value) || null)
const actorOptions = computed(() => {
  const options = [...laneNames.value]
  for (const object of props.knowledgeObjects || []) {
    const name = object.displayName || object.display_name || object.canonicalName || object.canonical_name || object.name || ''
    if (name && !options.includes(name)) options.push(name)
  }
  return options.map(value => ({ value, label: value }))
})
const laneList = computed(() => laneNames.value.map(name => ({ name, unassigned: name === '未归属' })))

// ── 泳道管理：选择已有参与者（其他流程复用）与新增参与者分开 ──────────
// 已选值（a-select 选择后立即重置，选择框只作快捷拾取器）
const existingLanePick = ref(undefined)
// 候选：项目级共享参与者中尚未在本流程使用的名称（跨流程复用泳道）
const availableSharedOptions = computed(() => projectParticipants.value
  .filter(item => item?.name && !participants.value.includes(item.name) && !laneNames.value.includes(item.name))
  .map(item => ({ value: item.name, label: item.name })))
// 快捷拾取已有参与者：点击候选即加入本流程泳道
async function pickExistingLane(value) {
  const name = String(value || '').trim()
  if (!name) return
  await addLaneByName(name)
  existingLanePick.value = undefined
}
// 输入过滤候选（按名称模糊匹配）
function filterSharedOption(input = '', option = {}) {
  const keyword = String(input || '').trim().toLowerCase()
  if (!keyword) return true
  return String(option?.label || option?.value || '').toLowerCase().includes(keyword)
}
</script>

<template>
  <div class="knowledge-flow-canvas" :class="{ 'flow-canvas-view': !isEditing }" @click="closeContextMenu">
    <div class="flow-canvas-toolbar">
      <div class="flow-canvas-toolbar-title">
        <a-tooltip :title="$t('返回列表')">
          <a-button size="small" type="text" :aria-label="$t('返回列表')" :disabled="isEditing || saving || flowNameEditing" @click="emit('back-to-list')">
            <template #icon><ArrowLeftOutlined /></template>
            <span class="flow-canvas-back-label">{{ $t('返回列表') }}</span>
          </a-button>
        </a-tooltip>
        <a-input
          v-if="isEditing"
          v-model:value="flowName"
          class="flow-canvas-name-input"
          size="small"
          @update:value="value => { flowName = value; dirty = true }"
        />
        <a-input
          v-else-if="flowNameEditing"
          ref="flowNameInputRef"
          v-model:value="flowName"
          class="flow-canvas-name-input"
          size="small"
          @press-enter="commitFlowNameEdit"
          @blur="commitFlowNameEdit"
        />
        <!-- 流程名称块：切换（下拉即当前名称）、重命名、新建都集中在这里，顶栏保持干净 -->
        <template v-else-if="flowOptions.length">
          <a-select
            :value="selectedFlowId"
            size="small"
            :options="flowOptions"
            class="flow-canvas-flow-switch"
            :placeholder="$t('选择业务流程')"
            :aria-label="$t('切换业务流程')"
            @update:value="value => emit('switch-flow', value)"
          />
          <a-tooltip :title="$t('重命名流程')">
            <a-button size="small" type="text" :aria-label="$t('重命名流程')" @click="startFlowNameEdit">
              <EditOutlined />
            </a-button>
          </a-tooltip>
          <a-tooltip :title="$t('新建业务流程')">
            <a-button size="small" type="text" :aria-label="$t('新建业务流程')" @click="emit('create-flow')">
              <PlusOutlined />
            </a-button>
          </a-tooltip>
          <a-tooltip v-if="flow?.id" :title="$t('删除业务流程')">
            <a-button size="small" type="text" danger :disabled="saving" :aria-label="$t('删除业务流程')" @click="emit('delete-flow', flow)">
              <DeleteOutlined />
            </a-button>
          </a-tooltip>
        </template>
        <strong v-else>{{ flowName || $t('业务流程') }}</strong>
      </div>
      <div class="flow-canvas-toolbar-actions">
        <a-tooltip :title="$t('流程画布说明：与本体建模/知识资产的关联、用法与实例流程')">
          <a-button
            size="small"
            type="text"
            :aria-label="$t('流程画布说明')"
            @click="guideOpen = true"
          >
            <QuestionCircleOutlined /> {{ $t('说明') }} </a-button>
        </a-tooltip>
        <a-tooltip :title="$t('让 AI 读取依据并补全该流程的节点、状态与流转')">
          <a-button
            size="small"
            type="text"
            :aria-label="$t('AI 补全流程')"
            @click="emit('ai-complete-flow', { flowId: flow?.id, flowName: flowName })"
          >
            <ThunderboltOutlined /> {{ $t('AI 补全') }} </a-button>
        </a-tooltip>
        <template v-if="!isEditing">
          <a-tooltip :title="$t('编辑流程画布')">
            <a-button size="small" type="text" :aria-label="$t('编辑流程画布')" @click="toggleEditMode">
              <EditOutlined /> {{ $t('编辑') }} </a-button>
          </a-tooltip>
        </template>
        <template v-else>
          <a-tooltip :title="$t('自动布局：重新按拓扑层排列节点并恢复泳道默认尺寸')">
            <a-button size="small" type="text" :aria-label="$t('自动布局')" @click="relayout">
              <AimOutlined /> {{ $t('布局') }} </a-button>
          </a-tooltip>
          <a-tooltip :title="$t('优化连线：按连线关系自动调整泳道顺序，减少跨泳道连线交叉')">
            <a-button size="small" type="text" :aria-label="$t('优化连线')" @click="optimizeLaneOrder">
              <ThunderboltOutlined /> {{ $t('优化连线') }} </a-button>
          </a-tooltip>
          <a-tooltip :title="$t('撤销')">
            <a-button size="small" type="text" :disabled="!undoStack.length" :aria-label="$t('撤销')" @click="undo">
              <UndoOutlined />
            </a-button>
          </a-tooltip>
          <a-tooltip :title="$t('重做')">
            <a-button size="small" type="text" :disabled="!redoStack.length" :aria-label="$t('重做')" @click="redo">
              <RedoOutlined />
            </a-button>
          </a-tooltip>
          <em
            v-if="saveState === 'saving'"
            class="flow-canvas-save-state"
          > {{ $t('保存中…') }} </em>
          <em
            v-else-if="saveState === 'error'"
            class="flow-canvas-save-state flow-canvas-save-state--error"
          > {{ $t('保存失败') }} </em>
          <em
            v-else
            class="flow-canvas-save-state"
          > {{ $t('已自动保存') }} </em>
          <a-tooltip :title="$t('完成编辑（修改已自动保存）')">
            <a-button size="small" type="primary" :aria-label="$t('完成编辑')" @click="finishEdit">
              <CheckOutlined /> {{ $t('完成') }} </a-button>
          </a-tooltip>
        </template>
      </div>
    </div>

    <div
      v-if="isEditing"
      class="flow-canvas-editor-panel"
    >
      <template v-if="selectedNode">
        <header>
          <strong>{{ $t('节点属性') }}</strong>
          <a-button size="small" type="text" danger :aria-label="$t('删除节点')" @click="removeSelectedNode">
            <DeleteOutlined />
          </a-button>
        </header>
        <label>
          <span>{{ $t('名称') }}</span>
          <a-input
            :value="selectedNode.name"
            size="small"
            @update:value="value => updateNodeField('name', value)"
          />
        </label>
        <div
          v-if="selectedNode.kind === 'gateway'"
          class="flow-canvas-rule-preview"
        >
          <p class="flow-canvas-editor-hint">{{ $t('保存后沉淀为决策规则（§17 口径）：判断名称即决策规则名，出边流转标签作为规则条件。') }}</p>
          <p class="flow-canvas-rule-name">{{ $t('规则名：\u007b0\u007d', [selectedNode.name || $t('（未命名）')]) }}</p>
          <ul
            v-if="gatewayRuleConditions.length"
            class="flow-canvas-rule-conditions"
          >
            <li
              v-for="(condition, index) in gatewayRuleConditions"
              :key="`${index}-${condition}`"
              :class="{ 'flow-canvas-rule-condition--empty': !condition }"
            > {{ $t('条件 \u007b0\u007d：\u007b1\u007d', [index + 1, condition || $t('（未命名条件，请双击流转补写）')]) }}
            </li>
          </ul>
          <p
            v-else
            class="flow-canvas-editor-hint"
          > {{ $t('该判断还没有出边流转，请先连线并为每条出边填写条件。') }} </p>
        </div>
        <label>
          <span>{{ $t('类型') }}</span>
          <a-select
            :value="selectedNode.kind"
            size="small"
            :options="Object.entries(FLOW_NODE_KINDS).map(([value, meta]) => ({ value, label: meta.label }))"
            @update:value="value => updateNodeField('kind', value)"
          />
        </label>
        <label>
          <span>{{ $t('所属泳道') }}</span>
          <a-auto-complete
            :value="selectedNode.actor"
            size="small"
            :options="actorOptions"
            :placeholder="$t('选择或输入泳道名称')"
            @update:value="value => updateNodeField('actor', value)"
          />
        </label>
        <label>
          <span>{{ $t('说明') }}</span>
          <a-textarea
            :value="selectedNode.description"
            :rows="3"
            :placeholder="$t('该节点做什么、为什么存在')"
            @update:value="value => updateNodeField('description', value)"
          />
        </label>
      </template>
      <template v-else-if="selectedEdge">
        <header>
          <strong>{{ $t('流转属性') }}</strong>
          <a-button size="small" type="text" danger :aria-label="$t('删除流转')" @click="removeSelectedEdge">
            <DeleteOutlined />
          </a-button>
        </header>
        <label>
          <span>{{ $t('触发动作 / 条件') }}</span>
          <a-input
            :value="selectedEdge.label"
            size="small"
            :placeholder="$t('例如 审批通过、超过24小时')"
            @update:value="value => updateEdgeField('label', value)"
          />
        </label>
        <label>
          <span>{{ $t('类型') }}</span>
          <a-select
            :value="selectedEdge.type"
            size="small"
            :options="Object.entries(EDGE_KINDS).map(([value, meta]) => ({ value, label: meta.label }))"
            @update:value="value => updateEdgeField('type', value)"
          />
        </label>
        <!-- 连接点手动切换：起点/终点各选一侧（上/右/下/左），拖动节点时连接点保持不动 -->
        <div class="flow-edge-handle-row">
          <label>
            <span>{{ $t('起点连接点') }}</span>
            <a-select
              :value="selectedEdge.sourceHandle || 'right'"
              size="small"
              :options="FLOW_HANDLE_OPTIONS"
              @update:value="value => updateEdgeField('sourceHandle', value)"
            />
          </label>
          <label>
            <span>{{ $t('终点连接点') }}</span>
            <a-select
              :value="selectedEdge.targetHandle || 'left'"
              size="small"
              :options="FLOW_HANDLE_OPTIONS"
              @update:value="value => updateEdgeField('targetHandle', value)"
            />
          </label>
        </div>
        <label>
          <span>{{ $t('线条颜色') }}</span>
          <div class="flow-edge-color-row">
            <button
              v-for="color in EDGE_COLOR_PALETTE"
              :key="color"
              type="button"
              class="flow-edge-color-swatch"
              :class="{ 'flow-edge-color-swatch--active': edgeColorOf(selectedEdge) === color }"
              :style="{ background: color }"
              :aria-label="$t('线条颜色 \u007b0\u007d', [color])"
              @click="updateEdgeField('color', color)"
            />
            <input
              type="color"
              class="flow-edge-color-picker"
              :value="edgeColorOf(selectedEdge)"
              :aria-label="$t('自定义线条颜色')"
              @input="event => updateEdgeField('color', event.target.value)"
            >
            <a-button
              v-if="selectedEdge.color"
              size="small"
              type="text"
              :aria-label="$t('恢复类型默认色')"
              @click="clearEdgeColor"
            > {{ $t('恢复默认') }} </a-button>
          </div>
        </label>
        <p class="flow-canvas-editor-hint">{{ $t('从 \u007b0\u007d 指向 \u007b1\u007d', [nodeNameById(selectedEdge.source), nodeNameById(selectedEdge.target)]) }}</p>
      </template>
      <template v-else>
        <header><strong>{{ $t('泳道管理') }}</strong></header>
        <div class="flow-canvas-lane-list">
          <div
            v-for="lane in laneList"
            :key="lane.name"
            class="flow-canvas-lane-row"
          >
            <a-input
              v-if="!lane.unassigned"
              :value="lane.name"
              size="small"
              @press-enter="event => renameLane(lane.name, event.target.value)"
              @blur="event => renameLane(lane.name, event.target.value)"
            />
            <span v-else class="flow-canvas-lane-unassigned">{{ $t('未归属节点') }}</span>
            <em
              v-if="!lane.unassigned && participantByName(lane.name)"
              class="flow-canvas-lane-shared"
              :title="$t('项目级共享参与者：其他流程可复用该泳道，重命名会同步到所有引用它的流程')"
            > {{ $t('共享') }} </em>
            <a-button
              v-if="!lane.unassigned"
              size="small"
              type="text"
              danger
              :aria-label="$t('删除泳道 \u007b0\u007d', [lane.name])"
              @click="removeLane(lane.name)"
            >
              <DeleteOutlined />
            </a-button>
          </div>
        </div>
        <div class="flow-canvas-lane-add">
          <span class="flow-canvas-lane-add-label">{{ $t('选择已有参与者') }}</span>
          <a-select
            v-model:value="existingLanePick"
            size="small"
            show-search
            :options="availableSharedOptions"
            :filter-option="filterSharedOption"
            :placeholder="$t('其他流程中的参与者，点击即加入')"
            :not-found-content="availableSharedOptions.length ? $t('未找到匹配的参与者') : $t('项目暂无其他参与者')"
            :aria-label="$t('选择已有参与者')"
            @select="pickExistingLane"
          />
          <span class="flow-canvas-lane-add-label">{{ $t('新增参与者') }}</span>
          <div class="flow-canvas-lane-add-new">
            <a-input
              v-model:value="newLaneName"
              size="small"
              :placeholder="$t('输入新参与者名称')"
              :aria-label="$t('新参与者名称')"
              @press-enter="addLane"
            />
            <a-button size="small" type="dashed" :aria-label="$t('新增参与者泳道')" @click="addLane">
              <PlusOutlined /> {{ $t('新增') }} </a-button>
          </div>
        </div>
        <p class="flow-canvas-editor-hint">{{ $t('泳道代表一个参与者（订单、客户、承运方等都是参与者）。参与者是项目级共享资源：可从上方下拉直接选用其他流程的参与者，或输入新名称新增；重命名共享参与者会同步到所有引用它的流程。') }}</p>
      </template>
    </div>

    <div
      v-if="isEditing"
      class="flow-canvas-tool-rail"
      :aria-label="$t('流程编辑工具')"
    >
      <span class="flow-canvas-tool-rail-title">{{ $t('添加节点（点击或拖到画布，图例即形状）') }}</span>
      <a-tooltip
        v-for="(meta, kind) in FLOW_NODE_KINDS"
        :key="kind"
        placement="right"
        :title="$t('添加\u007b0\u007d（可拖拽到画布）', [meta.label])"
      >
        <button
          type="button"
          draggable="true"
          :aria-label="$t('添加\u007b0\u007d', [meta.label])"
          @click="addNode(kind)"
          @dragstart="onLegendDragStart($event, kind)"
        >
          <i :class="`legend-shape ${flowNodeLegendShape(kind)}`" />
          <span>{{ meta.label }}</span>
        </button>
      </a-tooltip>
      <a-tooltip placement="right" :title="$t('添加参与者泳道（点击即添加，与其它图例一致）')">
        <button type="button" :aria-label="$t('添加参与者泳道')" @click="addLaneDirect">
          <i class="legend-shape legend-shape--lane" />
          <span>{{ $t('泳道') }}</span>
        </button>
      </a-tooltip>
      <div class="flow-canvas-tool-rail-divider" />
      <span class="flow-canvas-tool-rail-title">{{ $t('图例') }}</span>
      <div class="flow-canvas-rail-legend-row">
        <i class="legend-shape legend-shape--lane" />
        <span>{{ $t('泳道 = 参与者') }}</span>
      </div>
      <div class="flow-canvas-rail-legend-row">
        <i class="legend-shape legend-shape--edge" />
        <span>{{ $t('流转 = 行为') }}</span>
      </div>
      <p class="flow-canvas-rail-legend-note">{{ $t('泳道代表参与者（订单、客户、承运方等）；所有元素都在泳道内——未指定参与者的元素进入「未归属」泳道。图例中的「对象」节点代表被流转/被处理的对象；任务、状态、事件等节点描述参与者做的事情与对象的状态变化；流转表示它们之间的行为。') }}</p>
      <div class="flow-canvas-tool-rail-divider" />
      <a-tooltip placement="right" :title="$t('自动布局')">
        <button type="button" :aria-label="$t('自动布局')" @click="relayout">
          <AimOutlined />
          <span>{{ $t('布局') }}</span>
        </button>
      </a-tooltip>
      <a-tooltip placement="right" :title="$t('撤销')">
        <button type="button" :disabled="!undoStack.length" :aria-label="$t('撤销')" @click="undo">
          <UndoOutlined />
          <span>{{ $t('撤销') }}</span>
        </button>
      </a-tooltip>
      <a-tooltip placement="right" :title="$t('重做')">
        <button type="button" :disabled="!redoStack.length" :aria-label="$t('重做')" @click="redo">
          <RedoOutlined />
          <span>{{ $t('重做') }}</span>
        </button>
      </a-tooltip>
    </div>

    <div
      v-if="isEditing && showLaneAdder"
      class="flow-canvas-lane-adder"
    >
      <a-input
        v-model:value="newLaneName"
        size="small"
        :placeholder="$t('泳道名称，例如 客户')"
        @press-enter="addLane"
      />
      <a-button size="small" type="primary" :aria-label="$t('确认添加泳道')" @click="addLane"> {{ $t('添加') }} </a-button>
    </div>

    <div
      v-if="isEditing && contextMenu.open"
      class="flow-canvas-context-menu"
      :style="{ left: `${contextMenu.x}px`, top: `${contextMenu.y}px` }"
      @click.stop
    >
      <template v-if="contextMenu.kind === 'node'">
        <button type="button" class="danger" @click="runContextAction('delete-node')">
          <DeleteOutlined /> {{ $t('删除节点') }} </button>
      </template>
      <template v-else-if="contextMenu.kind === 'edge'">
        <button type="button" class="danger" @click="runContextAction('delete-edge')">
          <DeleteOutlined /> {{ $t('删除流转') }} </button>
      </template>
      <template v-else-if="contextMenu.kind === 'lane'">
        <button type="button" @click="runContextAction('rename-lane')">
          <EditOutlined /> {{ $t('重命名泳道') }} </button>
        <button type="button" class="danger" @click="runContextAction('delete-lane')">
          <DeleteOutlined /> {{ $t('删除泳道') }} </button>
      </template>
      <template v-else>
        <span class="flow-canvas-context-menu-title">{{ $t('在此添加') }}</span>
        <button
          v-for="(meta, kind) in FLOW_NODE_KINDS"
          :key="kind"
          type="button"
          @click="runContextAction(kind)"
        >
          <i :class="`flow-node-kind-dot flow-node-kind-dot--${meta.tone}`" />
          {{ meta.label }}
        </button>
        <button type="button" @click="runContextAction('add-lane')">
          <PlusOutlined /> {{ $t('添加泳道') }} </button>
      </template>
    </div>

    <div
      v-if="!isEditing && localNodes.length"
      class="flow-canvas-legend"
      :aria-label="$t('流程图形图例')"
    >
      <header>{{ $t('图例') }}</header>
      <!-- 与编辑模式「添加节点」调色板同序同口径（FLOW_NODE_KINDS 顺序），不漏任何节点类型 -->
      <div class="flow-canvas-legend-row">
        <i class="legend-shape legend-shape--activity" />
        <span>{{ $t('任务（业务动作）') }}</span>
      </div>
      <div class="flow-canvas-legend-row">
        <i class="legend-shape legend-shape--state" />
        <span>{{ $t('状态（属于某个对象）') }}</span>
      </div>
      <div class="flow-canvas-legend-row">
        <i class="legend-shape legend-shape--event" />
        <span>{{ $t('事件') }}</span>
      </div>
      <div class="flow-canvas-legend-row">
        <i class="legend-shape legend-shape--gateway" />
        <span>{{ $t('判断（分支/合并）') }}</span>
      </div>
      <div class="flow-canvas-legend-row">
        <i class="legend-shape legend-shape--startend" />
        <span>{{ $t('开始 / 结束') }}</span>
      </div>
      <div class="flow-canvas-legend-row">
        <i class="legend-shape legend-shape--participant" />
        <span>{{ $t('对象（被流转/被处理）') }}</span>
      </div>
      <div class="flow-canvas-legend-row">
        <i class="legend-shape legend-shape--lane" />
        <span>{{ $t('泳道（参与者）') }}</span>
      </div>
      <div class="flow-canvas-legend-row">
        <i class="legend-shape legend-shape--edge" />
        <span>{{ $t('流转（动作 / 条件）') }}</span>
      </div>
      <p>{{ $t('泳道 = 参与者（订单、客户、承运方等）；节点 = 任务、判断、状态、事件与被流转的对象；流转 = 它们之间的行为。节点与流转都能沉淀为本体对象、状态属性与关系。') }}</p>
    </div>

    <div
      v-if="!localNodes.length && !laneNames.length"
      class="flow-canvas-empty"
      :class="{ 'flow-canvas-empty--editing': isEditing }"
    >
      <i class="flow-canvas-empty-icon"><ApartmentOutlined /></i>
      <span>{{ $t('业务流程画布') }}</span>
      <strong>{{ isEditing ? $t('画布还没有节点') : $t('该流程还没有节点') }}</strong>
      <p>{{ isEditing ? $t('从左侧“节点”调色板点击或拖拽添加任务、状态、事件、判断，再把它们连线成流转。') : $t('点击右上角“编辑”手动维护流程，或在 AI 对话框中让 AI 从文档中提取业务流程。') }}</p>
      <p
        v-if="!isEditing"
        class="flow-canvas-empty-hint"
      > {{ $t('泳道 = 参与者（订单、客户、承运方等）；节点 = 任务、判断、状态、事件与被流转的对象；流转 = 它们之间的行为。') }} </p>
    </div>

    <div
      v-else
      ref="flowCanvasRef"
      class="flow-canvas-vueflow"
      @dblclick="onCanvasDoubleClick"
      @dragover.prevent
      @drop.prevent="onLegendDrop"
    >
      <VueFlow
        :nodes="vfNodes"
        :edges="vfEdges"
        :min-zoom="0.35"
        :max-zoom="1.6"
        :nodes-draggable="isEditing"
        :nodes-connectable="isEditing"
        :elements-selectable="isEditing"
        :delete-key-code="null"
        :snap-to-grid="isEditing"
        :snap-grid="[8, 8]"
        :zoom-on-double-click="false"
        :connection-mode="ConnectionMode.Loose"
        :connection-line-options="{ type: ConnectionLineType.Bezier, markerEnd: MarkerType.ArrowClosed }"
        :elevate-nodes-on-select="false"
        @pane-ready="handlePaneReady"
        @connect="onConnect"
        @connect-start="onConnectStart"
        @connect-end="onConnectEnd"
        @node-click="onNodeClick"
        @edge-click="onEdgeClick"
        @pane-click="onPaneClick"
        @node-context-menu="onNodeContextMenu"
        @edge-context-menu="onEdgeContextMenu"
        @pane-context-menu="onPaneContextMenu"
        @node-drag-start="onNodeDragStart"
        @node-drag="onNodeDragAlign"
        @node-drag-stop="onNodeDragStop"
      >
        <template #node-flow-lane="{ data }">
          <div
            class="flow-lane"
            :class="{ 'flow-lane--unassigned': data.isUnassigned, 'flow-lane--editable': isEditing, 'flow-lane--selected': data.selected }"
            :style="{ width: `${data.width || 420}px`, height: `${data.height || 220}px` }"
            @dblclick.stop="!data.isUnassigned && startLaneLabelEdit(data.name)"
          >
            <!-- 泳道自定义缩放：选中泳道时出现 8 向手柄，拖拽调整泳道大小 -->
            <div
              v-if="isEditing && data.selected"
              class="flow-lane-resizer"
              :aria-label="$t('泳道缩放控制')"
            >
              <i
                v-for="handle in LANE_RESIZE_HANDLES"
                :key="handle"
                :class="`flow-lane-resize-handle flow-lane-resize-handle--${handle}`"
                :aria-label="$t('缩放泳道 \u007b0\u007d', [handle])"
                @mousedown.stop="startLaneResize($event, handle, data.name)"
                @mouseup.stop
                @click.stop
              />
            </div>
            <header>
              <input
                v-if="isEditing && editingLaneName === data.name"
                ref="flowLaneNameInputRef"
                v-model="editingLaneValue"
                class="flow-lane-name-input"
                @click.stop
                @dblclick.stop
                @keydown.enter.prevent="commitLaneLabel"
                @keydown.esc.prevent="cancelLaneLabel"
                @blur="commitLaneLabel"
              >
              <span v-else>{{ data.name }}</span>
              <em v-if="!data.isUnassigned">{{ $t('参与者') }}</em>
            </header>
          </div>
        </template>
        <template #node-flow-node="{ data }">
          <div
            class="flow-node-wrap"
            :class="{ 'flow-node-wrap--selected': data.selected }"
            @dblclick.stop="startNodeLabelEdit(data.node)"
          >
            <!-- 四向连接点：挂在不旋转的外层容器上，永远位于节点包围盒四边中点。
                 判断节点（菱形）铺满包围盒后，四个尖角正好落在四边中点，连线即从尖角进出（业界惯例） -->
            <Handle
              id="top"
              type="source"
              :position="Position.Top"
              class="flow-node-handle"
            />
            <Handle
              id="right"
              type="source"
              :position="Position.Right"
              class="flow-node-handle"
            />
            <Handle
              id="bottom"
              type="source"
              :position="Position.Bottom"
              class="flow-node-handle"
            />
            <Handle
              id="left"
              type="source"
              :position="Position.Left"
              class="flow-node-handle"
            />
            <div class="flow-node" :class="`flow-node--${data.kindTone}`">
              <span class="flow-node-kind">
                <i :class="`flow-node-kind-dot flow-node-kind-dot--${data.kindTone}`" />
                {{ data.kindLabel }}
              </span>
              <input
                v-if="data.editingLabel"
                ref="flowNodeLabelInputRef"
                v-model="editingLabelValue"
                class="flow-node-label-input"
                @click.stop
                @dblclick.stop
                @keydown.enter.prevent="commitNodeLabel"
                @keydown.esc.prevent="cancelNodeLabel"
                @blur="commitNodeLabel"
              >
              <strong
                v-else
                class="flow-node-name"
              >
                {{ data.node.name }}
              </strong>
              <em
                v-if="data.node.actor"
                class="flow-node-actor"
              >
                {{ data.node.actor }}
              </em>
            </div>
          </div>
        </template>
        <template
          #edge-flow-edge="edgeProps"
        >
          <BaseEdge
            :id="edgeProps.id"
            :path="edgeBezierPath(edgeProps)"
            :style="edgeVisualStyle(edgeProps.data)"
            :marker-end="edgeProps.markerEnd"
          />
          <EdgeLabelRenderer>
            <div
              class="flow-edge-label"
              :style="edgeLabelStyle(edgeProps)"
              @click.stop="selectEdgeByClick(edgeProps.data?.edge)"
              @dblclick.stop="startEdgeLabelEdit(edgeProps.data?.edge)"
            >
              <input
                v-if="isEditing && editingEdgeId === edgeProps.id"
                ref="flowEdgeLabelInputRef"
                v-model="editingEdgeLabelValue"
                class="flow-edge-label-input"
                @click.stop
                @dblclick.stop
                @keydown.enter.prevent="commitEdgeLabel"
                @keydown.esc.prevent="cancelEdgeLabel"
                @blur="commitEdgeLabel"
              >
              <span
                v-else-if="edgeProps.data?.edge?.label"
                class="flow-edge-label-text"
                :style="{ color: edgeProps.data?.stroke }"
              >
                {{ edgeProps.data.edge.label }}
              </span>
              <!-- 编辑模式下未命名的流转给出命名提示：双击可写判断条件 / 关系名称 / 动作名称 -->
              <span
                v-else-if="isEditing"
                class="flow-edge-label-hint"
              > {{ $t('双击添加条件/动作') }} </span>
            </div>
          </EdgeLabelRenderer>
        </template>
        <Controls />
      </VueFlow>
    </div>

    <!-- 泳道插入快捷按钮：最前面 / 缝隙中间 / 末尾（类似 TODO 看板列），点击即在对应位置插入新泳道 -->
    <div
      v-if="isEditing && laneDividerButtons.length"
      class="flow-canvas-lane-insert-layer"
      :aria-label="$t('泳道插入')"
    >
      <a-tooltip
        v-for="button in laneDividerButtons"
        :key="button.key"
        :title="button.kind === 'head' ? $t('在最前面添加泳道') : button.kind === 'end' ? $t('在末尾添加泳道') : $t('在此处插入泳道')"
      >
        <button
          type="button"
          class="flow-canvas-lane-insert"
          :class="{ 'flow-canvas-lane-insert--end': button.kind !== 'mid' }"
          :style="{ left: `${button.x}px`, top: `${button.y}px` }"
          :aria-label="button.kind === 'head' ? $t('在最前面添加泳道') : button.kind === 'end' ? $t('在末尾添加泳道') : $t('在此处插入泳道')"
          @mousedown.stop
          @click.stop="insertLaneAt(button.insertIndex)"
        >
          <PlusOutlined />
        </button>
      </a-tooltip>
    </div>

    <!-- 拖拽对齐辅助线：拖动节点时与其它节点/泳道的边缘、中心对齐显示参考线，等距时显示间距徽标 -->
    <div
      v-if="isEditing && (alignGuides.vertical.length || alignGuides.horizontal.length || alignGuides.spacing.length)"
      class="flow-canvas-align-layer"
      aria-hidden="true"
    >
      <i
        v-for="(line, index) in alignGuides.vertical"
        :key="`v${index}`"
        class="flow-canvas-align-line flow-canvas-align-line--v"
        :style="{ left: `${line.x}px`, top: `${line.y1}px`, height: `${line.y2 - line.y1}px` }"
      />
      <i
        v-for="(line, index) in alignGuides.horizontal"
        :key="`h${index}`"
        class="flow-canvas-align-line flow-canvas-align-line--h"
        :style="{ left: `${line.x1}px`, top: `${line.y}px`, width: `${line.x2 - line.x1}px` }"
      />
      <span
        v-for="(pill, index) in alignGuides.spacing"
        :key="`s${index}`"
        class="flow-canvas-align-spacing"
        :style="{ left: `${pill.x}px`, top: `${pill.y}px` }"
      >{{ pill.label }}</span>
    </div>

    <!-- 流程画布说明：与本体建模/知识资产的关联、系统用法、重要性与建模方法、实例流程 -->
    <FlowCanvasGuideModal :open="guideOpen" @close="guideOpen = false" />
  </div>
</template>

<style scoped>
.knowledge-flow-canvas {
  position: relative;
  width: 100%;
  height: 100%;
  min-height: 0;
  display: flex;
  flex-direction: column;
  overflow: hidden;
  /* 画布背景与本体图谱统一：白底 + 20px 间距的小灰点阵（稀疏柔和，X6 dot 网格同色 #e2e8f0） */
  background: radial-gradient(circle, #e2e8f0 0.8px, transparent 1.2px);
  background-color: #ffffff;
  background-size: 20px 20px;
}

/* 画布工具栏分段（不做通栏）：左侧流程名称一块，右侧按钮一块，中间留白且不拦截画布操作 */
.flow-canvas-toolbar {
  position: absolute;
  top: 10px;
  left: 12px;
  right: 12px;
  z-index: 5;
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  pointer-events: none;
}

.flow-canvas-toolbar-title,
.flow-canvas-toolbar-actions {
  pointer-events: auto;
  border: 1px solid #e2e8f0;
  border-radius: 10px;
  background: rgba(255, 255, 255, .96);
  box-shadow: 0 1px 3px rgba(15, 23, 42, .06);
}

.flow-canvas-toolbar-title {
  min-width: 0;
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 6px 12px;
}

.flow-canvas-toolbar-title strong {
  color: #0f172a;
  font-size: 14px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.flow-canvas-name-input {
  width: 220px;
}

/* 流程名称块里的流程切换下拉（显示当前流程名，下拉切换） */
.flow-canvas-flow-switch {
  width: 200px;
}

/* 自动保存状态指示（编辑模式工具栏） */
.flow-canvas-save-state {
  flex: none;
  padding: 0 8px;
  border-radius: 999px;
  background: #ecfdf5;
  color: #047857;
  font-size: 11px;
  font-style: normal;
  font-weight: 700;
  line-height: 18px;
}

.flow-canvas-save-state--error {
  background: #fef2f2;
  color: #b91c1c;
}

.flow-canvas-toolbar-actions {
  flex: none;
  display: inline-flex;
  align-items: center;
  gap: 2px;
  padding: 4px 6px;
}

/* 泳道插入快捷按钮层：定位在相邻泳道分隔带中点/末尾，不拦截画布其余交互 */
.flow-canvas-lane-insert-layer {
  position: absolute;
  inset: 0;
  z-index: 7;
  pointer-events: none;
}

.flow-canvas-lane-insert {
  position: absolute;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 20px;
  height: 20px;
  padding: 0;
  border: 1px solid #c7d2fe;
  border-radius: 50%;
  background: #eef2ff;
  color: #4f46e5;
  cursor: pointer;
  pointer-events: auto;
  transform: translate(-50%, -50%);
  box-shadow: 0 2px 6px rgba(79, 70, 229, .18);
  transition: transform .12s ease, background .12s ease;
}

.flow-canvas-lane-insert:hover {
  transform: translate(-50%, -50%) scale(1.18);
  background: #e0e7ff;
}

.flow-canvas-lane-insert .anticon {
  font-size: 11px;
}

.flow-canvas-lane-insert--end {
  border-style: dashed;
  background: rgba(255, 255, 255, .96);
  color: #64748b;
}

/* ── 拖拽对齐辅助线（Figma/draw.io 风格：玫瑰红对齐线 + 等距间距徽标，屏幕坐标渲染、缩放不变形）── */
.flow-canvas-align-layer {
  position: absolute;
  inset: 0;
  z-index: 9;
  pointer-events: none;
}
.flow-canvas-align-line {
  position: absolute;
  display: block;
  background: #f43f5e;
  box-shadow: 0 0 4px rgba(244, 63, 94, .35);
}
.flow-canvas-align-line--v { width: 1px; }
.flow-canvas-align-line--h { height: 1px; }
.flow-canvas-align-spacing {
  position: absolute;
  transform: translate(-50%, -50%);
  padding: 1px 6px;
  border-radius: 999px;
  background: #f43f5e;
  color: #fff;
  font-size: 10px;
  font-weight: 700;
  line-height: 16px;
  white-space: nowrap;
  box-shadow: 0 1px 3px rgba(244, 63, 94, .35);
}

/* ── 画布常驻工具条（类似本体建模画布）── */
.flow-canvas-tool-rail {
  position: absolute;
  top: 62px;
  left: 12px;
  z-index: 6;
  display: flex;
  flex-direction: column;
  gap: 4px;
  width: 148px;
  padding: 8px;
  border: 1px solid #e2e8f0;
  border-radius: 10px;
  background: rgba(255, 255, 255, .98);
  box-shadow: 0 8px 24px rgba(15, 23, 42, .1);
}

.flow-canvas-tool-rail-title {
  padding: 0 6px 2px;
  color: #94a3b8;
  font-size: 10px;
  font-weight: 700;
}

.flow-canvas-tool-rail button {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  width: 100%;
  height: 28px;
  padding: 0 8px;
  border: 1px solid transparent;
  border-radius: 7px;
  background: transparent;
  color: #334155;
  cursor: pointer;
  font-size: 12px;
  text-align: left;
}

.flow-canvas-tool-rail button:hover:not(:disabled) {
  border-color: #c7d2fe;
  background: #eef2ff;
  color: #4338ca;
}

.flow-canvas-tool-rail button:disabled {
  opacity: .45;
  cursor: not-allowed;
}

.flow-canvas-tool-rail button .anticon {
  font-size: 13px;
}

.flow-canvas-tool-rail-divider {
  height: 1px;
  margin: 2px 4px;
  background: #eef2f7;
}

/* 工具条内的图例行：形状 + 简短语义，与添加按钮同源（图例即形状） */
.flow-canvas-rail-legend-row {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 1px 8px;
  color: #64748b;
  font-size: 11px;
  line-height: 20px;
}

.flow-canvas-rail-legend-note {
  margin: 2px 4px 0;
  padding: 0 4px;
  color: #94a3b8;
  font-size: 10px;
  line-height: 15px;
}

.flow-canvas-lane-adder {
  position: absolute;
  top: 62px;
  left: 172px;
  z-index: 7;
  display: flex;
  gap: 6px;
  padding: 8px;
  border: 1px solid #e2e8f0;
  border-radius: 10px;
  background: rgba(255, 255, 255, .98);
  box-shadow: 0 8px 24px rgba(15, 23, 42, .1);
}

.flow-canvas-lane-adder .ant-input {
  width: 200px;
}

/* ── 画布右键菜单 ── */
.flow-canvas-context-menu {
  position: fixed;
  z-index: 60;
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 148px;
  padding: 6px;
  border: 1px solid #e2e8f0;
  border-radius: 10px;
  background: #fff;
  box-shadow: 0 12px 32px rgba(15, 23, 42, .16);
}

.flow-canvas-context-menu button {
  display: flex;
  align-items: center;
  gap: 8px;
  height: 30px;
  padding: 0 10px;
  border: 0;
  border-radius: 7px;
  background: transparent;
  color: #334155;
  cursor: pointer;
  font-size: 12px;
  text-align: left;
}

.flow-canvas-context-menu button:hover {
  background: #f1f5f9;
}

.flow-canvas-context-menu button.danger {
  color: #b91c1c;
}

.flow-canvas-context-menu button.danger:hover {
  background: #fef2f2;
}

.flow-canvas-context-menu-title {
  padding: 2px 10px 4px;
  color: #94a3b8;
  font-size: 10px;
  font-weight: 700;
}

/* ── 图例 ── */
.flow-canvas-legend {
  position: absolute;
  left: 12px;
  bottom: 12px;
  z-index: 6;
  display: grid;
  gap: 6px;
  width: 210px;
  padding: 10px 12px;
  border: 1px solid #e2e8f0;
  border-radius: 10px;
  background: rgba(255, 255, 255, .97);
  box-shadow: 0 8px 24px rgba(15, 23, 42, .1);
}

.flow-canvas-legend header {
  color: #0f172a;
  font-size: 12px;
  font-weight: 800;
}

.flow-canvas-legend-row {
  display: flex;
  align-items: center;
  gap: 8px;
  color: #475569;
  font-size: 11px;
  line-height: 16px;
}

.flow-canvas-legend p {
  margin: 4px 0 0;
  color: #94a3b8;
  font-size: 10px;
  line-height: 15px;
}

.legend-shape {
  flex: none;
  width: 22px;
  height: 14px;
  display: inline-block;
  box-sizing: border-box;
}

.legend-shape--startend {
  border: 1.5px solid #34d399;
  border-radius: 999px;
  background: #f0fdf4;
}

.legend-shape--activity {
  border: 1.5px solid #818cf8;
  border-radius: 4px;
  background: #f7f8ff;
}

.legend-shape--gateway {
  width: 14px;
  height: 14px;
  margin: 0 4px;
  border: 1.5px solid #a78bfa;
  background: #f1e7ff;
  transform: rotate(45deg);
  border-radius: 0; /* 与画布上的判断节点一致：菱形保持尖角 */
}

.legend-shape--state {
  border: 1.5px solid #f59e0b;
  border-radius: 999px;
  background: #fffbeb;
}

.legend-shape--event {
  border: 1.5px solid #06b6d4;
  border-radius: 4px;
  background: #f0fdff;
}

.legend-shape--participant {
  border: 1.5px solid #34d399;
  border-radius: 4px;
  background: #f2fdf6;
}

.legend-shape--lane {
  border: 1.5px dashed #94a3b8;
  border-radius: 4px;
  background: #e8edf4;
}

.legend-shape--edge {
  border: 0;
  background: transparent;
  position: relative;
}

.legend-shape--edge::after {
  content: '';
  position: absolute;
  top: 50%;
  left: 0;
  right: 2px;
  height: 0;
  border-top: 1.5px solid #64748b;
}

.legend-shape--edge::before {
  content: '';
  position: absolute;
  top: 50%;
  right: 0;
  width: 0;
  height: 0;
  border-top: 4px solid transparent;
  border-bottom: 4px solid transparent;
  border-left: 6px solid #64748b;
  transform: translateY(-50%);
}

.flow-canvas-editor-panel {
  position: absolute;
  top: 62px;
  right: 12px;
  z-index: 6;
  width: 292px;
  display: grid;
  gap: 10px;
  max-height: calc(100% - 84px);
  padding: 12px;
  border: 1px solid #e2e8f0;
  border-radius: 10px;
  background: rgba(255, 255, 255, .98);
  box-shadow: 0 8px 24px rgba(15, 23, 42, .1);
  overflow-y: auto;
}

.flow-canvas-editor-panel header {
  display: flex;
  align-items: center;
  justify-content: space-between;
}

.flow-canvas-editor-panel header strong {
  color: #0f172a;
  font-size: 13px;
}

.flow-canvas-editor-panel label {
  display: grid;
  gap: 4px;
}

.flow-canvas-editor-panel label > span {
  color: #64748b;
  font-size: 11px;
  font-weight: 700;
}

.flow-canvas-editor-hint {
  margin: 0;
  color: #94a3b8;
  font-size: 11px;
  line-height: 16px;
}

/* 流转连接点切换：起点/终点两列并排，连接点只随用户手动调整变化 */
.flow-edge-handle-row {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 8px;
}

/* 判断节点：决策规则沉淀预览（§17 口径透明化） */
.flow-canvas-rule-preview {
  display: grid;
  gap: 4px;
  padding: 8px;
  border-radius: 8px;
  background: #f8fafc;
}

.flow-canvas-rule-name {
  margin: 0;
  color: #0f172a;
  font-size: 12px;
  font-weight: 700;
}

.flow-canvas-rule-conditions {
  margin: 0;
  padding-left: 16px;
  color: #475569;
  font-size: 11px;
  line-height: 18px;
}

.flow-canvas-rule-condition--empty {
  color: #b45309;
}

/* 线条颜色选择：预置色板 + 取色器 + 恢复默认 */
.flow-edge-color-row {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
}

.flow-edge-color-swatch {
  width: 20px;
  height: 20px;
  padding: 0;
  border: 2px solid #fff;
  border-radius: 50%;
  box-shadow: 0 0 0 1px #dbe3ee;
  cursor: pointer;
  transition: transform .12s ease, box-shadow .12s ease;
}

.flow-edge-color-swatch:hover {
  transform: scale(1.12);
}

.flow-edge-color-swatch--active {
  box-shadow: 0 0 0 2px #6366f1;
}

.flow-edge-color-picker {
  width: 30px;
  height: 22px;
  padding: 0;
  border: 1px solid #dbe3ee;
  border-radius: 6px;
  background: #fff;
  cursor: pointer;
}

.flow-canvas-lane-list {
  display: grid;
  gap: 6px;
}

.flow-canvas-lane-row {
  display: flex;
  align-items: center;
  gap: 6px;
}

/* 项目级共享参与者徽标 */
.flow-canvas-lane-shared {
  flex: none;
  padding: 0 6px;
  border: 1px solid #c7d2fe;
  border-radius: 999px;
  background: #eef2ff;
  color: #4f46e5;
  font-size: 10px;
  font-style: normal;
  font-weight: 700;
  line-height: 16px;
  white-space: nowrap;
  cursor: help;
}

.flow-canvas-lane-unassigned {
  flex: 1;
  color: #94a3b8;
  font-size: 12px;
}

.flow-canvas-lane-add {
  display: grid;
  gap: 6px;
}

.flow-canvas-lane-add-label {
  color: #64748b;
  font-size: 11px;
  font-weight: 700;
}

.flow-canvas-lane-add-new {
  display: flex;
  gap: 6px;
}

.flow-canvas-lane-add-new .ant-input {
  flex: 1;
  min-width: 0;
}

.flow-canvas-vueflow {
  position: absolute;
  inset: 0;
}

.flow-canvas-empty {
  position: absolute;
  inset: 96px 0 40px;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 10px;
  padding: 48px;
  text-align: center;
  pointer-events: none;
}

/* 编辑模式下避开左侧节点调色板与右侧属性面板，居中且不拥挤 */
.flow-canvas-empty--editing {
  left: 196px;
  right: 320px;
}

.flow-canvas-empty-icon {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 64px;
  height: 64px;
  margin-bottom: 10px;
  border-radius: 18px;
  background: #eef2ff;
  color: #6366f1;
  font-size: 30px;
}

.flow-canvas-empty span {
  color: #6366f1;
  font-size: 13px;
  font-weight: 800;
  letter-spacing: 2px;
}

.flow-canvas-empty strong {
  color: #0f172a;
  font-size: 20px;
}

.flow-canvas-empty p {
  max-width: 560px;
  margin: 0;
  color: #64748b;
  font-size: 13px;
  line-height: 22px;
}

.flow-canvas-empty-hint {
  color: #94a3b8;
  font-size: 12px;
}

/* ── 泳道 ── */
/* 查看模式泳道不拦截事件；编辑模式可拖动泳道、右键操作、双击改名 */
.flow-canvas-view :deep(.vue-flow__node-flow-lane) {
  pointer-events: none;
}

.flow-lane {
  width: 100%;
  height: 100%;
  display: block;
  border: 1px dashed #c7d2e0;
  border-radius: 12px;
  background: #e8edf4;
}

.flow-lane--editable {
  cursor: grab;
}

.flow-lane--unassigned {
  border-color: #e2e8f0;
  background: #f1f5f9;
}

/* 泳道选中态：点击泳道即选中高亮；拖动过程中样式保持并加深（主流流程工具的选中反馈） */
.flow-lane--selected {
  border-style: solid;
  border-color: #6366f1;
  background: #eef2ff;
  box-shadow: inset 0 0 0 1px rgba(99, 102, 241, .10), 0 0 0 2px rgba(99, 102, 241, .14);
}

/* 拖动中的泳道：Vue Flow 会给节点外层加 .dragging，此处给泳道更强的悬浮反馈 */
:deep(.vue-flow__node-flow-lane.dragging) .flow-lane {
  border-color: #6366f1;
  background: #e0e7ff;
  box-shadow: 0 12px 28px rgba(79, 70, 229, .22);
  cursor: grabbing;
}

/* ── 泳道自定义缩放手柄 ── */
.flow-lane-resizer {
  position: absolute;
  inset: 0;
  z-index: 3;
  pointer-events: none;
}

.flow-lane-resize-handle {
  position: absolute;
  width: 10px;
  height: 10px;
  border: 2px solid #fff;
  border-radius: 999px;
  background: #6366f1;
  pointer-events: all;
  box-shadow: 0 1px 3px rgba(15, 23, 42, .25);
}

.flow-lane-resize-handle--nw { top: -6px; left: -6px; cursor: nwse-resize; }
.flow-lane-resize-handle--n { top: -6px; left: 50%; transform: translateX(-50%); cursor: ns-resize; }
.flow-lane-resize-handle--ne { top: -6px; right: -6px; cursor: nesw-resize; }
.flow-lane-resize-handle--e { top: 50%; right: -6px; transform: translateY(-50%); cursor: ew-resize; }
.flow-lane-resize-handle--se { bottom: -6px; right: -6px; cursor: nwse-resize; }
.flow-lane-resize-handle--s { bottom: -6px; left: 50%; transform: translateX(-50%); cursor: ns-resize; }
.flow-lane-resize-handle--sw { bottom: -6px; left: -6px; cursor: nesw-resize; }
.flow-lane-resize-handle--w { top: 50%; left: -6px; transform: translateY(-50%); cursor: ew-resize; }

.flow-lane header {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 8px 12px;
  border-bottom: 1px solid #dbe3ee;
  background: rgba(255, 255, 255, .82);
  border-radius: 12px 12px 0 0;
  cursor: default;
}

.flow-lane header span {
  color: #0f172a;
  /* 参与者（泳道）是流程的主体，名称字号明显大于节点内容 */
  font-size: 17px;
  font-weight: 800;
  line-height: 24px;
  letter-spacing: .01em;
}

.flow-lane header em {
  padding: 0 7px;
  border-radius: 999px;
  background: #eef2ff;
  color: #4f46e5;
  font-size: 10px;
  font-style: normal;
  font-weight: 700;
  line-height: 16px;
}

.flow-lane-name-input {
  min-width: 0;
  width: 220px;
  padding: 1px 8px;
  border: 1px solid #6366f1;
  border-radius: 6px;
  outline: none;
  color: #0f172a;
  font-size: 16px;
  font-weight: 800;
  line-height: 22px;
  background: #fff;
  box-shadow: 0 0 0 3px rgba(99, 102, 241, .14);
}

/* ── 流程节点（参照主流流程图工具：自适应宽度、层次分明的字号、悬停显式连接点）── */
/* 节点外层：不旋转的容器，四向连接点固定挂在包围盒四边中点上 */
.flow-node-wrap {
  position: relative;
  width: 100%;
  height: 100%;
}

.flow-node {
  position: relative;
  width: 100%;
  height: 100%;
  box-sizing: border-box;
  display: grid;
  align-content: center;
  gap: 3px;
  padding: 8px 12px;
  border: 1px solid #e2e8f0;
  border-radius: 10px;
  background: #fff;
  box-shadow: 0 1px 2px rgba(15, 23, 42, .05);
  cursor: grab;
  transition: box-shadow .12s ease, border-color .12s ease;
}

.flow-node:hover {
  box-shadow: 0 3px 10px rgba(15, 23, 42, .12);
}

/* 选中态画在“节点”盒子上：普通节点是圆角矩形圈，判断节点整体旋转后圈会跟随菱形轮廓 */
.flow-node-wrap--selected .flow-node {
  outline: 2px solid #6366f1;
  outline-offset: 1px;
}

.flow-node--activity { border-color: #c7d2fe; background: #f7f8ff; }
.flow-node--state { border-color: #fde68a; background: #fffbeb; border-radius: 999px; }
.flow-node--event { border-color: #a5f3fc; background: #f0fdff; }
.flow-node--gateway {
  /* 菱形铺满节点包围盒（inset:0）：旋转 45° 后四个尖角恰好落在四边中点，
     与四向连接点的位置重合，连线从尖角进出（bpmn.js / draw.io 同款几何） */
  position: absolute;
  inset: 0;
  width: auto;
  height: auto;
  padding: 4px;
  border-color: #a78bfa;
  background: linear-gradient(135deg, #faf5ff 0%, #f1e7ff 100%);
  border-radius: 0; /* 保持尖角，判断节点的辨识度正来自棱角 */
  transform: rotate(45deg);
  align-items: center;
  justify-items: center;
  box-shadow: none;
}

.flow-node--gateway:hover {
  box-shadow: 0 6px 14px rgba(124, 58, 237, .18);
}

.flow-node--start,
.flow-node--end {
  justify-items: center;
  border-color: #a7f3d0;
  background: #f0fdf4;
  border-radius: 999px;
}

/* 开始/结束节点：胶囊本身就是开始/结束符号，只显示名称、单行垂直居中——不再空荡、不再上下不平衡 */
.flow-node--start .flow-node-kind,
.flow-node--end .flow-node-kind,
.flow-node--start .flow-node-actor,
.flow-node--end .flow-node-actor {
  display: none;
}
.flow-node--start .flow-node-name,
.flow-node--end .flow-node-name {
  display: block;
  -webkit-line-clamp: 1;
  max-width: 100%;
  text-align: center;
}

.flow-node--participant { border-color: #bbf7d0; background: #f2fdf6; }

.flow-node-kind {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  color: #64748b;
  font-size: 10px;
  font-weight: 700;
  line-height: 15px;
}

.flow-node-kind-dot {
  width: 7px;
  height: 7px;
  border-radius: 999px;
  background: #94a3b8;
}

.flow-node-kind-dot--activity { background: #6366f1; }
.flow-node-kind-dot--state { background: #d97706; }
.flow-node-kind-dot--event { background: #0891b2; }
.flow-node-kind-dot--gateway { background: #7c3aed; }
.flow-node-kind-dot--start { background: #059669; }
.flow-node-kind-dot--end { background: #be123c; }
.flow-node-kind-dot--participant { background: #047857; }

.flow-node-name {
  color: #0f172a;
  font-size: 13px;
  font-weight: 700;
  line-height: 18px;
  /* 名字较长时折成两行显示，不再单行省略截断 */
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
  white-space: normal;
  word-break: break-all;
}

.flow-node--gateway .flow-node-name {
  transform: rotate(-45deg);
  max-width: 52px; /* 120×120 菱形内接正矩形约 60px，留边后文字不压到棱边 */
  font-size: 12px;
  text-align: center;
  white-space: normal;
}

.flow-node-actor {
  color: #64748b;
  font-size: 11px;
  font-style: normal;
  line-height: 15px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.flow-node-label-input {
  width: 100%;
  min-width: 0;
  padding: 2px 6px;
  border: 1px solid #6366f1;
  border-radius: 6px;
  outline: none;
  color: #0f172a;
  font-size: 13px;
  font-weight: 700;
  line-height: 18px;
  background: #fff;
  box-shadow: 0 0 0 3px rgba(99, 102, 241, .14);
}

.flow-node-handle {
  /* 盖在节点内容（含旋转后的判断菱形）之上：连接点必须可点击，
     否则判断节点尖角处的连线起点/终点会被菱形挡住无法拖线 */
  z-index: 5;
  width: 11px;
  height: 11px;
  border: 2px solid #fff;
  background: #6366f1;
  opacity: 0;
  transition: opacity .12s ease, transform .12s ease;
}

/* 编辑模式下判断节点的四个顶点连接点常显（半透明），悬停/选中时完全显示，方便发现连线入口 */
.flow-node-wrap:has(.flow-node--gateway) .flow-node-handle {
  opacity: .45;
}

/* 判断节点：连接点外移到包围盒之外（外移量与箭头长度一致，约 14px 到连接点中心），
   让进出连线与箭头完整可见——否则节点盒的透明边角会盖住连线末段与箭头 */
.flow-node-wrap:has(.flow-node--gateway) .flow-node-handle.vue-flow__handle-top { top: -9px; }
.flow-node-wrap:has(.flow-node--gateway) .flow-node-handle.vue-flow__handle-right { right: -9px; }
.flow-node-wrap:has(.flow-node--gateway) .flow-node-handle.vue-flow__handle-bottom { bottom: -9px; }
.flow-node-wrap:has(.flow-node--gateway) .flow-node-handle.vue-flow__handle-left { left: -9px; }

/* 查看模式不显示连接点；编辑模式悬停/选中时显示（保持 DOM 存在以支撑边锚点） */
.flow-canvas-view .flow-node-handle,
.flow-canvas-view .flow-node-wrap:hover .flow-node-handle,
.flow-canvas-view .flow-node-wrap--selected .flow-node-handle,
.flow-canvas-view .flow-node-wrap:has(.flow-node--gateway) .flow-node-handle {
  opacity: 0;
  pointer-events: none;
}

.flow-node-wrap:hover .flow-node-handle,
.flow-node-wrap--selected .flow-node-handle {
  opacity: 1;
  /* 不覆盖 transform：vue-flow 各方向手柄的 translate 不同（right=+50%、bottom=+50%），
     统一覆盖会导致右/下侧手柄错位 */
}

.flow-node--gateway .flow-node-kind,
.flow-node--gateway .flow-node-label-input {
  transform: rotate(-45deg);
  max-width: 52px;
  text-align: center;
}

/* 判断节点：菱形本身就是判断符号，不再重复显示「判断」类型标签与圆点（更简洁清晰） */
.flow-node--gateway .flow-node-kind {
  display: none;
}

/* 判断节点不重复展示参与者：节点所在的泳道位置已表达归属（业界通用做法） */
.flow-node--gateway .flow-node-actor {
  display: none;
}

/* ── 流转边标签（可双击就地编辑）── */
:deep(.vue-flow__edge-path) {
  cursor: pointer;
}

.flow-edge-label {
  position: absolute;
  z-index: 6;
  cursor: text;
}

.flow-edge-label-text {
  display: inline-block;
  max-width: 180px;
  padding: 2px 8px;
  border: 1px solid #e2e8f0;
  border-radius: 999px;
  background: rgba(255, 255, 255, .96);
  font-size: 11px;
  font-weight: 700;
  line-height: 17px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  box-shadow: 0 1px 2px rgba(15, 23, 42, .06);
}

/* 编辑模式下未命名流转的命名提示（双击写判断条件/关系名称/动作名称） */
.flow-edge-label-hint {
  display: inline-block;
  max-width: 180px;
  padding: 2px 8px;
  border: 1px dashed #c7d2fe;
  border-radius: 999px;
  background: rgba(238, 242, 255, .9);
  color: #6366f1;
  font-size: 11px;
  font-weight: 600;
  line-height: 17px;
  white-space: nowrap;
  pointer-events: none;
}

.flow-edge-label-input {
  width: 160px;
  padding: 2px 8px;
  border: 1px solid #6366f1;
  border-radius: 999px;
  outline: none;
  color: #0f172a;
  font-size: 11px;
  font-weight: 700;
  line-height: 17px;
  background: #fff;
  box-shadow: 0 0 0 3px rgba(99, 102, 241, .14);
}
</style>
