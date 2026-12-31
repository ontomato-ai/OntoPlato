<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import cytoscape from 'cytoscape'
import fcose from 'cytoscape-fcose'
import * as dagre from 'dagre'
import ELK from 'elkjs/lib/elk.bundled.js'
import {
  buildSemanticGraphMetrics,
  buildSemanticInitialPositions,
} from '@/utils/semanticRelationGraphLayout.js'
import { domainStructureChanged } from '@/utils/relationGraphDomainDiff.js'
import { activeGraphEdge, explicitJunctionBinding, isAssociationRecord, relationshipCardinalityBadge } from '../ontology-modeling/relationshipGraphPresentation.js'
import {
  isDashedRelationship,
  isDeferredRelationship,
  isSemanticOnlyRelationship,
} from './workbenchRelationshipDiagnostics.js'
// 纯布局助手（画布与图谱两侧共用）：只把重叠的圆推开，不动其它圆的相对位置。
// 用户二十九次反馈：「某个对象展开后应该动态调整和其他对象的距离，而不是乱糟糟的，而且要尽量保持展开前的相对位置」。
import { relaxCircleOverlaps } from './manualModelingCanvasModel.js'
import {
  WarningOutlined,
  BorderOuterOutlined,
  DeleteOutlined,
  PlusOutlined,
  ReloadOutlined,
  CloudUploadOutlined,
  SelectOutlined,
} from '@ant-design/icons-vue'
import WorkbenchCanvasZoom from './components/WorkbenchCanvasZoom.vue'
import { ontologyLockSummary, resolveOntologyItemLock } from './workbenchOntologyLocks.js'
import { t } from '@/i18n'

cytoscape.use(fcose)

const relationElkLayoutEngine = new ELK()
const RELATION_NODE_SIZE = 44
const RELATION_LAYOUT_NODE_SIZE = 64
const RELATION_SELECTED_NODE_SIZE = 48
const RELATION_FIT_MAX_ZOOM = 1.5
const RELATION_DOMAIN_COMPOUND_MIN_NODE_COUNT = 37
const RELATION_CONNECTION_HANDLE_SIZE = 13
const CONNECTION_HANDLE_GAP = 2
// 进入动画与性能护栏：超过该节点数时跳过淡入动画，只保留高亮标记，
// 避免大图（项目 61 上百对象规模）全量动画导致浏览器卡顿/内存峰值。
const RELATION_ANIMATE_MAX_NODE_COUNT = 140
const RELATION_ENTER_FADE_MS = 480
const RELATION_ENTER_HIGHLIGHT_MS = 1800

const props = defineProps({
  graphData: { type: Object, default: () => ({}) },
  /** 用户 2026-09-29：服务端保存的布局坐标（id → {x,y}）。有值时**尊重用户手动布局**，不再整图重算。 */
  savedPositions: { type: Object, default: () => ({}) },
  /** 用户 2026-09-29：自动保存开关（由父组件持有，关掉后拖动不再发保存请求）。 */
  autoSave: { type: Boolean, default: true },
  domains: { type: Array, default: () => [] },
  highlightedNodeId: { type: String, default: '' },
  /**
   * 宿主正在拖分隔条/改变本组件宽度时置 true（用户八十一次反馈：拖动时右侧画布闪烁/不可见）。
   * 期间本组件**只 `cy.resize()`、不 fit** —— 否则每帧都会排队一次 fit，视野被反复重排。
   */
  suspendResizeFit: { type: Boolean, default: false },
  highlightedRelationId: { type: [String, Number], default: '' },
  highlightedRelationIds: { type: Array, default: () => [] },
  /** 诊断只按原关系键标记连线。 */
  zeroSampleRelationIds: { type: Array, default: () => [] },
  zeroSampleRelationCount: { type: Number, default: 0 },
  zeroSampleRelationsHighlighted: { type: Boolean, default: false },
  dimRelationLabels: { type: Boolean, default: false },
  relationDomainFilter: { type: String, default: '' },
  relationGroupFilter: { type: String, default: '' },
  relationNeighborhoodDepth: { type: Number, default: 0 },
  canEdit: { type: Boolean, default: false },
  showCommands: { type: Boolean, default: true },
  /**
   * 隐藏工具条上的「＋ 新建本体对象」（默认显示）。
   * 手动建模画布用它把入口换成一颗**带文字的「新建对象」**并**直接弹对象编辑框**
   * （用户 2026-10-13："新建对象的方式藏在这里面感觉已经不太合适了，放出来吧，
   *  而且也不需要切换模式了，点击后直接弹出来对象的编辑弹框"）；
   * 关系图谱页照旧保留这个"先切工具再点画布"的入口。
   */
  hideAddNodeTool: { type: Boolean, default: false },
  editTool: { type: String, default: 'select' },
  linkSourceId: { type: String, default: '' },
  affectedClassNames: { type: Array, default: () => [] },
  getDomainColor: { type: Function, default: () => '#64748b' },
  getDomainName: { type: Function, default: () => '' },
  groupLargeGraphsByDomain: { type: Boolean, default: false },
  // 用户 2026-09-30：**「在对象视图中查看」跳转已随「对象视图」一起下线** —— 默认关闭该浮出操作。
  showStructureFocusAction: { type: Boolean, default: false },
  structureFocusLabel: { type: String, default: '在对象视图中查看' },
  relationLayoutMode: { type: String, default: 'smart' },
  objectContextActions: { type: Boolean, default: false },
  initialDomainFrames: { type: Boolean, default: true },
  governanceIssueFlags: { type: Object, default: () => ({}) },
  /**
   * 宿主想要屏幕坐标的节点 id 列表（手动建模画布用它在圈里画属性标签、放展开/收起小按钮）。
   * 图谱只在 pan/zoom/position 变化时报这些节点的 `renderedPosition`（通常几个到几十个，开销可忽略）。
   */
  overlayNodeIds: { type: Array, default: () => [] },
  /**
   * 本体锁清单（与左侧资源树同一个 `ontologyLocks`）。
   * 用户 2026-10-14：「已锁定的对象、属性、业务域等，是否应该在画布、浮框中也有所显示？」
   * ⇒ 被锁的对象节点 / 业务域框在右上角挂一枚「锁」徽标（判定与文案走 `workbenchOntologyLocks.js`）。
   */
  ontologyLocks: { type: Array, default: () => [] },
})

const emit = defineEmits([
  'node-click',
  'node-double-click',
  'relation-click',
  'structure-focus',
  'canvas-click',
  'canvas-empty-click',
  'add-link',
  'delete-target-hover',
  'delete-target-click',
  'layout-change',
  'zoom-change',
  'edit-tool-change',
  'relayout-request',
  'save-layout-request',
  'update:autoSave',
  'domain-frames-change',
  // 画布框选后的批量加/解锁（用户 2026-10-01）：payload = { action: 'lock' | 'unlock', items: [本体对象原始对象] }
  'lock-selection',
  'toggle-zero-sample-relations',
  // 展开态的节点屏幕坐标（宿主在圈里画属性标签用）：payload = { zoom, positions: { id: {x,y} } }
  'viewport-change',
  // 右键：节点 / 关系 / 业务域边框块 / 画布空白（宿主接自己的右键菜单，见手动建模画布）
  'node-contextmenu',
  'edge-contextmenu',
  'domain-contextmenu',
  'canvas-contextmenu',
  // 悬停：宿主用它显示与左侧画布同一张悬停卡
  'node-hover',
  'node-leave',
])

const graphRef = ref(null)
const relationZoom = ref(1)
// 画布框选（cytoscape boxSelectionEnabled）选中的本体对象数量：用于浮出「锁定 / 解锁」操作条
const selectedNodeCount = ref(0)
const structureFocusAction = ref(null)
/**
 * 关系线的悬停简要说明（用户 2026-10-13："鼠标挪上去要有简要的说明解释"）：
 * `{ x, y, label, path, note, semanticOnly, crossDomain }`，坐标为**相对画布容器**的渲染坐标（线的中点）。
 */
const edgeTip = ref(null)
const affectedNodeBadges = ref([])
const governanceNodeBadges = ref([])
const governanceEdgeBadges = ref([])
const relationConnectionHandles = ref([])
/** 被锁对象/业务域上的「锁」徽标（用户 2026-10-14，见 `updateLockedNodeBadges`）。 */
const lockedNodeBadges = ref([])
/**
 * 连线点只在**鼠标挪到这个对象上（或它旁边那个点本身）**时才出现（用户五十九次反馈：
 * "每个对象后面的连线点是否应该默认不显示？鼠标挪到某个对象上或者周边才显示比较好"）。
 *   · 默认（没有悬停、也不是连线模式）：一个都不渲染 ⇒ 画布干净；
 *   · 悬停某节点：只渲染它那一个；
 *   · `editTool === 'addLink'` 或正在拉线：全部渲染（这时用户就是要连线，别让他一个个去悬停）；
 *   · 从节点挪到旁边那个点本身时**不能消失**（否则刚好点不到）⇒ 用 220ms 延迟 + 点自身 hover 兜住。
 */
const hoveredConnectionNodeId = ref('')
const hoveredConnectionHandleId = ref('')
let connectionHandleHideTimer = 0
function showConnectionHandlesFor(nodeId) {
  window.clearTimeout(connectionHandleHideTimer)
  if (hoveredConnectionNodeId.value === nodeId) return
  hoveredConnectionNodeId.value = nodeId
  updateRelationConnectionHandles()
}
function scheduleConnectionHandleHide() {
  window.clearTimeout(connectionHandleHideTimer)
  connectionHandleHideTimer = window.setTimeout(() => {
    if (hoveredConnectionHandleId.value) return
    hoveredConnectionNodeId.value = ''
    updateRelationConnectionHandles()
  }, 220)
}
function enterConnectionHandle(handleId) {
  window.clearTimeout(connectionHandleHideTimer)
  hoveredConnectionHandleId.value = handleId
}
function leaveConnectionHandle(handleId) {
  if (hoveredConnectionHandleId.value === handleId) hoveredConnectionHandleId.value = ''
  scheduleConnectionHandleHide()
}
const connectionDrag = ref(null)
const showDomainFrames = ref(props.initialDomainFrames !== false)
/** 上一次渲染时每个节点的 visualSize：用来识别"哪个对象刚展开/收起"（只给它做局部避让，不整图重排）。 */
const lastVisualSizes = new Map()
/**
 * 展开对象**之前**的布局快照（用户六十三次反馈："所有对象展开后再重新收起，需要恢复原来的布局，
 * 否则就太稀疏了"）。第一次"变大"时留档，等**全部收起**后按它原样恢复并清空。
 */
let expansionLayoutSnapshot = null
// 父组件异步读到持久化的分域边框块显示状态后，同步到当前画布并按新模式重排
watch(() => props.initialDomainFrames, enabled => {
  const next = enabled !== false
  if (next === showDomainFrames.value) return
  showDomainFrames.value = next
  if (!cy) return
  const hasSavedLayout = Object.keys(props.savedPositions || {}).length > 0
  renderGraph({ relayout: false })
  // 有用户保存布局时只重建域框，不重排节点坐标（否则拖好的位置又被算法覆盖）
  if (hasSavedLayout) return
  if (props.relationLayoutMode === 'semantic') {
    applySemanticRelationLayout({ fit: true })
  } else {
    applyRelationLayout({ fit: true }).catch(() => {})
  }
})
let cy = null
let relationFlowTimer = 0

function stopRelationFlow() {
  window.clearInterval(relationFlowTimer)
  relationFlowTimer = 0
  cy?.edges('.is-flowing').removeStyle('line-dash-offset').removeClass('is-flowing')
}

function playRelationFlow(edges) {
  if (!edges.length || window.matchMedia('(prefers-reduced-motion: reduce)').matches) return
  edges.addClass('is-flowing')
  const started = performance.now()
  relationFlowTimer = window.setInterval(() => {
    edges.style('line-dash-offset', -((performance.now() - started) * 0.018 % 12))
  }, 32)
}
/**
 * 本次挂载是否已经**布局过一次**（用户八十次反馈：自动重排不该改用户的缩放）。
 * 首次布局照旧 fit（大图首开要一眼看全）；之后的自动重排只重排位置、保留用户缩放/平移。
 */
let hasPerformedInitialLayout = false
let resizeObserver = null
let resizeFitTimer = null
let lastGraphWidth = 0
let graphWasHidden = false
let layoutRunToken = 0
let structureFocusHideTimer = null
let layoutChangeTimer = null
let suppressLayoutChangeEmit = 0


const domainByKey = computed(() => {
  const map = new Map()
  for (const domain of props.domains || []) {
    const keys = [
      domain?.id,
      domain?.name,
      domain?.domain_id,
      domain?.domain_key,
    ].map(value => String(value || '')).filter(Boolean)
    keys.forEach(key => map.set(key, domain))
  }
  return map
})

function nodeId(node = {}) {
  return String(node.class_name || node.id || '')
}

function resolveGraphNodeId(id = '') {
  const candidate = String(id || '').trim()
  if (!candidate || !cy) return candidate
  const direct = cy.getElementById(candidate)
  if (direct.length) return candidate
  const normalized = candidate.toLowerCase()
  const matched = cy.nodes('.ontology-node').find(node => {
    const raw = node.data('raw') || {}
    return [
      node.id(),
      node.data('label'),
      node.data('name'),
      raw.class_name,
      raw.className,
      raw.entity_key,
      raw.entityKey,
      raw.class_key,
      raw.classKey,
      raw.class_alias,
      raw.alias,
      raw.name_zh,
    ].some(value => String(value || '').trim().toLowerCase() === normalized)
  })
  return matched?.length ? matched.id() : candidate
}

function relationId(relation = {}) {
  return String(
    relation.relationship_key
      || relation.relation_key
      || relation.id
      || relation.relation_id
      || `${relation.from_class || ''}__${relation.to_class || ''}__${relation.edge_name || relation.edge_alias || relation.name || ''}`,
  )
}

function relationType(relation = {}) {
  return String(relation.edge_alias || relation.relation_alias || relation.predicate_zh || relation.edge_name || relation.predicate_en || relation.name || relation.id || '')
}

function relationGroupKey(relation = {}) {
  return String(relationType(relation) || t('未命名关系')).trim().toLowerCase()
}

function nodeDomainKey(node = {}) {
  return String(node.domain || node.domain_id || node.domain_key || '')
}

function resolveSemanticLayoutScale() {
  // Layout coordinates are viewport-independent; fitRelationGraph handles the
  // available canvas size without shrinking nodes into one another.
  return 1
}

function nodeAlias(node = {}) {
  return node.class_alias || node.alias || node.nickname || node.label || node.class_name || node.id || t('未命名对象')
}

function relationAlias(relation = {}) {
  return relation.edge_alias || relation.relation_alias || relation.predicate_zh || relation.edge_name || relation.predicate_en || relation.name || t('关系')
}

/**
 * 尚未安排实例生成的关系（稍后配置 / 只写语义）在画布上使用虚线；按数据生成保持实线。
 * 对象关系看 relationship_definition.realization，历史关系兼容 materialization_mode。
 */
function isSemanticOnlyRelation(relation = {}) {
  return isSemanticOnlyRelationship(relation)
}

function isDeferredRelation(relation = {}) {
  return isDeferredRelationship(relation)
}

function isDashedRelation(relation = {}) {
  return isDashedRelationship(relation)
}

/** 关系线的悬停说明（简要）：这条线代表什么 + 会不会产生数据 + 是否跨域。 */
function relationEdgeTip(edge) {
  const raw = edge?.data?.('raw') || {}
  const label = String(edge.data('label') || relationAlias(raw))
  const classes = props.graphData?.classes || []
  const nameOf = (className) => {
    const found = classes.find(item => String(item.class_name || '') === String(className || ''))
    return found ? nodeAlias(found) : String(className || '?')
  }
  const semanticOnly = isSemanticOnlyRelation(raw)
  const deferred = isDeferredRelation(raw)
  const statusLabels = {
    pending: t('待配置/验证'),
    validated: t('受控样本中已观察到连接实例'),
    blocked: t('已阻断'),
    stale: t('需复核'),
    not_required: t('不产生数据'),
  }
  const status = statusLabels[String(raw.materialization_status || '')] || ''
  const crossDomain = Boolean(edge.hasClass?.('cross-domain-edge'))
  const mid = typeof edge.renderedMidpoint === 'function' ? edge.renderedMidpoint() : { x: 0, y: 0 }
  return {
    id: String(edge.data('relationKey') || edge.id()),
    x: Math.round(Number(mid?.x || 0)),
    y: Math.round(Number(mid?.y || 0)),
    label,
    path: `${nameOf(edge.data('source'))} → ${nameOf(edge.data('target'))}`,
    semanticOnly,
    crossDomain,
    note: edge.data('segment')
      ? t('关联关系（非业务对象）；图中关系符号不代表物理关联表已存在，未绑定时请配置关联映射。')
      : deferred
      ? t('关系定义已保存，实例生成稍后配置（所以画成虚线）')
      : raw.relationship_definition?.realization === 'materialize'
        ? (raw.materialization_status === 'validated' ? t('计划生成实例 · 已在样本中观察到') : t('计划生成实例 · 待绑定或验证'))
        : semanticOnly
          ? t('纯语义关系：只描述业务含义，不产生数据（所以画成虚线）')
          : (status ? t('会产生数据 · {0}', [status]) : t('会产生数据')),
  }
}

function affectedBadgeText(node = {}) {
  return props.affectedClassNames.includes(node.class_name) ? t('受影响') : ''
}

function resolveDomainName(key) {
  if (!key || key === '__ungrouped__') return t('未分域')
  const domain = domainByKey.value.get(String(key))
  return domain?.name_zh || domain?.display_name || domain?.domain_name || domain?.name || props.getDomainName(key) || String(key)
}

function resolveDomainColor(key) {
  const domain = domainByKey.value.get(String(key))
  return domain?.color || props.getDomainColor(key) || '#64748b'
}

function resolveFilteredGraph() {
  const domainFilter = String(props.relationDomainFilter || '')
  const relationGroupFilter = String(props.relationGroupFilter || '')
  let classes = props.graphData?.classes || []
  if (domainFilter) {
    classes = classes.filter(item => nodeDomainKey(item) === domainFilter)
  }
  const classIds = new Set(classes.map(nodeId).filter(Boolean))
  let relationships = (props.graphData?.relationships || []).filter(item => (
    classIds.has(String(item.from_class || '')) && classIds.has(String(item.to_class || ''))
  ))
  if (relationGroupFilter) {
    relationships = relationships.filter(item => relationGroupKey(item) === relationGroupFilter)
    const connectedIds = new Set(relationships.flatMap(item => [String(item.from_class || ''), String(item.to_class || '')]))
    classes = classes.filter(item => connectedIds.has(nodeId(item)))
  }
  return { classes, relationships }
}

function buildNeighborhoodSets(classes = [], relationships = []) {
  const depth = Number(props.relationNeighborhoodDepth || 0)
  const focusId = resolveGraphNodeId(props.highlightedNodeId)
  if (!depth || !focusId) return { nodes: new Set(), edges: new Set() }

  const adjacency = new Map(classes.map(item => [nodeId(item), []]))
  relationships.forEach(item => {
    const source = String(item.from_class || '')
    const target = String(item.to_class || '')
    if (!adjacency.has(source) || !adjacency.has(target)) return
    const edgeId = relationId(item)
    adjacency.get(source).push({ next: target, edgeId })
    adjacency.get(target).push({ next: source, edgeId })
  })

  const nodes = new Set([focusId])
  const edges = new Set()
  const queue = [{ id: focusId, depth: 0 }]
  while (queue.length) {
    const current = queue.shift()
    if (current.depth >= depth) continue
    for (const edge of adjacency.get(current.id) || []) {
      edges.add(edge.edgeId)
      if (nodes.has(edge.next)) continue
      nodes.add(edge.next)
      queue.push({ id: edge.next, depth: current.depth + 1 })
    }
  }
  return { nodes, edges }
}

function relationElementsForKey(key) {
  return cy.elements().filter(element => String(element.data('relationKey') || '') === String(key))
}

function buildRelationElements() {
  const { classes, relationships } = resolveFilteredGraph()
  const elements = []
  const semanticMode = props.relationLayoutMode === 'semantic'
  const semanticMetrics = semanticMode ? buildSemanticGraphMetrics(classes, relationships) : null
  const semanticInitialPositions = semanticMode
    ? buildSemanticInitialPositions(classes, relationships, {
        scale: resolveSemanticLayoutScale(),
        singleGroup: !showDomainFrames.value,
      })
    : {}
  const domainKeys = new Set(classes.map(item => nodeDomainKey(item) || '__ungrouped__').filter(Boolean))
  // 用户可切换是否显示各业务分域的边框块；关闭后对象按普通节点布局，仍保留分域颜色与筛选
  const useDomainCompound = showDomainFrames.value && (
    semanticMode
    || (
      props.groupLargeGraphsByDomain
      && classes.length >= RELATION_DOMAIN_COMPOUND_MIN_NODE_COUNT
      && domainKeys.size > 1
      && !analyzeRelationGraph(classes, relationships).shouldUseLayeredSmartLayout
    )
  )

  if (useDomainCompound) {
    domainKeys.forEach(key => {
      elements.push({
        group: 'nodes',
        data: {
          id: `domain:${key}`,
          label: resolveDomainName(key),
          domainColor: resolveDomainColor(key),
          compound: true,
        },
        classes: 'domain-compound',
      })
    })
  }

  classes.forEach(item => {
    const id = nodeId(item)
    const domainKey = nodeDomainKey(item) || '__ungrouped__'
    const semanticNode = semanticMetrics?.nodes[id]
    elements.push({
      group: 'nodes',
      data: {
        id,
        label: isAssociationRecord(item) ? `${nodeAlias(item)} · ${t('关联实体')}` : nodeAlias(item),
        name: item.class_name || id,
        domainKey,
        domainName: resolveDomainName(domainKey),
        domainColor: resolveDomainColor(domainKey),
        attrCount: Array.isArray(item.attributes) ? item.attributes.length : 0,
        // 宿主可以要求更大的圈（手动建模画布"展开对象"时把属性标签画在圈里）；
        // 没给就沿用语义布局算出来的尺寸，再兜底默认值 —— 关系图谱侧行为不变。
        visualSize: Number(item.visualSize) > 0 ? Number(item.visualSize) : (semanticNode?.visualSize || RELATION_NODE_SIZE),
        visualImportance: semanticNode?.degree || 0,
        visualCore: Boolean(semanticNode?.core),
        labelOpacity: semanticMode ? (semanticNode?.core ? 1 : 0.78) : 1,
        // 展开/收起两态的可视差异（用户四十九次反馈：展开后"实心大圆 + 几十个胶囊"太挤太重）。
        // 口径与 DOM 星云一致：**实心只留给收起态**；展开态用淡底 + 域色描边，名字挪到圆上方（不被胶囊盖住）。
        backgroundOpacity: Number.isFinite(Number(item.backgroundOpacity)) ? Number(item.backgroundOpacity) : 0.92,
        borderWidth: Number.isFinite(Number(item.borderWidth)) ? Number(item.borderWidth) : 1.5,
        borderColor: item.borderColor || '#ffffff',
        /**
         * 默认就按**统一口径**给：名字在圆上方（`top` + 负 margin）。
         * 宿主（手动画布）可以覆盖，但没传的宿主（本体模型页 / 系统模型库）也必须与左画布表名一致
         * —— 用户七十一次反馈："右侧画布、左侧画布、关系图谱，名字位置要统一"。
         */
        labelValign: item.labelValign === 'bottom' ? 'bottom' : 'top',
        labelMarginY: Number.isFinite(Number(item.labelMarginY)) ? Number(item.labelMarginY) : -8,
        affected: props.affectedClassNames.includes(item.class_name),
        affectedBadgeText: affectedBadgeText(item),
        raw: item,
        parent: useDomainCompound && domainKey ? `domain:${domainKey}` : undefined,
      },
      position: (props.savedPositions || {})[id] || semanticInitialPositions[id],
      classes: [
        'ontology-node',
        /**
         * 展开态（宿主显式给了 `expanded:true`，目前只有手动建模画布会这么做）。
         * 这一位只用于**样式保护**：展开圈的尺寸/淡底/域色描边必须压过"选中"那套样式，
         * 否则"点/双击对象"（同时触发选中 + 展开）会把展开圈缩回 48px 实心小圆
         * （用户 2026-10-19：「对象自动展开了，但是没有外面的圆圈，原来的对象圆圈也没去掉」）。
         */
        isAssociationRecord(item) ? 'association-entity' : '',
        item.expanded ? 'is-expanded' : '',
        semanticNode?.core ? 'semantic-core' : '',
        props.affectedClassNames.includes(item.class_name) ? 'affected-node' : '',
      ].filter(Boolean).join(' '),
    })
  })

  relationships.forEach(item => {
    const id = relationId(item)
    const semanticEdge = semanticMetrics?.edges[id]
    const {source, target, label, cardinality} = activeGraphEdge(item, relationAlias(item))
    const sourceDomain = nodeDomainKey(classes.find(node => nodeId(node) === source)) || '__ungrouped__'
    const targetDomain = nodeDomainKey(classes.find(node => nodeId(node) === target)) || '__ungrouped__'
    const edgeClasses = [
      'ontology-edge',
      semanticMode && sourceDomain !== targetDomain ? 'cross-domain-edge' : '',
      semanticMode && sourceDomain !== targetDomain && semanticEdge?.backbone ? 'semantic-backbone-edge' : '',
      isDashedRelation(item) ? 'dashed-relationship-edge' : '',
      props.zeroSampleRelationIds.includes(id) ? 'zero-sample-edge' : '',
    ].filter(Boolean).join(' ')
    const edgeData = {
      label: [label, cardinality, explicitJunctionBinding(item) ? t('通过关联表') : ''].filter(Boolean).join(' · '),
      type: relationType(item),
      visualWidth: semanticEdge?.visualWidth || 1.7,
      visualOpacity: semanticEdge?.visualOpacity || 0.72,
      labelOpacity: semanticEdge?.labelOpacity || 0.86,
      visualBackbone: Boolean(semanticEdge?.backbone),
      relationKey: id,
      raw: item,
    }
    elements.push({
      group: 'edges',
      data: { ...edgeData, id, source, target },
      classes: edgeClasses,
    })
  })

  // 供 renderGraph 判断「分域结构是否变化」：语义布局按域分簇，
  // 域变化必须重排（见 utils/relationGraphDomainDiff.js）
  return { elements, classes, relationships, semanticMetrics, domainKeys, useDomainCompound }
}

function analyzeRelationGraph(classes = [], relationships = []) {
  const nodeIds = new Set(classes.map(nodeId).filter(Boolean))
  const connectedNodeIds = new Set()
  const degree = new Map([...nodeIds].map(id => [id, { in: 0, out: 0, total: 0 }]))
  relationships.forEach(item => {
    const source = String(item.from_class || '')
    const target = String(item.to_class || '')
    if (!nodeIds.has(source) || !nodeIds.has(target)) return
    connectedNodeIds.add(source)
    connectedNodeIds.add(target)
    const sourceDegree = degree.get(source)
    const targetDegree = degree.get(target)
    sourceDegree.out += 1
    sourceDegree.total += 1
    targetDegree.in += 1
    targetDegree.total += 1
  })
  const connectedCount = connectedNodeIds.size
  const relationCount = relationships.length
  const maxDegree = Math.max(0, ...[...degree.values()].map(item => item.total))
  const averageDegree = classes.length ? (relationCount * 2) / classes.length : 0
  const chainLikeNodeCount = [...degree.values()].filter(item => item.in <= 1 && item.out <= 1).length
  const chainLikeRatio = classes.length ? chainLikeNodeCount / classes.length : 0
  return {
    nodeCount: classes.length,
    relationCount,
    connectedCount,
    maxDegree,
    averageDegree,
    chainLikeRatio,
    shouldUseLayeredSmartLayout: relationCount > 0 && (
      (chainLikeRatio >= 0.58 && maxDegree <= 4)
      || averageDegree <= 1.8
      || (classes.length <= 18 && maxDegree <= 4)
    ),
  }
}

function resolveSmartRelationLayoutConfig({ force = false } = {}) {
  const { classes, relationships } = resolveFilteredGraph()
  const analysis = analyzeRelationGraph(classes, relationships)
  if (props.relationLayoutMode === 'semantic') {
    return {
      name: 'semantic-network',
      quality: 'proof',
      animate: true,
      animationDuration: 360,
      randomize: false,
      nodeDimensionsIncludeLabels: true,
      ranksep: 126,
      nodesep: 62,
      edgeSep: 28,
      componentSpacing: 154,
      analysis,
    }
  }
  // 用户 2026-10-21（"页面很卡"）：86 对象 / 3261 属性的复合图跑 ELK layered 实测单次
  // 主线程 12–33s（首开、切回本体模型 TAB 都会触发）。ELK 只留给小图/链式图；
  // 大图退回 fcose（同为力导向、支持 compound 域框），把首开从几十秒降到秒级。
  const RELATION_ELK_MAX_NODES = 60
  if (!force && analysis.shouldUseLayeredSmartLayout && classes.length <= RELATION_ELK_MAX_NODES) {
    return {
      name: 'elk-smart',
      rankdir: 'LR',
      ranksep: 132,
      nodesep: 64,
      edgeSep: 24,
      analysis,
    }
  }
  return {
    name: 'fcose',
    quality: 'proof',
    animate: true,
    animationDuration: 280,
    randomize: true,
    nodeSeparation: 120,
    idealEdgeLength: 190,
    edgeElasticity: 0.25,
    nodeRepulsion: 22000,
    gravity: 0.12,
    gravityRangeCompound: 1.6,
    gravityCompound: 0.9,
    nestingFactor: 0.9,
    packComponents: true,
    componentSpacing: 150,
    tilingPaddingVertical: 20,
    tilingPaddingHorizontal: 20,
  }
}

function resolveRelationLayoutConfig(options = {}) {
  return resolveSmartRelationLayoutConfig(options)
}

function estimateRelationLabelWidth(label = '') {
  const value = String(label || '').trim()
  if (!value) return 0
  const width = [...value].reduce((sum, char) => sum + (char.charCodeAt(0) > 255 ? 12 : 7), 0)
  return Math.min(112, width + 14)
}

function relationNodeLayoutDimensions(node) {
  const visualSize = Math.max(34, Number(node?.data?.('visualSize')) || RELATION_NODE_SIZE)
  const labelWidth = estimateRelationLabelWidth(node?.data?.('label'))
  return {
    // ELK receives the label footprint so neighbouring labels do not collide
    // even though Cytoscape renders the actual entity as a circle.
    width: Math.max(visualSize, labelWidth),
    height: visualSize + 22,
  }
}

function buildElkRelationLayoutGraph(config = {}) {
  const nodes = cy?.nodes('.ontology-node') || []
  const domainNodes = cy?.nodes('.domain-compound') || []
  const edges = cy?.edges('.ontology-edge') || []
  const layoutOptions = {
    'elk.algorithm': 'layered',
    'elk.direction': 'RIGHT',
    'elk.spacing.nodeNode': String(config.componentSpacing || config.nodesep || 62),
    'elk.layered.spacing.nodeNodeBetweenLayers': String(config.ranksep || 126),
    'elk.spacing.edgeEdge': String(config.edgeSep || 28),
    'elk.layered.nodePlacement.strategy': 'NETWORK_SIMPLEX',
    'elk.layered.crossingMinimization.strategy': 'LAYER_SWEEP',
    'elk.layered.cycleBreaking.strategy': 'GREEDY',
    'elk.layered.mergeEdges': 'false',
    'elk.layered.considerModelOrder.strategy': 'NODES_AND_EDGES',
    'elk.edgeRouting': 'ORTHOGONAL',
    'elk.padding': '[top=34,left=34,bottom=34,right=34]',
  }
  const semanticCompoundLayout = props.relationLayoutMode === 'semantic' && domainNodes.length > 0
  const children = semanticCompoundLayout
    ? [
      ...domainNodes.map(domain => ({
        id: domain.id(),
        layoutOptions: {
        'elk.algorithm': 'layered',
        'elk.direction': 'RIGHT',
        'elk.spacing.nodeNode': String(config.nodesep || 62),
        'elk.layered.spacing.nodeNodeBetweenLayers': String(config.ranksep || 126),
        'elk.spacing.edgeEdge': String(config.edgeSep || 28),
        'elk.layered.nodePlacement.strategy': 'NETWORK_SIMPLEX',
        'elk.layered.crossingMinimization.strategy': 'LAYER_SWEEP',
        'elk.padding': '[top=48,left=38,bottom=38,right=38]',
      },
      children: domain.children('.ontology-node').map(node => ({
        id: node.id(),
        ...relationNodeLayoutDimensions(node),
      })),
    })),
    ]
    : nodes.map(node => ({
      id: node.id(),
      width: RELATION_LAYOUT_NODE_SIZE,
      height: RELATION_LAYOUT_NODE_SIZE,
    }))
  return {
    id: 'ontology-relation-layout',
    layoutOptions: semanticCompoundLayout
      ? { ...layoutOptions, 'elk.hierarchyHandling': 'INCLUDE_CHILDREN' }
      : layoutOptions,
    children,
    edges: edges
      .filter(edge => edge.source().length && edge.target().length)
      .map(edge => ({
        id: edge.id(),
        sources: [edge.data('source')],
        targets: [edge.data('target')],
      })),
  }
}

function collectElkRelationNodePositions(node, offsetX = 0, offsetY = 0, positions = new Map()) {
  if (!node) return positions
  const x = offsetX + Number(node.x || 0)
  const y = offsetY + Number(node.y || 0)
  const children = Array.isArray(node.children) ? node.children : []
  if (children.length) {
    children.forEach(child => collectElkRelationNodePositions(child, x, y, positions))
    return positions
  }
  if (node.id) {
    positions.set(node.id, {
      x: x + Number(node.width || RELATION_LAYOUT_NODE_SIZE) / 2,
      y: y + Number(node.height || RELATION_LAYOUT_NODE_SIZE) / 2,
    })
  }
  return positions
}

/**
 * 只把**重叠/过近**的对象圆推开：位置全部沿用当前坐标，谁都不许整图重排。
 *
 * 场景（用户二十九次反馈）：画布上展开一个对象的属性 ⇒ 它的 `visualSize` 从 34 涨到几百，
 * 如果不处理就会压住邻居；如果调用整图布局（fcose/elk）又会把用户熟悉的相对位置全部打乱。
 * 这里锁定"刚变化的那个"，只推别的圆到不重叠为止——域框（compound）会自己按子节点重算尺寸。
 */
function relaxOverlaps({ minGap = 26, lockedNodeIds = [] } = {}) {
  if (!cy) return { moved: 0, overlapsLeft: 0 }
  const nodes = cy.nodes('.ontology-node').map(node => ({
    key: node.id(),
    x: Number(node.position('x')) || 0,
    y: Number(node.position('y')) || 0,
    r: Math.max(Number(node.data('visualSize')) || RELATION_NODE_SIZE, RELATION_NODE_SIZE) / 2,
    ref: node,
  }))
  if (!nodes.length) return { moved: 0, overlapsLeft: 0 }
  relaxCircleOverlaps(nodes, { minGap, iterations: 60, push: 0.3, lockedKeys: lockedNodeIds })
  let moved = 0
  for (const item of nodes) {
    const x = Math.round(item.x)
    const y = Math.round(item.y)
    if (Math.abs(x - Number(item.ref.position('x'))) > 0.5 || Math.abs(y - Number(item.ref.position('y'))) > 0.5) moved += 1
    item.ref.position({ x, y })
  }
  // 还剩几对重叠（用来看收敛情况，也给调用方决定要不要再来一轮）
  let overlapsLeft = 0
  for (let i = 0; i < nodes.length; i += 1) {
    for (let j = i + 1; j < nodes.length; j += 1) {
      const need = nodes[i].r + nodes[j].r + minGap
      if (Math.hypot(nodes[i].x - nodes[j].x, nodes[i].y - nodes[j].y) < need - 1) overlapsLeft += 1
    }
  }
  return { moved, overlapsLeft }
}

/**
 * 平移模式：与左画布/旧星云同一套手势 —— **中键拖动** 或 **空格+左键拖动** 才是平移，
 * 平时左键拖空白是**框选**。（cytoscape 默认是"左键拖动就平移"，这正是两边不一致的根源。）
 */
function setPanMode(enabled) {
  if (!cy) return
  const on = Boolean(enabled)
  cy.userPanningEnabled(on)
  cy.boxSelectionEnabled(!on)
  const container = cy.container()
  if (container) container.style.cursor = on ? 'grabbing' : ''
}
/** 中键按住拖动 = 平移（与左画布一致的"中间轮子拖动画布"）。
 *  cytoscape 自己不把中键当平移（只认左键/触摸），所以这里手动 `panBy`。 */
function handleMiddleButtonPan(event) {
  if (!cy || event.button !== 1) return
  event.preventDefault()
  const container = cy.container()
  if (container) container.style.cursor = 'grabbing'
  const start = { x: event.clientX, y: event.clientY }
  const pan0 = { ...cy.pan() }
  const move = (moveEvent) => {
    cy.pan({ x: pan0.x + (moveEvent.clientX - start.x), y: pan0.y + (moveEvent.clientY - start.y) })
  }
  const stop = () => {
    window.removeEventListener('pointermove', move)
    window.removeEventListener('pointerup', stop)
    window.removeEventListener('pointercancel', stop)
    if (container) container.style.cursor = ''
  }
  window.addEventListener('pointermove', move)
  window.addEventListener('pointerup', stop)
  window.addEventListener('pointercancel', stop)
}

/**
 * 滚轮 = 缩放（与左画布同一套；`Shift+滚轮` = 横向平移）。
 * ⚠️ 这里**显式实现**而不是依赖 cytoscape 的内建 wheel 绑定：实测在画布里内建绑定不生效
 * （直接 `cy.zoom()` 有效、滚轮无效），显式接管才能保证两边手感一致。
 */
function handleWheelZoom(event) {
  if (!cy) return
  event.preventDefault()
  if (event.shiftKey) {
    cy.panBy({ x: -event.deltaY, y: 0 })
    return
  }
  const factor = Math.exp(-Number(event.deltaY || 0) * 0.0015)
  const level = Math.min(3, Math.max(0.08, cy.zoom() * factor))
  const container = cy.container()
  const rect = container?.getBoundingClientRect?.()
  cy.zoom({
    level,
    renderedPosition: rect ? { x: event.clientX - rect.left, y: event.clientY - rect.top } : undefined,
  })
  relationZoom.value = cy.zoom()
  emit('zoom-change', cy.zoom())
}

function fitRelationGraph(padding = 52) {
  if (!cy) return 1
  cy.fit(undefined, padding)
  if (cy.zoom() > RELATION_FIT_MAX_ZOOM) {
    cy.zoom(RELATION_FIT_MAX_ZOOM)
    cy.center()
  }
  const zoom = cy.zoom()
  relationZoom.value = zoom
  emit('zoom-change', zoom)
  return zoom
}

async function applyElkRelationLayout(config = {}, { fit = true } = {}) {
  if (!cy) return false
  return withSuppressedLayoutChange(async () => {
    try {
      const elkGraph = await relationElkLayoutEngine.layout(buildElkRelationLayoutGraph(config))
      const positions = collectElkRelationNodePositions(elkGraph)
      cy.nodes('.ontology-node').forEach(node => {
        const pos = positions.get(node.id())
        if (pos) node.position(pos)
      })
      separateOverlappingElkRelationNodes()
      separateIsolatedNodes()
      if (fit) fitRelationGraph(32)
      updateAffectedNodeBadges()
      return true
    } catch (error) {
      console.warn('[ProjectWorkbench] ELK relation layout failed, falling back to dagre layout.', error)
      return false
    }
  })
}

function applyDagreRelationLayout(config = {}, { fit = true } = {}) {
  if (!cy) return
  return withSuppressedLayoutChange(() => {
    const layoutGraph = new dagre.graphlib.Graph()
    layoutGraph.setGraph({
      rankdir: 'LR',
      ranksep: config.ranksep || 170,
      nodesep: config.nodesep || 82,
      edgesep: config.edgeSep || 34,
      marginx: 40,
      marginy: 40,
    })
    layoutGraph.setDefaultEdgeLabel(() => ({}))

    const nodes = cy.nodes('.ontology-node')
    nodes.forEach(node => {
      const size = RELATION_LAYOUT_NODE_SIZE
      layoutGraph.setNode(node.id(), { width: size, height: size })
    })
    cy.edges().forEach(edge => {
      const source = edge.data('source')
      const target = edge.data('target')
      if (layoutGraph.hasNode(source) && layoutGraph.hasNode(target)) {
        layoutGraph.setEdge(source, target)
      }
    })

    dagre.layout(layoutGraph)
    nodes.forEach(node => {
      const pos = layoutGraph.node(node.id())
      if (pos) node.position({ x: pos.x, y: pos.y })
    })
    separateIsolatedNodes()
    if (fit) fitRelationGraph(64)
    updateAffectedNodeBadges()
  })
}

function separateOverlappingElkRelationNodes() {
  if (!cy) return
  const nodes = cy.nodes('.ontology-node').filter(node => node.visible())
  if (nodes.length < 2) return
  const dimensions = new Map(nodes.map(node => [node.id(), relationNodeLayoutDimensions(node)]))
  const gap = 18
  for (let iteration = 0; iteration < 16; iteration += 1) {
    let moved = false
    for (let leftIndex = 0; leftIndex < nodes.length; leftIndex += 1) {
      const left = nodes[leftIndex]
      const leftPosition = left.position()
      const leftSize = dimensions.get(left.id())
      for (let rightIndex = leftIndex + 1; rightIndex < nodes.length; rightIndex += 1) {
        const right = nodes[rightIndex]
        const rightPosition = right.position()
        const rightSize = dimensions.get(right.id())
        const dx = Number(rightPosition.x || 0) - Number(leftPosition.x || 0)
        const dy = Number(rightPosition.y || 0) - Number(leftPosition.y || 0)
        const overlapX = ((leftSize.width + rightSize.width) / 2) + gap - Math.abs(dx)
        const overlapY = ((leftSize.height + rightSize.height) / 2) + gap - Math.abs(dy)
        if (overlapX <= 0 || overlapY <= 0) continue
        if (overlapX < overlapY) {
          const direction = Math.abs(dx) < 0.001 ? (leftIndex % 2 ? -1 : 1) : Math.sign(dx)
          const shift = overlapX / 2
          left.position({ x: leftPosition.x - direction * shift, y: leftPosition.y })
          right.position({ x: rightPosition.x + direction * shift, y: rightPosition.y })
        } else {
          const direction = Math.abs(dy) < 0.001 ? (leftIndex % 2 ? -1 : 1) : Math.sign(dy)
          const shift = overlapY / 2
          left.position({ x: leftPosition.x, y: leftPosition.y - direction * shift })
          right.position({ x: rightPosition.x, y: rightPosition.y + direction * shift })
        }
        moved = true
      }
    }
    if (!moved) break
  }
}

function applySemanticRelationLayout({ fit = true } = {}) {
  if (!cy) return
  const { classes, relationships } = resolveFilteredGraph()
  const positions = buildSemanticInitialPositions(classes, relationships, {
    scale: resolveSemanticLayoutScale(),
    // 隐藏分域边框块后整图作为一个簇走同一套环错开布局，不再按域划分
    singleGroup: !showDomainFrames.value,
  })
  withSuppressedLayoutChange(() => {
    cy.nodes('.ontology-node').forEach(node => {
      const position = positions[node.id()]
      if (position) node.position(position)
    })
    if (fit) fitRelationGraph(32)
    updateAffectedNodeBadges()
  })
}

function syncRelationStyles(classes = [], relationships = []) {
  if (!cy) return
  stopRelationFlow()
  const neighborhood = buildNeighborhoodSets(classes, relationships)
  const hasNeighborhood = neighborhood.nodes.size > 0
  const highlightedNodeId = resolveGraphNodeId(props.highlightedNodeId)
  const highlightedRelationId = String(props.highlightedRelationId || '')
  cy.elements().removeClass('is-selected is-dimmed is-neighborhood is-neighborhood-center ring-label-dim')

  if (hasNeighborhood) {
    cy.nodes('.ontology-node').forEach(node => {
      const inNeighborhood = neighborhood.nodes.has(node.id())
      node.toggleClass('is-neighborhood', inNeighborhood)
      node.toggleClass('is-dimmed', !inNeighborhood)
    })
    cy.edges().forEach(edge => {
      const inNeighborhood = neighborhood.edges.has(String(edge.data('relationKey') || edge.id()))
      edge.toggleClass('is-neighborhood', inNeighborhood)
      edge.toggleClass('is-dimmed', !inNeighborhood)
    })
  }

  if (props.dimRelationLabels) {
    cy.edges('.ontology-edge').addClass('ring-label-dim')
  }

  if (highlightedNodeId) {
    const node = cy.getElementById(highlightedNodeId)
    if (node.length) {
      node.addClass(hasNeighborhood ? 'is-neighborhood-center' : 'is-selected')
      if (!hasNeighborhood) {
        // Dim only real graph content. A compound domain is a visual frame;
        // dimming it also dims its selected child in Cytoscape.
        cy.nodes('.ontology-node').addClass('is-dimmed')
        cy.edges('.ontology-edge').addClass('is-dimmed')
        node.removeClass('is-dimmed')
        node.connectedEdges().removeClass('is-dimmed')
        node.connectedEdges().connectedNodes().removeClass('is-dimmed')
        node.connectedEdges().forEach(edge => {
          const key = edge.data('relationKey')
          const relationElements = relationElementsForKey(key)
          relationElements.removeClass('is-dimmed')
          relationElements.edges().connectedNodes().removeClass('is-dimmed')
        })
        if (props.objectContextActions) playRelationFlow(cy.edges('.ontology-edge').not('.is-dimmed'))
      }
    }
  }

  if (props.linkSourceId) {
    cy.getElementById(String(props.linkSourceId)).addClass('is-selected')
  }

  const highlightedRelationIds = [...new Set([highlightedRelationId, ...props.highlightedRelationIds].filter(Boolean))]
  if (highlightedRelationIds.length) {
    if (!hasNeighborhood) {
      cy.nodes('.ontology-node').addClass('is-dimmed')
      cy.edges('.ontology-edge').addClass('is-dimmed')
    }
    for (const relationId of highlightedRelationIds) {
      const elements = relationElementsForKey(relationId)
      if (!elements.length) continue
      elements.addClass('is-selected')
      elements.removeClass('is-dimmed')
      elements.edges().connectedNodes().removeClass('is-dimmed')
    }
  }
  updateAffectedNodeBadges()
}

function affectedNodeTooltip(node) {
  const label = node.data('label') || node.data('name') || t('本体对象')
  const domainName = node.data('domainName') || t('未分域')
  return t('{0}（{1}）：该对象受数据来源结构或数据变更影响，可在项目级「变更待办中心」查看并处理对应变更。', [label, domainName])
}

/**
 * 用户 2026-10-14（真机截图线索）：**只画落在可见画布内的角标**。
 *
 * 症状：画布左侧/空白处出现"莫名其妙的黄点红点"，既不在对象圆旁、也不在关系线上。
 * 根因：角标按 `renderedBoundingBox()/midpoint()`（**渲染坐标**，随平移缩放变化）绝对定位，
 * 而过滤条件只有 `node.visible()` —— 节点被平移到**视野外**时它仍然 visible，
 * 于是角标坐标落在画布外，被绝对定位夹在画布边缘 ⇒ 看起来像飘在空白处的点。
 * 这里按容器尺寸判定：锚点在画布内（含一点余量）才渲染。
 */
function isBadgeAnchorInsideCanvas(x, y) {
  const container = cy?.container?.()
  if (!container) return true
  const width = Number(container.clientWidth || 0)
  const height = Number(container.clientHeight || 0)
  if (!width || !height) return true
  // 用户 2026-10-16（真机截图定位）：原实现留了 16px 余量，结果**锚点只比画布上沿高 6px** 的徽标
  // 照样渲染出来，正好飘在画布顶部工具栏（「去建模画布」）下面，看着"莫名其妙挂在空白处"。
  // 改成**严格在画布内**才渲染（余量 0）：锚点在图外（被平移到视野外/域外）就不该画。
  return x >= 0 && y >= 0 && x <= width && y <= height
}
function updateAffectedNodeBadges() {
  if (!cy) {
    affectedNodeBadges.value = []
    governanceNodeBadges.value = []
    governanceEdgeBadges.value = []
    relationConnectionHandles.value = []
    lockedNodeBadges.value = []
    return
  }
  affectedNodeBadges.value = cy.nodes('.ontology-node.affected-node')
    .filter(node => node.visible())
    .map(node => ({
      id: node.id(),
      label: node.data('label') || node.data('name') || t('本体对象'),
      ...badgeAnchorAtNode(node),
      tooltip: affectedNodeTooltip(node),
    }))
    // 用户 2026-10-14：落在视野外的角标不渲染（否则会被绝对定位夹在画布边缘，看着像飘在空白处的点）
    .filter(badge => isBadgeAnchorInsideCanvas(badge.x, badge.y))
  updateGovernanceBadges()
  updateLockedNodeBadges()
  updateRelationConnectionHandles()
}

/**
 * 锁徽标（用户 2026-10-14）：被锁的**对象节点**与**业务域框**各挂一枚「锁」，
 * 悬停给出一句话（自身锁 / 随业务域锁 + 原因）。
 *
 * 判定与文案**只用** `workbenchOntologyLocks.resolveOntologyItemLock / ontologyLockSummary`
 * —— 与左侧资源树的「已锁定 / 随上级锁」同一份，避免两处判定漂移。
 * 位置：对象圆**左上角**（右上角已被变更/治理徽标占用）。
 */
function updateLockedNodeBadges() {
  if (!cy) {
    lockedNodeBadges.value = []
    return
  }
  const locks = props.ontologyLocks || []
  if (!locks.length) {
    lockedNodeBadges.value = []
    return
  }
  const badges = []
  cy.nodes('.ontology-node').filter(node => node.visible()).forEach(node => {
    const state = resolveOntologyItemLock('entity', {
      class_name: node.data('name') || node.id(),
      domain_key: node.data('domainKey'),
    }, locks)
    if (!state) return
    const label = node.data('label') || node.data('name') || node.id()
    badges.push({
      id: node.id(),
      scope: String(state.scope || 'self'),
      text: ontologyLockSummary(state),
      ...badgeAnchorAtNode(node, { dx: -20, dy: -8 }),
      tooltip: t('{0}：{1}', [label, ontologyLockSummary(state)]),
    })
  })
  cy.nodes('.domain-compound').filter(node => node.visible()).forEach(node => {
    const domainKey = String(node.id() || '').replace(/^domain:/, '')
    const state = resolveOntologyItemLock('domain', { domain_key: domainKey }, locks)
    if (!state) return
    badges.push({
      id: node.id(),
      scope: 'self',
      text: ontologyLockSummary(state),
      ...badgeAnchorAtNode(node, { dx: -20, dy: -6 }),
      tooltip: t('{0}：{1}', [node.data('label') || domainKey, ontologyLockSummary(state)]),
    })
  })
  // 用户 2026-10-14：视野外的角标不渲染（同 updateAffectedNodeBadges 的说明）
  lockedNodeBadges.value = badges.filter(badge => isBadgeAnchorInsideCanvas(badge.x, badge.y))
}

/**
 * 徽标锚点：**贴着对象圆的右上角**（用户六十八次反馈："对象提醒徽标的位置不对，在缩放的情况下有问题"）。
 *
 * 原来是 `node.renderedPosition() + 固定屏幕偏移（如 +30/-30）` —— 圆是跟着缩放变小的，
 * 而那个偏移是**屏幕常量**，于是缩到 48% 时徽标就"飘"在圆外很远（看着像挂错了对象）。
 * 现在改成按**渲染包围盒**（不含标签）取右上角，再给一个很小的固定间隙 ⇒ 任何缩放下都贴着圆，
 * 且徽标自身尺寸不变（保持可读）。
 */
function badgeAnchorAtNode(node, { dx = -2, dy = -8 } = {}) {
  const box = node.renderedBoundingBox({ includeLabels: false, includeOverlays: false })
  return {
    x: Math.round(box.x2 + dx),
    y: Math.round(box.y1 + dy),
  }
}

// 本体治理待办问题直接标记到图谱：有问题的对象节点右上角显示计数徽标，
// 有关系问题的边在关系线条文字右上角显示计数徽标，悬停可见问题标题。
function updateGovernanceBadges() {
  if (!cy) {
    governanceNodeBadges.value = []
    governanceEdgeBadges.value = []
    return
  }
  const flags = props.governanceIssueFlags || {}
  const nodeFlags = flags.objects || {}
  const relationFlags = flags.relations || {}
  /**
   * 用户 2026-09-30：**每个徽标的悬停提示都必须不同**。
   * 原实现只取 `flag.title`，而各节点的 title 常常是同一句通用文案（如"存在待处理项"），
   * 于是"每个徽标挪上去提示都一样"。现在把**节点/边自己的名字**放进去（必然不同），
   * 再附上该项自身的标题、条数与是否阻断。
   */
  const buildTooltip = (label, flag) => {
    const parts = [String(label || '').trim() || t('未命名')]
    if (flag.title) parts.push(String(flag.title))
    const count = Number(flag.count || 0)
    if (count > 1) parts.push(t('等 {0} 项', [count]))
    if (flag.blocking) parts.push(t('（阻断）'))
    return t('发布检查问题：{0}', [parts.join(' · ')])
  }
  governanceNodeBadges.value = cy.nodes('.ontology-node')
    .filter(node => node.visible() && nodeFlags[node.id()])
    .map(node => {
      const flag = nodeFlags[node.id()]
      const label = node.data('label') || node.data('className') || node.data('name') || node.id()
      return {
        id: node.id(),
        count: Number(flag.count || 0),
        blocking: Boolean(flag.blocking),
        // 同样贴着圆的右上角（见 `badgeAnchorAtNode`）
        ...badgeAnchorAtNode(node),
        tooltip: buildTooltip(label, flag),
      }
    })
    // 用户 2026-10-14：视野外的角标不渲染（同 updateAffectedNodeBadges 的说明）
    .filter(badge => isBadgeAnchorInsideCanvas(badge.x, badge.y))
  /**
   * 用户 2026-10-21（"画布中有很多红点位置都不对，拖域它们还会跟着乱跑"）：
   * 关系类治理徽标原来**常显**在每条有问题的边中点；跨域长边横穿空白区域时，
   * 这些带数字的红点看起来就像"悬空乱点"，拖域时又跟着线跑。
   * 改为**只在悬停/选中这条关系时显示**（edgeTip 或 highlightedRelationId），
   * 常显的只保留对象自己的徽标（贴着对象圆右上角）。
   */
  const focusedRelationId = String(props.highlightedRelationId || edgeTip.value?.id || '')
  governanceEdgeBadges.value = cy.edges('.ontology-edge')
    .filter(edge => {
      const key = String(edge.data('relationKey') || edge.id())
      return edge.visible() && edge.data('segment') !== 'target' && relationFlags[key] && key === focusedRelationId
    })
    .map(edge => {
      /**
       * 用户 2026-10-16（真机取证）：**关系类徽标要落在"画出来的那条线"上**。
       *
       * 原实现用 `edge.midpoint()` —— cytoscape 文档里它是**源/目标两点的直线中点**，
       * 对"只写语义、没接数据来源"或跨业务域的关系，这个点会落在**没有线的空白处**
       * （真机：`应急队伍 → 队伍调遣时限规则` 的徽标飘到画布顶部工具栏下面，用户报"莫名其妙"）。
       * 这里改用 `sourceEndpoint()/targetEndpoint()` —— 返回的是**渲染后曲线上的两个端点**，
       * 取其中点必然落在可见线身上；两端点任一不可用则回退 `midpoint()`。
       */
      const sourcePoint = edge.sourceEndpoint()
      const targetPoint = edge.targetEndpoint()
      const hasEndpoints = sourcePoint && targetPoint
        && Number.isFinite(Number(sourcePoint.x)) && Number.isFinite(Number(sourcePoint.y))
        && Number.isFinite(Number(targetPoint.x)) && Number.isFinite(Number(targetPoint.y))
      const midpoint = hasEndpoints
        ? { x: (Number(sourcePoint.x) + Number(targetPoint.x)) / 2, y: (Number(sourcePoint.y) + Number(targetPoint.y)) / 2 }
        : edge.midpoint()
      const flag = relationFlags[String(edge.data('relationKey') || edge.id())]
      const sourceLabel = edge.source().data('label') || edge.source().id()
      const targetLabel = edge.target().data('label') || edge.target().id()
      return {
        id: edge.id(),
        count: Number(flag.count || 0),
        blocking: Boolean(flag.blocking),
        x: Math.round(midpoint.x + 8),
        y: Math.round(midpoint.y - 10),
        tooltip: buildTooltip(`${sourceLabel} → ${targetLabel}`, flag),
      }
    })
    // 用户 2026-10-14：视野外的角标不渲染（同 updateAffectedNodeBadges 的说明）
    .filter(badge => isBadgeAnchorInsideCanvas(badge.x, badge.y))
}

function updateRelationConnectionHandles() {
  if (!cy || !props.canEdit) {
    relationConnectionHandles.value = []
    return
  }
  const showAll = props.editTool === 'addLink' || Boolean(connectionDrag.value)
  const focusId = hoveredConnectionHandleId.value || hoveredConnectionNodeId.value
  relationConnectionHandles.value = cy.nodes('.ontology-node')
    .filter(node => node.visible())
    .filter(node => showAll || String(node.id()) === focusId)
    .map(node => {
      // ⚠️ 必须排除标签：`renderedBoundingBox()` 默认**含 label**，点位被标签宽度推到很右边
      // （用户五十九次反馈"显示得也不对，离对象有点太远"就是这个原因）。
      const renderedBox = node.renderedBoundingBox({ includeLabels: false, includeOverlays: false })
      const centerY = Math.round((renderedBox.y1 + renderedBox.y2) / 2)
      return {
        id: node.id(),
        label: node.data('label') || node.data('name') || t('本体对象'),
        x: Math.round(renderedBox.x2 + CONNECTION_HANDLE_GAP + RELATION_CONNECTION_HANDLE_SIZE / 2),
        y: centerY,
      }
    })
}

function withSuppressedLayoutChange(action) {
  suppressLayoutChangeEmit += 1
  let asyncResult = false
  try {
    const result = action?.()
    if (result && typeof result.finally === 'function') {
      asyncResult = true
      return result.finally(() => {
        suppressLayoutChangeEmit = Math.max(0, suppressLayoutChangeEmit - 1)
      })
    }
    return result
  } finally {
    if (!asyncResult && suppressLayoutChangeEmit > 0) {
      suppressLayoutChangeEmit = Math.max(0, suppressLayoutChangeEmit - 1)
    }
  }
}

/**
 * 把宿主关心的节点的屏幕坐标报回去（宿主在圈里画属性标签 / 放展开按钮）。
 * 只报 `overlayNodeIds` 里的节点：全量报在大图上纯属浪费。
 */
function emitExpandedViewport() {
  if (!cy) return
  const ids = Array.isArray(props.overlayNodeIds) ? props.overlayNodeIds : []
  if (!ids.length) return
  const positions = {}
  for (const id of ids) {
    const node = cy.getElementById(resolveGraphNodeId(id))
    if (node?.length) {
      const position = node.renderedPosition()
      positions[String(id)] = { x: Number(position?.x || 0), y: Number(position?.y || 0) }
    }
  }
  emit('viewport-change', { zoom: Number(cy.zoom() || 1), positions })
}

/**
 * 把某个节点"闪一下"（宿主落库后的落点反馈；对应旧 DOM 星云的落点脉冲）。
 * 用临时的 cytoscape class，样式在下面 `.relation-flash`。
 */
function flashNode(id) {
  if (!cy || !id) return
  const node = cy.getElementById(resolveGraphNodeId(id))
  if (!node?.length) return
  node.addClass('relation-flash')
  window.setTimeout(() => { if (cy && !cy.destroyed()) node.removeClass('relation-flash') }, 1400)
}

/**
 * 高亮"拖拽会落到的节点"（宿主拖字段/拖属性进来时的落点提示；同一时刻只亮一个）。
 * 传空串＝清掉高亮。
 */
function setDropHighlight(id) {
  if (!cy || cy.destroyed()) return
  cy.nodes('.relation-drop-target').removeClass('relation-drop-target')
  if (!id) return
  const node = cy.getElementById(resolveGraphNodeId(id))
  if (node?.length) node.addClass('relation-drop-target')
}

/** 把视野移到某个节点上（可选同时设定缩放）：宿主"放大到这个对象"用。 */
function focusNode(id, { zoom = 0 } = {}) {
  if (!cy || !id) return
  const node = cy.getElementById(resolveGraphNodeId(id))
  if (!node?.length) return
  withSuppressedLayoutChange(() => {
    const target = Number(zoom) > 0 ? Number(zoom) : Number(cy.zoom() || 1)
    cy.animate({ zoom: target, center: { eles: node } }, { duration: 280 })
  })
}

function scheduleRelationLayoutChangeEmit() {
  if (!cy || suppressLayoutChangeEmit > 0) return
  if (layoutChangeTimer) window.clearTimeout(layoutChangeTimer)
  layoutChangeTimer = window.setTimeout(() => {
    layoutChangeTimer = null
    if (!cy || suppressLayoutChangeEmit > 0) return
    emit('layout-change', exportRelationLayout())
  }, 360)
}

function clientPointToLocalPoint(event) {
  const rect = graphRef.value?.getBoundingClientRect?.()
  if (!rect) return { x: 0, y: 0 }
  return {
    x: event.clientX - rect.left,
    y: event.clientY - rect.top,
  }
}

function resolveRelationConnectionTarget(point = {}) {
  if (!cy || !point) return null
  const candidates = cy.nodes('.ontology-node')
    .filter(node => node.visible() && node.id() !== connectionDrag.value?.sourceId)
  let matched = null
  let minDistance = Number.POSITIVE_INFINITY
  candidates.forEach(node => {
    const position = node.renderedPosition()
    const dx = Number(point.x || 0) - position.x
    const dy = Number(point.y || 0) - position.y
    const distance = Math.sqrt((dx * dx) + (dy * dy))
    if (distance <= 34 && distance < minDistance) {
      matched = node
      minDistance = distance
    }
  })
  return matched
}

function updateConnectionTargetHighlight(targetId = '') {
  if (!cy) return
  cy.nodes('.ontology-node').removeClass('is-connection-target')
  if (targetId) cy.getElementById(String(targetId)).addClass('is-connection-target')
}

function startRelationConnectionDrag(handle, event) {
  if (!props.canEdit || !handle?.id || props.editTool === 'delete') return
  event.preventDefault()
  event.stopPropagation()
  hideStructureFocusAction()
  const point = clientPointToLocalPoint(event)
  connectionDrag.value = {
    sourceId: handle.id,
    sourceLabel: handle.label,
    startX: handle.x,
    startY: handle.y,
    endX: point.x,
    endY: point.y,
    targetId: '',
  }
  window.addEventListener('pointermove', updateRelationConnectionDrag)
  window.addEventListener('pointerup', finishRelationConnectionDrag)
}

function updateRelationConnectionDrag(event) {
  if (!connectionDrag.value) return
  const point = clientPointToLocalPoint(event)
  const target = resolveRelationConnectionTarget(point)
  connectionDrag.value = {
    ...connectionDrag.value,
    endX: point.x,
    endY: point.y,
    targetId: target?.id?.() || '',
  }
  updateConnectionTargetHighlight(connectionDrag.value.targetId)
}

function finishRelationConnectionDrag(event) {
  if (!connectionDrag.value) return
  const point = clientPointToLocalPoint(event)
  const target = resolveRelationConnectionTarget(point)
  const targetId = target?.id?.() || ''
  if (targetId && targetId !== connectionDrag.value.sourceId) {
    emit('add-link', { from: connectionDrag.value.sourceId, to: targetId })
  }
  window.removeEventListener('pointermove', updateRelationConnectionDrag)
  window.removeEventListener('pointerup', finishRelationConnectionDrag)
  updateConnectionTargetHighlight('')
  connectionDrag.value = null
}

function applyRelationLayout({ fit = true, force = false } = {}) {
  if (!cy) return Promise.resolve(false)
  const token = ++layoutRunToken
  const config = resolveRelationLayoutConfig({ force })
  if (config.name === 'semantic-network') {
    applySemanticRelationLayout({ fit })
    return Promise.resolve(true)
  }
  if (config.name === 'elk-smart') {
    return applyElkRelationLayout(config, { fit }).then(applied => {
      if (token !== layoutRunToken) return
      if (!applied) applyDagreRelationLayout(config, { fit })
      return true
    })
  }
  return withSuppressedLayoutChange(() => new Promise(resolve => {
    const layout = cy.layout({
      ...config,
      name: config.name,
      stop: () => {
        if (token !== layoutRunToken) {
          resolve(false)
          return
        }
        separateIsolatedNodes()
        if (fit) fitRelationGraph(52)
        updateAffectedNodeBadges()
        resolve(true)
      },
    })
    layout.run()
  }))
}

function separateIsolatedNodes() {
  if (!cy) return
  if (props.relationLayoutMode === 'semantic') return
  const isolated = cy.nodes('.ontology-node').filter(node => node.connectedEdges().length === 0)
  if (!isolated.length) return
  const nonIsolated = cy.nodes('.ontology-node').filter(node => node.connectedEdges().length > 0)
  const box = nonIsolated.length ? nonIsolated.boundingBox() : { x2: 0, y1: 0, h: 0 }
  const offset = props.relationLayoutMode === 'semantic' ? 64 : 180
  isolated.forEach((node, index) => {
    node.position({
      x: box.x2 + offset,
      y: box.y1 + (index * 72) + 40,
    })
  })
}

function bindGraphEvents() {
  if (!cy) return
  cy.on('tap', event => {
    if (!structureFocusAction.value?.pinned) hideStructureFocusAction()
    // 用户 2026-09-30：**域节点不再算「画布空白」** —— 用户要求「点击对象、域都能锁定」，
    // 原来点域等于点空白（会清空选择、也不可能出现锁定条）。域改由下面的专用分支点选。
    const isCanvasSurface = event.target === cy
    if (isCanvasSurface) {
      hideStructureFocusAction()
      if (props.editTool === 'addNode') {
        emit('canvas-click', event.position)
        return
      }
      emit('canvas-empty-click')
    }
  })
  cy.on('tap', 'node.ontology-node', event => {
    const raw = event.target.data('raw')
    if (props.editTool === 'addLink') {
      emit('add-link', { node: raw, id: event.target.id() })
      return
    }
    if (props.editTool === 'delete') {
      emit('delete-target-click', { type: 'node', target: raw })
      return
    }
    updateStructureFocusAction(event.target, { pinned: true })
    // 点选 = 单选语义：先清掉其它 :selected，避免"随手点几下"堆成假的批量选择
    // （批量只来自框选，框选走 boxend，不经过这里）。
    cy.nodes('node.ontology-node:selected').not(event.target).unselect()
    if (!event.target.selected()) event.target.select()
    /**
     * 修饰键一并带出去（用户七十七次反馈）：宿主用 Ctrl/⌘+单击 = 加入/移出「待定对象」。
     * cytoscape 的原始 DOM 事件在 `event.originalEvent` 上；取不到就当成没按修饰键。
     */
    const original = event.originalEvent || {}
    emit('node-click', raw, {
      ctrlKey: Boolean(original.ctrlKey),
      metaKey: Boolean(original.metaKey),
      shiftKey: Boolean(original.shiftKey),
      altKey: Boolean(original.altKey),
    })
  })
  cy.on('dbltap', 'node.ontology-node', event => {
    if (['addLink', 'addNode', 'delete'].includes(props.editTool)) return
    emit('node-double-click', event.target.data('raw'))
  })
  // 框选/点选/取消选择都同步一次数量（cytoscape 逐元素发 select/unselect，无需再算包围盒）
  cy.on('select unselect', 'node.ontology-node', syncSelectedNodeCount)
  // 框选结果要**同步回画布自己的选中态**（用户三十四次反馈：左画布拖选完右侧面板会认，图谱里框选完画布却不认）。
  // 载荷与 `node-click` 同一形状（原始节点对象数组），画布那边折成 `object:<bucketKey>`。
  let boxStartPoint = null
  cy.on('boxstart', event => {
    const original = event.originalEvent
    boxStartPoint = original ? { x: original.clientX, y: original.clientY } : null
  })
  cy.on('boxend', event => {
    syncSelectedNodeCount()
    const original = event.originalEvent
    const end = original ? { x: original.clientX, y: original.clientY } : null
    const rect = (boxStartPoint && end)
      ? {
        x1: Math.min(boxStartPoint.x, end.x),
        y1: Math.min(boxStartPoint.y, end.y),
        x2: Math.max(boxStartPoint.x, end.x),
        y2: Math.max(boxStartPoint.y, end.y),
      }
      : null
    // 除了**对象圆**，还要把**屏幕矩形**一并回传：画布上的"属性胶囊"是 DOM 覆盖层（不是 cytoscape 节点），
    // 只有宿主能命中它们（用户四十一次反馈：右侧画布框选不到多个字段）。
    emit('selection-change', {
      nodes: cy.nodes('node.ontology-node:selected').map(node => node.data('raw')).filter(Boolean),
      rect,
      additive: Boolean(original?.ctrlKey || original?.metaKey || original?.shiftKey),
    })
    boxStartPoint = null
  })
  // 框选时按住 Ctrl/⌘/Shift = 追加（与左画布框选的 additive 语义一致）；松开恢复"替换"
  const onModifierDown = (event) => {
    if (event.key === 'Control' || event.key === 'Meta' || event.key === 'Shift') {
      try { cy.selectionType('additive') } catch { /* 老版本忽略 */ }
    }
  }
  const onModifierUp = (event) => {
    if (event.key === 'Control' || event.key === 'Meta' || event.key === 'Shift') {
      try { cy.selectionType('single') } catch { /* 老版本忽略 */ }
    }
  }
  window.addEventListener('keydown', onModifierDown)
  window.addEventListener('keyup', onModifierUp)
  onBeforeUnmount(() => {
  hasPerformedInitialLayout = false
    window.removeEventListener('keydown', onModifierDown)
    window.removeEventListener('keyup', onModifierUp)
  })
  // 用户 2026-09-30：**域节点也可点选**（用于在图中直接对域加锁/解锁），与对象同样走单选语义。
  cy.on('tap', 'node.domain-compound', event => {
    if (props.editTool === 'addNode' || props.editTool === 'addLink' || props.editTool === 'delete') return
    cy.nodes(':selected').not(event.target).unselect()
    if (!event.target.selected()) event.target.select()
    syncSelectedNodeCount()
  })
  cy.on('boxend', syncSelectedNodeCount)
  /**
   * ⚠️ 右键要绑 **`cxttap`**，不是 `contextmenu`：cytoscape 的手势事件名是 `cxttap/cxttapstart/…`，
   * 绑 `contextmenu` 在实测里**从不触发**（本文件原来那两条 `cy.on('contextmenu', …)` 其实就是死代码，
   * 关系图谱的"右键在对象视图中查看"一直没生效——那个浮出操作默认关闭，所以没人发现）。
   * 这里统一改用 `cxttap`，并保留原来那条 `structure-focus` 的语义。
   */
  cy.on('cxttap', 'node.ontology-node', event => {
    event.originalEvent?.preventDefault?.()
    const raw = event.target.data('raw')
    hideStructureFocusAction()
    if (!props.objectContextActions) emit('structure-focus', raw)
    const original = event.originalEvent || {}
    emit('node-contextmenu', {
      target: raw,
      nodeId: String(event.target.id()),
      clientX: Number(original.clientX || 0),
      clientY: Number(original.clientY || 0),
    })
  })
  cy.on('cxttap', 'edge', event => {
    event.originalEvent?.preventDefault?.()
    const original = event.originalEvent || {}
    emit('edge-contextmenu', {
      target: event.target.data('raw'),
      edgeId: String(event.target.data('relationKey') || event.target.id()),
      clientX: Number(original.clientX || 0),
      clientY: Number(original.clientY || 0),
    })
  })
  // 业务域边框块（compound 父节点）也吃右键：宿主用它接"域"那套菜单
  // （旧 DOM 星云里域圆右键是同一套）。域 key 从节点 id `domain:<key>` 里解出来。
  cy.on('cxttap', 'node.domain-compound', event => {
    event.originalEvent?.preventDefault?.()
    const original = event.originalEvent || {}
    emit('domain-contextmenu', {
      domainKey: String(event.target.id()).replace(/^domain:/, ''),
      clientX: Number(original.clientX || 0),
      clientY: Number(original.clientY || 0),
    })
  })
  cy.on('cxttap', event => {
    if (event.target !== cy) return
    event.originalEvent?.preventDefault?.()
    const original = event.originalEvent || {}
    emit('canvas-contextmenu', {
      clientX: Number(original.clientX || 0),
      clientY: Number(original.clientY || 0),
    })
  })
  cy.on('tap', 'edge', event => {
    hideStructureFocusAction()
    const raw = event.target.data('raw')
    if (props.editTool === 'delete') {
      emit('delete-target-click', { type: 'link', target: raw })
      return
    }
    const original = event.originalEvent || {}
    emit('relation-click', raw, {
      ctrlKey: Boolean(original.ctrlKey),
      metaKey: Boolean(original.metaKey),
      shiftKey: Boolean(original.shiftKey),
    })
  })
  cy.on('mouseover', 'node.ontology-node', event => {
    // 连线点只在悬停这个对象时出现（用户五十九次反馈：默认不显示，挪上来才显示）
    showConnectionHandlesFor(String(event.target.id()))
    if (props.editTool === 'delete') emit('delete-target-hover', { type: 'node', target: event.target.data('raw') })
    updateStructureFocusAction(event.target)
    // 悬停卡（宿主显示与左侧画布同一张卡）：带节点屏幕坐标，宿主自己决定摆哪儿
    const position = event.target.renderedPosition()
    const rect = graphRef.value?.getBoundingClientRect?.()
    emit('node-hover', {
      target: event.target.data('raw'),
      nodeId: String(event.target.id()),
      // 屏幕上（client）的位置：宿主用它摆卡
      clientX: Number(rect?.left || 0) + Number(position?.x || 0),
      clientY: Number(rect?.top || 0) + Number(position?.y || 0),
    })
  })
  cy.on('mouseover', 'edge', event => {
    scheduleStructureFocusActionHide()
    if (props.editTool === 'delete') emit('delete-target-hover', { type: 'link', target: event.target.data('raw') })
    // 关系线的**简要说明**（用户 2026-10-13："鼠标挪上去要有简要的说明解释"）：
    // 说清这条线是谁到谁、会不会产生数据、是不是跨域；摆在这条线的中点（不跟手晃）。
    edgeTip.value = relationEdgeTip(event.target)
    // 关系治理徽标改为悬停才显示（见 updateGovernanceBadges）
    updateAffectedNodeBadges()
  })
  cy.on('mouseout', 'node, edge', event => {
    if (event.target?.isNode?.()) {
      // 离开节点 ⇒ 连线点跟着收（延迟 220ms，给「从节点挪到旁边那个点」留出余量）
      if (String(event.target.id()) === hoveredConnectionNodeId.value) scheduleConnectionHandleHide()
      scheduleStructureFocusActionHide()
      emit('node-leave', { nodeId: String(event.target.id()) })
    } else {
      // 离开关系线 ⇒ 收掉那条简要说明与关系治理徽标
      edgeTip.value = null
      updateAffectedNodeBadges()
    }
    if (props.editTool === 'delete') emit('delete-target-hover', { type: null, target: null })
  })
  /**
   * 展开态节点的屏幕坐标：宿主拿它在圈里画属性标签（DOM 覆盖层）。
   * 只报 `expandedNodeIds` 里的节点（通常 1~3 个），全量报在大图上会是白白的开销。
   */
  const emitViewportForExpanded = () => emitExpandedViewport()
  /**
   * 用户 2026-10-16（真机反馈）：**拖业务域框 / 拖对象 / 拖画布时，部分黄点红点不跟着走**。
   *
   * 角标是 DOM 覆盖层，位置来自 `renderedBoundingBox()/midpoint()`（渲染坐标）⇒ 必须跟着图元动。
   * 原实现只绑 `pan zoom position`：**拖动 compound（业务域）时，子节点是被 compound 带着动的，
   * 不保证逐节点触发 `position`** ⇒ 子节点上的角标留在原处 = "部分跟、部分不跟"。
   * 这里补上 `drag free`（拖拽中/拖拽结束）并用 rAF 节流，避免拖拽过程每帧重算造成卡顿。
   */
  let badgeSyncFrame = 0
  const scheduleBadgeSync = (syncViewport = false) => {
    if (badgeSyncFrame) return
    badgeSyncFrame = window.requestAnimationFrame(() => {
      badgeSyncFrame = 0
      updateAffectedNodeBadges()
      updateRelationConnectionHandles()
      if (syncViewport) emitViewportForExpanded()
    })
  }
  cy.on('pan zoom position drag free', () => {
    relationZoom.value = cy.zoom()
    // 画布一动，线的中点就变了 ⇒ 收掉那条说明（避免悬在一个已经不在那儿的位置）
    if (edgeTip.value) edgeTip.value = null
    emit('zoom-change', relationZoom.value)
    emitViewportForExpanded()
    scheduleBadgeSync()
    // 标签字号随缩放反向补偿（缩小时自动放大）⇒ 对象名/域标题"一直看得见"，与左画布同一口径
    scheduleLabelZoomCompensation()
    if (structureFocusAction.value?.id) {
      const node = cy.getElementById(structureFocusAction.value.id)
      if (node?.length) updateStructureFocusAction(node, { pinned: structureFocusAction.value.pinned })
    }
    scheduleRelationLayoutChangeEmit()
  })
  // 布局结束（ELK/dagre 落位、域框重排）后必须再对一次：那一刻图元位置一次性定了，角标不能停在旧位置。
  cy.on('layoutstop', () => scheduleBadgeSync(true))
  cy.on('resize', () => {
    updateAffectedNodeBadges()
    updateRelationConnectionHandles()
    if (structureFocusAction.value?.id) {
      const node = cy.getElementById(structureFocusAction.value.id)
      if (node?.length) updateStructureFocusAction(node, { pinned: structureFocusAction.value.pinned })
    }
  })
}

/**
 * 标签字号**随缩放反向补偿**（与左画布同一口径 `clamp(1, 1/zoom, 3)`）。
 *
 * 用户四十八次反馈："右侧画布缩放后对象名字都看不到了" —— 原来是宿主在远档把名字整段藏掉，
 * 而且字号本身不补偿：35% 缩放下 12px 标签只剩约 4px，等于没有。
 * 现在**名字一直显示**，字号随缩放反向放大（屏幕上恒定 ≈12/13px），和左侧表名/字段名手感一致。
 * 注意：`node`（通用）必须排在两个具体选择器**之前**，后设置的才会赢。
 */
const LABEL_ZOOM_RULES = [
  // 兜底 margin 必须是**负值**：valign 统一成 `top` 后，正 margin 会把名字推回圆内/圆下
  // （用户七十一次反馈：名字位置要三处统一；域框标题例外，它本来就在框内顶部，见 domain-compound）
  { selector: 'node', fontSize: 13, marginY: -8 },
  { selector: 'node.ontology-node', fontSize: 12, marginY: -8 },
  { selector: 'node.domain-compound', fontSize: 12, marginY: 5 },
]
let labelZoomFrame = 0
/**
 * 字号反向补偿（屏幕字号恒定）。
 *
 * 用户八十五次反馈：「项目 409 的关系图谱，缩放等操作非常卡顿」——用 CDP 采样抓到 CPU 热点**全在 cytoscape 样式引擎**
 * （`parsedStyle` / `updateStyleHints` / `applyContextStyle` / `applyBypass`）：因为这里**每帧**都对每个元素
 * `node.style({...})` 重写字号与 margin（100 节点 × 每帧 ⇒ 样式风暴 + GC）。实测 409（100 节点 / 115 边）：
 * 帧中位 26.4ms、p95 53.2ms。
 *
 * 两条降本措施：
 *  ① **`pan` 不需要补偿**（字号只跟 zoom 有关）⇒ 用"上次补偿时的缩放"做门槛，zoom 没变直接返回；
 *  ② zoom 变化小于 2% 也跳过（平滑滚轮的相邻帧变化很小）⇒ 补偿次数从"每帧"降到几次；
 *     缩放停止后再**强制补一次**（见 `scheduleLabelZoomCompensation` 的 tail 定时器），保证最终字号准确。
 */
let lastCompensatedZoom = 0
function applyLabelZoomCompensation(force = false) {
  if (!cy) return
  const zoom = Number(cy.zoom()) || 1
  if (!force && lastCompensatedZoom > 0 && Math.abs(zoom - lastCompensatedZoom) / lastCompensatedZoom < 0.02) return
  lastCompensatedZoom = zoom
  const scale = Math.min(3, Math.max(1, 1 / zoom))
  cy.batch(() => {
    for (const rule of LABEL_ZOOM_RULES) {
      cy.elements(rule.selector).forEach(node => {
        // margin 用**元素自己的基准值**缩放（展开态是负值＝名字在圆上方，缩小时也要保持在上方）
        const baseMargin = Number(node.data('labelMarginY'))
        node.style({
          'font-size': Number((rule.fontSize * scale).toFixed(2)),
          'text-margin-y': Number(((Number.isFinite(baseMargin) ? baseMargin : rule.marginY) * scale).toFixed(2)),
        })
      })
    }
  })
}
let labelZoomTailTimer = 0
function scheduleLabelZoomCompensation() {
  // 缩放**停止**后强制补一次：中间帧可以跳（省样式重算），最终画面必须准。
  if (labelZoomTailTimer) window.clearTimeout(labelZoomTailTimer)
  labelZoomTailTimer = window.setTimeout(() => {
    labelZoomTailTimer = 0
    applyLabelZoomCompensation(true)
  }, 140)
  if (labelZoomFrame) return
  labelZoomFrame = window.requestAnimationFrame(() => {
    labelZoomFrame = 0
    applyLabelZoomCompensation()
  })
}
function renderGraph({ relayout = true, avoidAutoLayout = false } = {}) {
  if (!cy) return
  const previousLayout = !relayout ? exportRelationLayout() : null
  const prevNodeIds = new Set(cy.nodes().map(node => node.id()))
  const prevEdgeIds = new Set(cy.edges().map(edge => edge.id()))
  // 重建图元前先记下「每个对象属于哪个业务域」与「有哪些域框」，
  // 用于判断本轮是否只是域结构变了（对象/关系条数没变但分域变了）
  const prevDomainAssignment = new Map(
    cy.nodes('.ontology-node').map(node => [node.id(), String(node.data('domainKey') || '')]),
  )
  const prevDomainFrameIds = new Set(cy.nodes('.domain-compound').map(node => node.id()))
  hideStructureFocusAction()
  connectionDrag.value = null
  const { elements, classes, relationships, domainKeys, useDomainCompound } = buildRelationElements()
  // 重建图元会触发大量 position 事件：包在抑制区里，避免中间态被当成用户
  // 手动布局自动保存（否则切分域边框块时的整图/分域布局会被悄悄持久化）。
  withSuppressedLayoutChange(() => {
    cy.batch(() => {
      cy.elements().remove()
      cy.add(elements)
      // 图元整批重建会丢掉 per-element 样式 ⇒ 立刻按当前缩放补一次字号
      scheduleLabelZoomCompensation()
    })
  })
  // 图元整批重建后旧选择已不存在，数量归零，避免操作条停在过期选择上
  syncSelectedNodeCount()
  syncRelationStyles(classes, relationships)
  animateEnteringElements(prevNodeIds, prevEdgeIds)
  // 布局坐标不再持久化：初始加载与「重新计算布局」都始终由算法重新计算，
  // 避免浏览器里保存的旧坐标在算法升级后把新布局掩盖掉。
  // 仅「切换分域边框块」时保留当前坐标，避免无谓重排。
  // 局部更新（relayout=false）时，若本轮涌现出新本体节点（AI 建模新增对象），
  // 恢复旧坐标会让新节点全部叠在默认位置，检测到新节点就自动整图重排，
  // 让涌现出来的对象/业务域随每次写入获得合理位置，而不是堆叠在一起。
  const hasNewNodes = cy.nodes('.ontology-node').some(node => !prevNodeIds.has(node.id()))
  // 业务域变化（新建域 / 对象改派到别的域 / 域成员增删）不改变对象与关系条数，
  // 但语义布局是按域分簇的：不重排就会出现「域框还停在旧分组上、互相穿插」。
  // 这条和「新增对象」同等对待，否则对象/关系写入会涌现更新、域变化却不动。
  const domainChanged = domainStructureChanged({
    previousAssignment: prevDomainAssignment,
    nextAssignment: new Map(
      classes.map(item => [nodeId(item), nodeDomainKey(item) || '__ungrouped__']),
    ),
    previousFrameIds: prevDomainFrameIds,
    nextFrameIds: new Set([...domainKeys].map(key => `domain:${key}`)),
    singleGroup: !useDomainCompound,
  })
  // 用户 2026-09-29：有服务端保存的布局时**尊重用户手动布局** ——
  // 老模型刷新 = 原样恢复用户布局；新增对象 = 已保存节点保持原位、只给新节点定位；
  // 只有显式点「重新计算布局」(relayout=true) 才整图重排，不再"每次都完全重来"。
  /**
   * 服务端布局覆盖率：只统计「当前仍存在的节点」里有多少个拿到了保存坐标。
   * 以前用 Object.keys(savedPositions).length > 0，导致「保存过旧对象、但当前图元 id 全变了」
   * 也被当成有布局；现在按 id 命中，命中 0 个就按无保存布局处理（走算法布局）。
   */
  const savedPositionMap = props.savedPositions || {}
  const savedPositionCoverage = cy.nodes('.ontology-node').filter(node => {
    const saved = savedPositionMap[node.id()]
    return saved && Number.isFinite(Number(saved.x)) && Number.isFinite(Number(saved.y))
  }).length
  const hasSavedPositions = savedPositionCoverage > 0
  // 尺寸变化的节点（画布上展开/收起对象属性）：**不整图重排**，只在下面把邻居推开一点点。
  const resizedNodeIds = cy.nodes('.ontology-node')
    .filter(node => {
      const prev = lastVisualSizes.get(node.id())
      return prev !== undefined && prev !== Number(node.data('visualSize') || 0)
    })
    .map(node => node.id())
  /**
   * 变大的 / 变小的（用户六十三次反馈："所有对象展开后再重新收起，需要恢复原来的布局，否则就太稀疏了"）。
   * 原来只有"展开时把邻居推开"（`relaxOverlaps`），收起时没人把它们挪回去 ⇒ 越展开越散。
   * 现在：**第一次展开前**留一份布局快照；等**全部收起**之后按快照原样恢复。
   */
  const prevVisualSizes = new Map(resizedNodeIds.map(id => [id, Number(lastVisualSizes.get(id) || 0)]))
  cy.nodes('.ontology-node').forEach(node => lastVisualSizes.set(node.id(), Number(node.data('visualSize') || 0)))
  const grownNodeIds = resizedNodeIds.filter(id => Number(cy.getElementById(id).data('visualSize') || 0) > (prevVisualSizes.get(id) || 0))
  const shrunkNodeIds = resizedNodeIds.filter(id => Number(cy.getElementById(id).data('visualSize') || 0) < (prevVisualSizes.get(id) || 0))
  if (grownNodeIds.length && !expansionLayoutSnapshot && previousLayout) {
    // 快照 = 本次渲染**之前**的坐标（正是用户说的"原来的布局"）+ 当时的**基准尺寸**。
    // ⚠️ 不能用 `visualSize > 0` 判"是否展开"：收起态本来就有默认尺寸（38/46）⇒ 会永远判成"还展开着"、
    //    恢复分支永不触发（第一版就栽在这：实测 maxDrift 仍有 91.8px）。改成和**基准尺寸**比。
    const baselineSizes = new Map()
    cy.nodes('.ontology-node').forEach(node => {
      const id = node.id()
      baselineSizes.set(id, grownNodeIds.includes(id) ? (prevVisualSizes.get(id) || 0) : Number(node.data('visualSize') || 0))
    })
    expansionLayoutSnapshot = { layout: previousLayout, sizes: baselineSizes }
  }
  /** 现在还有对象处于"比基准更大"的展开态吗？ */
  const hasExpandedNow = Boolean(expansionLayoutSnapshot) && cy.nodes('.ontology-node').some(node => (
    Number(node.data('visualSize') || 0) > (expansionLayoutSnapshot.sizes.get(node.id()) ?? 0) + 1
  ))
  /**
   * 后台刷新（AI 写入触发）不走整图重排：ELK/fcose 在大图上单次数秒到数十秒，
   * 每写一次本体就重排一次会直接把页面卡死。刷新时只给"新出现的对象"安排一个
   * 邻接位置，已有的对象/域框保持原样；用户显式点「重新计算布局」才整图重排。
   */
  /**
   * 本体关系图（`relationLayoutMode === 'semantic'`）在新增对象/域变化时**必须整图重排**：
   * 语义布局是确定性的、毫秒级（dagre），而且只有整图重排才能保证新对象落进自己的域框。
   * 用户 2026-10-21 看到的"红点悬空"就是新增对象用了全图质心局部排位、跑出域框导致的。
   * 其它宿主（手动建模画布 = smart 布局 + 已保存坐标）仍保留"旧节点不动、新节点局部落位"。
   */
  /**
   * 有服务端保存坐标时，**任何拓扑变化都不整图重排**：
   *   · 已有节点严格保留用户拖出来的位置（这是本函数的唯一目的）；
   *   · 新增对象由下面的「按域局部落位」处理，不会跑到域框外；
   *   · 只有显式点「重新计算布局」(relayout=true) 或没有保存坐标时才整图重排。
   * 以前 semantic 模式在新增对象/域变化时强制整图重排 —— 用户只要 AI 写入过一次本体，
   * 之前拖好的布局就全被冲掉（真机 2026-11-04 反馈）。
   */
  const shouldRelayoutTopology = (hasNewNodes || domainChanged) && !hasSavedPositions
  const performedAutoLayout = relayout || (!avoidAutoLayout && shouldRelayoutTopology)
  if (performedAutoLayout) {
    /**
     * 口径：**自动重排只重排位置，不动用户的缩放**；只有显式 `relayout`（用户点「重新计算布局」）
     * 或「装下全部」才允许改缩放。这里记下当前缩放、重排后恢复，并补一次字号补偿。
     *
     * ⚠️ 但**首次布局必须照旧 fit**（大图首开要"一眼看全"，若也保留 zoom=1 会被截断）⇒
     * 只在"本次挂载已经布局过一次"之后才保留缩放。
     */
    const zoomBeforeAutoLayout = cy.zoom()
    const panBeforeAutoLayout = { ...cy.pan() }
    const keepUserZoom = !relayout && hasPerformedInitialLayout
    applyRelationLayout()
    hasPerformedInitialLayout = true
    if (keepUserZoom && Number.isFinite(zoomBeforeAutoLayout) && zoomBeforeAutoLayout > 0) {
      cy.zoom(zoomBeforeAutoLayout)
      cy.pan(panBeforeAutoLayout)
      scheduleLabelZoomCompensation()
      relationZoom.value = cy.zoom()
      emit('zoom-change', cy.zoom())
    }
  } else if (!hasSavedPositions && previousLayout && restoreRelationLayout(previousLayout)) {
    updateRelationConnectionHandles()
    emitExpandedViewport()
  }
  else {
    updateAffectedNodeBadges()
    emitExpandedViewport()
  }
  /**
   * 后台刷新的局部更新：只给新对象排位，不触发整图布局。
   *
   * ⚠️ 必须**按业务域分组**排位（用户 2026-10-21："画布中有很多红点位置不对"）：
   * 上一版把所有新对象堆到全图质心的网格里，AI 连续建模时新对象会被甩到
   * 别的域框外面，变成一堆悬空红点。这里改成：
   *   同一域的新对象围绕该域已有对象排；新域没有兄弟对象时围绕全图质心排，
   *   域框（compound）随子节点自动扩大，新对象始终落在自己的域里。
   */
  if (!performedAutoLayout && !relayout && (hasNewNodes || domainChanged)) {
    // 只给「真正新增且没有保存坐标」的节点局部排位；首屏挂载时 prevNodeIds 为空，
    // 以前会把所有节点都当新节点重新摆一遍，直接覆盖掉服务端保存的用户坐标
    // （真机 2026-11-04：保存后刷新仍是自动布局）。
    const freshNodes = cy.nodes('.ontology-node').filter(node => {
      if (prevNodeIds.has(node.id())) return false
      const saved = savedPositionMap[node.id()]
      return !(saved && Number.isFinite(Number(saved.x)) && Number.isFinite(Number(saved.y)))
    })
    if (freshNodes.length) {
      const positioned = cy.nodes('.ontology-node').filter(node => prevNodeIds.has(node.id()))
      let centerX = cy.width() / 2
      let centerY = cy.height() / 2
      if (positioned.length) {
        const sum = positioned.reduce((acc, node) => {
          const position = node.position()
          return { x: acc.x + position.x, y: acc.y + position.y }
        }, { x: 0, y: 0 })
        centerX = sum.x / positioned.length
        centerY = sum.y / positioned.length
      }
      const parentKeyOf = node => (node.parent().length ? String(node.parent().id()) : '')
      const freshByParent = new Map()
      freshNodes.forEach((node) => {
        const key = parentKeyOf(node)
        const list = freshByParent.get(key) || []
        list.push(node)
        freshByParent.set(key, list)
      })
      for (const [parentId, nodes] of freshByParent) {
        const siblings = positioned.filter(node => parentKeyOf(node) === parentId)
        let groupCenterX = centerX
        let groupCenterY = centerY
        if (siblings.length) {
          const sum = siblings.reduce((acc, node) => {
            const position = node.position()
            return { x: acc.x + position.x, y: acc.y + position.y }
          }, { x: 0, y: 0 })
          groupCenterX = sum.x / siblings.length
          groupCenterY = sum.y / siblings.length
        }
        const columnGap = 100
        const rowGap = 86
        const columns = Math.min(4, Math.max(1, Math.ceil(Math.sqrt(nodes.length))))
        nodes.forEach((node, index) => {
          const column = (index % columns) - (columns - 1) / 2
          const row = Math.floor(index / columns) - 0.5
          node.position({
            x: groupCenterX + column * columnGap,
            y: groupCenterY + row * rowGap,
          })
        })
      }
      updateRelationConnectionHandles()
      emitExpandedViewport()
    }
  }
  // 展开/收起之后局部避让（用户二十九次反馈）：保住所有已有坐标，只推重叠的邻居；
  // 域框（compound）随子节点自动变大，不需要额外处理。
  // ⚠️ 但**全部收起**时不该再避让，而是按"展开前快照"原样恢复（用户六十三次反馈）——
  // 否则每次展开都把邻居往外推一点，收起后回不来，图会越来越稀疏。
  if (!relayout && shrunkNodeIds.length && !hasExpandedNow && expansionLayoutSnapshot) {
    if (restoreRelationLayout(expansionLayoutSnapshot.layout)) {
      expansionLayoutSnapshot = null
      updateRelationConnectionHandles()
      emit('layout-change', exportRelationLayout())
      emitExpandedViewport()
    }
  } else if (!relayout && resizedNodeIds.length) {
    const { moved } = relaxOverlaps({ minGap: 26, lockedNodeIds: resizedNodeIds })
    if (moved) {
      updateRelationConnectionHandles()
      // 位置变了 ⇒ 让宿主把它记进布局（否则切远档/切视图回来又按旧坐标放，会再叠一次）
      emit('layout-change', exportRelationLayout())
      emitExpandedViewport()
    }
  }
}

function animateEnteringElements(prevNodeIds, prevEdgeIds) {
  const newNodes = cy.nodes().filter(node => !prevNodeIds.has(node.id()))
  const newEdges = cy.edges().filter(edge => !prevEdgeIds.has(edge.id()))
  if (!newNodes.length && !newEdges.length) return
  // 首次加载（此前无图元）不播动画，避免整图淡入造成视觉闪烁
  if (!prevNodeIds.size && !prevEdgeIds.size) return
  // 性能护栏：大图只打「本轮新增」高亮标记，不做逐元素淡入动画
  const animate = cy.nodes().length <= RELATION_ANIMATE_MAX_NODE_COUNT
  newNodes.addClass('relation-enter')
  newEdges.addClass('relation-enter')
  if (!animate) {
    window.setTimeout(() => {
      newNodes.removeClass('relation-enter')
      newEdges.removeClass('relation-enter')
    }, RELATION_ENTER_HIGHLIGHT_MS)
    return
  }
  // 淡入：先把新增元素压到透明，下一帧再动画回正常透明度，
  // 新节点/新边从画布中「生长」出来，而不是突然整体重排。
  const fadeTargets = newNodes.union(newEdges)
  fadeTargets.style('opacity', 0)
  window.requestAnimationFrame(() => {
    if (!cy || cy.destroyed()) return
    fadeTargets.animate(
      { style: { opacity: 1 } },
      { duration: RELATION_ENTER_FADE_MS, easing: 'ease-out' },
    )
  })
  window.setTimeout(() => {
    if (!cy || cy.destroyed()) return
    newNodes.removeClass('relation-enter').removeStyle('opacity')
    newEdges.removeClass('relation-enter').removeStyle('opacity')
  }, RELATION_ENTER_HIGHLIGHT_MS)
}

function createGraph() {
  if (!graphRef.value || cy) return
  cy = cytoscape({
    container: graphRef.value,
    minZoom: 0.08,
    maxZoom: 3,
    boxSelectionEnabled: !props.objectContextActions,
    /**
     * 大图（项目 409：100 对象 / 115 边）缩放卡顿的第二把刀（用户八十五次反馈）。
     * cytoscape 为密集图准备的两个视口优化：
     *  · `hideEdgesOnViewport`：pan/zoom **进行中**先不画边（只画节点），停下来再补全 —— 边的曲线绘制是大头；
     *  · `textureOnViewport`：pan/zoom 进行中用一张纹理快照平移/缩放，停下后再按新视口重绘。
     *
     * ⚠️ 2026-10-15（用户："在画布中拖动业务域、对象的时候，好像关系线条会消失看不见？"）：
     * **cytoscape 把"拖动节点"也算作视口变化** ⇒ 只要 `hideEdgesOnViewport: true`，
     * 用户一拖形状，全部关系线就"消失"，松手才回来。这个代价对常见规模（几十个对象）完全不值：
     * 拖拽正是用户要靠关系线判断"我把它拖到哪、跟谁连上了"的时刻。
     * ⇒ 关掉这两项（边在拖拽/缩放过程中始终可见）。如果将来又遇到 100+ 对象的卡顿，
     *    正确做法是**按图规模自适应**（节点数 > 60 才开），而不是无条件打开。
     */
    hideEdgesOnViewport: false,
    textureOnViewport: false,
    // 本体模型的关系图谱用左键拖空白平移，与业务流程画布一致。
    userPanningEnabled: props.objectContextActions,
    autoungrabify: false,
    style: [
      {
        selector: 'node',
        style: {
          height: RELATION_NODE_SIZE,
          width: RELATION_NODE_SIZE,
          label: 'data(label)',
          'font-size': 13,
          // 用户 2026-10-21：画布上的本体对象名称不要加粗（普通字重即可）。
          'font-weight': 400,
          color: '#0f172a',
          /**
           * 对象名**恒定在圆上方**（用户七十一次反馈："到底在上面还是下面？请统一，不要一会儿上一会儿下面"）。
           * 原来是 `bottom` + 正 margin ⇒ 关系图谱里名字在圆下方，而左画布表名在圆上方、手动画布展开态又在上方，
           * 三处各一套。现在统一成 `top` + 负 margin，与左画布表名/手动画布一致。
           */
          'text-valign': 'top',
          'text-halign': 'center',
          'text-margin-y': -8,
          'background-color': 'data(domainColor)',
          'border-width': 1.5,
          'border-color': '#ffffff',
          'overlay-opacity': 0,
        },
      },
      {
        selector: 'node.ontology-node.association-entity',
        style: { shape: 'diamond' },
      },
      {
        selector: 'node.ontology-node',
        style: {
          /**
           * ⚠️ 2026-10-13（用户："鼠标点在画布中时，圆圈的效果去掉，这个效果已经过时了"）：
           * cytoscape 对**按下的元素**默认画一层 20% 黑的 overlay —— 展开态对象本来填充很淡，
           * 一按下去就在那个位置浮出一个**灰盘子**（看着像点击涟漪，其实是按下态）。
           * 域框 `.domain-compound` 早就关了，对象节点漏了 ⇒ 这里补上。
           */
          'overlay-opacity': 0,
          height: 'data(visualSize)',
          width: 'data(visualSize)',
          'font-size': 12,
          // 名字位置/偏移随展开-收起变（展开时挪到圆**上方**，别被圈里的胶囊盖住）
          'text-valign': 'data(labelValign)',
          'text-margin-y': 'data(labelMarginY)',
          // 填充与描边同样由数据决定：**实心只留给收起态**，展开态是淡底 + 域色描边（用户四十九次反馈）
          'background-opacity': 'data(backgroundOpacity)',
          'border-width': 'data(borderWidth)',
          'border-color': 'data(borderColor)',
          'text-opacity': 'data(labelOpacity)',
          // 用户 2026-10-21：对象名称不要白色文字背景（画布更干净，靠文字描边/位置避让）。
        },
      },
      {
        selector: 'node.semantic-core',
        style: {
          'border-width': 3,
          'border-color': '#ffffff',
          'underlay-color': 'data(domainColor)',
          'underlay-opacity': 0.18,
          'underlay-padding': 6,
          // 核心对象也不必用粗体名称（用户要求对象名统一普通字重）。
          'font-weight': 400,
        },
      },
      {
        selector: 'node.affected-node',
        style: {
          'border-width': 2,
          'border-color': '#f59e0b',
          'underlay-color': '#f59e0b',
          'underlay-opacity': 0.12,
          'underlay-padding': 7,
        },
      },
      {
        selector: 'node.relation-enter',
        style: {
          'border-width': 2.5,
          'border-color': '#6366f1',
          'underlay-color': '#6366f1',
          'underlay-opacity': 0.22,
          'underlay-padding': 9,
          'transition-property': 'opacity',
          'transition-duration': 0.01,
        },
      },
      {
        // 落点反馈（宿主落库后调 `flashNode`）：对应旧 DOM 星云的落点脉冲
        selector: 'node.relation-flash',
        style: {
          'border-width': 3,
          'border-color': '#4f46e5',
          'underlay-color': '#6366f1',
          'underlay-opacity': 0.28,
          'underlay-padding': 12,
        },
      },
      {
        // 拖拽落点高亮（宿主调 `setDropHighlight`）：拖字段/属性到图谱节点上时亮出来
        selector: 'node.relation-drop-target',
        style: {
          'border-width': 3,
          'border-color': '#4f46e5',
          'underlay-color': '#818cf8',
          'underlay-opacity': 0.24,
          'underlay-padding': 10,
        },
      },
      {
        selector: 'edge.relation-enter',
        style: {
          'line-color': '#6366f1',
          'target-arrow-color': '#6366f1',
          'text-opacity': 0.96,
        },
      },
      {
        selector: 'node.domain-compound',
        style: {
          label: 'data(label)',
          'background-color': 'data(domainColor)',
          'background-opacity': 0.08,
          'border-width': 1.2,
          'border-style': 'dashed',
          'border-color': 'data(domainColor)',
          'font-size': 12,
          'font-weight': 700,
          color: '#475569',
          'text-valign': 'top',
          'text-halign': 'center',
          'text-margin-y': 5,
          'text-background-color': '#ffffff',
          'text-background-opacity': 0.86,
          'text-background-padding': 3,
          padding: 30,
        },
      },
      {
        selector: 'edge',
        style: {
          width: 'data(visualWidth)',
          label: 'data(label)',
          'font-size': 11,
          color: '#475569',
          'text-background-color': '#ffffff',
          'text-background-opacity': 0.86,
          'text-background-padding': 2,
          'line-color': '#94a3b8',
          'target-arrow-color': '#94a3b8',
          'target-arrow-shape': 'triangle',
          'curve-style': 'bezier',
          'control-point-step-size': 34,
          'arrow-scale': 0.8,
          opacity: 'data(visualOpacity)',
          'text-opacity': 'data(labelOpacity)',
        },
      },
      {
        /**
         * 跨域关系仍用实线，只用"更细 + 更淡"表达，避免与未安排实例生成的虚线混淆。
         */
        selector: 'edge.ring-label-dim',
        style: {
          'text-opacity': 0.4,
          'text-background-opacity': 0.55,
        },
      },
      {
        selector: 'edge.cross-domain-edge',
        style: {
          width: 1.5,
          opacity: 0.55,
          'line-style': 'solid',
          'line-color': '#94a3b8',
          'target-arrow-color': '#94a3b8',
          'text-opacity': 0.56,
        },
      },
      {
        selector: 'edge.cross-domain-edge.semantic-backbone-edge',
        style: {
          width: 2.1,
          opacity: 0.72,
          'line-style': 'solid',
          'line-color': '#94a3b8',
          'target-arrow-color': '#94a3b8',
          'text-opacity': 0.78,
        },
      },
      {
        // 尚未安排实例生成的关系（稍后配置 / 只写语义）统一用虚线；按数据生成保持实线。
        selector: 'edge.dashed-relationship-edge',
        style: {
          'line-style': 'dashed',
          'line-dash-pattern': [7, 5],
        },
      },
      {
        selector: '.is-dimmed',
        style: {
          opacity: 0.16,
        },
      },
      {
        selector: 'node.ontology-node.is-dimmed',
        style: {
          opacity: props.objectContextActions ? 0.1 : 0.16,
        },
      },
      {
        selector: 'edge.is-flowing',
        style: { 'line-style': 'dashed', 'line-dash-pattern': [7, 5], width: 2.5 },
      },
      {
        selector: 'edge.zero-sample-edge',
        style: {
          width: 3.4,
          opacity: 1,
          'line-color': '#dc2626',
          'target-arrow-color': '#dc2626',
          color: '#b91c1c',
          'text-opacity': 1,
        },
      },
      {
        selector: '.is-neighborhood',
        style: {
          opacity: 1,
        },
      },
      {
        selector: 'node.is-neighborhood',
        style: {
          'border-width': 2,
          'border-color': '#2563eb',
        },
      },
      {
        selector: 'edge.is-neighborhood',
        style: {
          width: 2.6,
          opacity: 0.96,
          'line-color': '#2563eb',
          'target-arrow-color': '#2563eb',
        },
      },
      {
        selector: 'node.is-neighborhood-center',
        style: {
          height: RELATION_SELECTED_NODE_SIZE,
          width: RELATION_SELECTED_NODE_SIZE,
          'border-width': 4,
          'border-color': '#1d4ed8',
          'underlay-color': '#2563eb',
          'underlay-opacity': 0.24,
          'underlay-padding': 9,
          opacity: 1,
          'background-opacity': 1,
          'text-opacity': 1,
          color: '#0f172a',
          'font-weight': 400,
          'font-size': 14,
        },
      },
      {
        selector: 'node.is-selected',
        style: {
          height: RELATION_SELECTED_NODE_SIZE,
          width: RELATION_SELECTED_NODE_SIZE,
          'border-width': 4,
          'border-color': '#1d4ed8',
          'underlay-color': '#2563eb',
          'underlay-opacity': 0.24,
          'underlay-padding': 9,
          opacity: 1,
          'background-opacity': 1,
          'text-opacity': 1,
          color: '#0f172a',
          'font-weight': 400,
          'font-size': 14,
        },
      },
      {
        selector: 'node.ontology-node:selected',
        style: {
          // 画布框选（cytoscape 原生 boxSelectionEnabled）没有任何默认视觉反馈，
          // 用户看不出"框住了哪几个"，这里补一个描边 + 底衬，供批量锁定前确认选择。
          'border-width': 3,
          'border-color': '#4f46e5',
          'underlay-color': '#4f46e5',
          'underlay-opacity': 0.18,
          'underlay-padding': 6,
        },
      },
      {
        /**
         * 展开态对象：**几何/底色/描边必须由展开态自己说了算**（用户 2026-10-19 真机）。
         *
         * 症状：手动画布里点/双击对象 → 属性胶囊铺开了，但外圈没出现，原来那颗小实心圆还留在原地；
         * 点一下空白画布（取消选中）才恢复正常。
         * 根因：`node.is-selected`（图谱给"选中"用的 48px 实心圆样式）优先级压过
         * `node.ontology-node` 里 `data(visualSize)` / `data(backgroundOpacity)` 那几条，
         * 于是"选中 + 展开"同时成立时圈被缩回 48px 实心。
         * 这里把展开态的几何/填充/描边放到样式表**最后**再落一次（选择器两个 class，特异性也压过
         * `node.is-selected`），选中光晕（underlay）与加粗名字保留 —— 选中反馈还在，圈不会被压小。
         * 只有宿主显式传 `expanded` 时才加这个 class（关系图谱本身不受影响）。
         */
        selector: 'node.ontology-node.is-expanded',
        style: {
          height: 'data(visualSize)',
          width: 'data(visualSize)',
          'background-opacity': 'data(backgroundOpacity)',
          'border-width': 'data(borderWidth)',
          'border-color': 'data(borderColor)',
        },
      },
      {
        selector: 'node.is-connection-target',
        style: {
          'border-width': 3,
          'border-color': '#22c55e',
          'underlay-color': '#22c55e',
          'underlay-opacity': 0.16,
          'underlay-padding': 9,
        },
      },
      {
        selector: 'edge.is-selected',
        style: {
          width: 4,
          opacity: 1,
          color: '#4338ca',
          'font-weight': 700,
          'text-background-opacity': 0.96,
          'line-color': '#4f46e5',
          'target-arrow-color': '#4f46e5',
          'arrow-scale': 1,
        },
      },
    ],
  })
  bindGraphEvents()
  // 2026-11-04：初次挂载不传 relayout=true —— 否则会把服务端保存的用户坐标整图重排掉，
  // 首屏算法布局随后又被自动保存覆盖（用户：保存后刷新又变回自动布局）。
  // 没有保存坐标时 renderGraph 内部的 shouldRelayoutTopology 仍会走自动布局，行为不变。
  renderGraph({ relayout: false })
  // 用户六十七次反馈：初次挂载时也**不要**因为"当前已有选中项"就把视野挪过去（选中 ≠ 要移动视野）。
  // 需要定位的入口走对外暴露的 `navigateToNode`（宿主显式调用），不在这里隐式触发。
}

function relayout(options = {}) {
  return applyRelationLayout({ fit: true, force: true, ...options })
}

function zoomBy(step = 0) {
  if (!cy) return
  const currentZoom = Number(cy.zoom() || 1)
  const nextZoom = Math.min(3, Math.max(0.15, Number((currentZoom + step).toFixed(2))))
  const rect = graphRef.value?.getBoundingClientRect?.()
  cy.zoom({
    level: nextZoom,
    renderedPosition: {
      x: Number(rect?.width || 0) / 2,
      y: Number(rect?.height || 0) / 2,
    },
  })
  relationZoom.value = nextZoom
  emit('zoom-change', nextZoom)
}

function getNodeClientPosition(nodeId) {
  if (!cy || !nodeId) return null
  let node = cy.getElementById(String(nodeId))
  if (!node || !node.length) {
    node = cy.nodes().filter(item => {
      const raw = item.data('raw') || {}
      return String(raw.class_name || raw.className || item.id()) === String(nodeId)
    }).first()
  }
  if (!node || !node.length) return null
  const position = node.renderedPosition()
  const rect = graphRef.value?.getBoundingClientRect?.()
  if (!rect) return null
  return {
    x: Number(rect.left || 0) + Number(position?.x || 0),
    y: Number(rect.top || 0) + Number(position?.y || 0),
  }
}

function fitView() {
  if (!cy) return
  fitRelationGraph(52)
}

function toggleDomainFrames() {
  showDomainFrames.value = !showDomainFrames.value
  emit('domain-frames-change', showDomainFrames.value)
  // 重建图元（去掉/恢复分域边框块），随后按当前模式重新布局：
  // 语义视图在隐藏边框块后改用整图环形布局（同一套环错开算法，不分域），
  // 重新显示边框块时恢复按域分簇布局；其他布局模式按普通节点整图重排。
  renderGraph({ relayout: false })
  if (props.relationLayoutMode === 'semantic') {
    applySemanticRelationLayout({ fit: true })
  } else {
    applyRelationLayout({ fit: true }).catch(() => {})
  }
}

function exportRelationLayout() {
  if (!cy) return null
  return {
    layout_mode: 'smart',
    // 记录保存时的分域边框块显示状态：恢复时与当前模式不一致的布局直接放弃，
    // 避免“隐藏边框块时保存的整图布局”在刷新后套到分域边框块上导致域框重叠。
    domain_frames: showDomainFrames.value,
    nodes: cy.nodes('.ontology-node').map(node => ({
      id: node.id(),
      x: node.position('x'),
      y: node.position('y'),
    })),
    viewport: {
      zoom: cy.zoom(),
      pan: cy.pan(),
    },
  }
}

/**
 * 归一化服务端读回的节点坐标。
 *
 * 用户 2026-09-30（真机 BUG：保存成功、刷新不回显）：服务端 `GET /ontology/{id}/layout` 返回的 `nodes`
 * 是**字典**（`id → {x,y}`，后端 `node_positions` 列就是 dict），而写入方向 `api.ontology.saveLayout`
 * 已把图组件导出的**数组**转成字典 —— 读取方向却一直没做**反向转换**，于是下面的
 * `Array.isArray(layout?.nodes)` 守卫永远为 false，直接 return false，坐标从未套用（随后走自动布局兜底）。
 * 这里兼容两种形状：数组直接用；字典转成 `[{id,x,y}]`。
 */
function normalizeSavedNodes(raw) {
  if (Array.isArray(raw)) return raw
  if (raw && typeof raw === 'object') {
    return Object.entries(raw).map(([id, point]) => ({
      id,
      x: point?.x,
      y: point?.y,
    }))
  }
  return []
}

function restoreRelationLayout(layout = null, { fit = false } = {}) {
  const savedNodes = normalizeSavedNodes(layout?.nodes)
  if (!cy || !savedNodes.length) return false
  // 保存布局时的分域边框块模式与当前不一致时拒绝恢复：
  // 刷新后画布默认按分域分簇布局，套用整图布局会让各域子节点互相穿插，
  // 域边框块（按子节点包围盒自动包裹）就会互相重叠。
  if (layout.domain_frames !== undefined && layout.domain_frames !== showDomainFrames.value) {
    return false
  }
  let restoredCount = 0
  const positionById = new Map(savedNodes.map(item => [String(item.id || ''), item]))
  withSuppressedLayoutChange(() => cy.batch(() => {
    cy.nodes('.ontology-node').forEach(node => {
      const saved = positionById.get(node.id())
      if (!saved || !Number.isFinite(Number(saved.x)) || !Number.isFinite(Number(saved.y))) return
      node.position({ x: Number(saved.x), y: Number(saved.y) })
      restoredCount += 1
    })
  }))
  if (!restoredCount) return false
  const zoom = Number(layout.viewport?.zoom)
  const pan = layout.viewport?.pan || {}
  withSuppressedLayoutChange(() => {
    if (Number.isFinite(zoom) && Number.isFinite(Number(pan.x)) && Number.isFinite(Number(pan.y))) {
      cy.zoom(zoom)
      cy.pan({ x: Number(pan.x), y: Number(pan.y) })
    } else if (fit) {
      fitRelationGraph(52)
    }
  })
  updateAffectedNodeBadges()
  return true
}

function navigateToNode(id) {
  if (!cy || !id) return
  const node = cy.getElementById(resolveGraphNodeId(id))
  if (!node.length) return
  // 用户 2026-09-25：点选对象后**不再自动放大**（右栏画布比原来窄很多，放大后反而看不到上下文）。
  // 只把节点滚到视野中心，缩放交给用户自己（滚轮/工具条）。
  withSuppressedLayoutChange(() => cy.animate({ center: { eles: node } }, { duration: 260 }))
}

/**
 * 指针处的对象节点（给宿主做"把字段拖到节点上"的命中用）——没有命中返回空串。
 *
 * 为什么必须由图谱自己算（用户 2026-10-10 十九次反馈）：
 * 宿主（手动建模画布）原来按**自己那套世界坐标**做几何命中，那套坐标只在旧 DOM 星云里成立；
 * 换成图谱渲染器后，节点是 canvas 画的、位置由 cytoscape 管，宿主拿不到 ——
 * 于是"把字段拖到图谱上的对象"要么落空、要么**静默落进一个看不见的对象**。
 * 这里用 cytoscape 自己的渲染包围盒判命中，宿主只问"这个屏幕点上是谁"。
 */
function hitTestNodeAt(clientX, clientY) {
  if (!cy) return ''
  const rect = graphRef.value?.getBoundingClientRect?.()
  if (!rect || !rect.width || !rect.height) return ''
  const x = Number(clientX) - rect.left
  const y = Number(clientY) - rect.top
  if (x < 0 || y < 0 || x > rect.width || y > rect.height) return ''
  const hits = cy.nodes('.ontology-node').filter(node => {
    const box = node.renderedBoundingBox({ includeLabels: false })
    return x >= box.x1 && x <= box.x2 && y >= box.y1 && y <= box.y2
  })
  return hits.length ? String(hits[0].id()) : ''
}

/**
 * 屏幕点 → **拖拽落点**（宿主把左栏表/字段拖到右侧画布时用）。
 *
 * `hitTestNodeAt` 只认对象节点，于是"拖到业务域框上"在图谱渲染器里**永远落空**
 * （用户 2026-10-19 报：落点只认对象圆，拖到域上不生效，而提示文案却写着域圈也行）。
 * 这里按"最具体优先"返回三层：
 *   1. `{kind:'object', nodeId}`：对象节点（并入该对象）；
 *   2. `{kind:'domain', domainKey}`：业务域框（compound 父节点）内部空白（在该域下新建对象）；
 *   3. `null`：图谱之外/没有命中（宿主自行决定空白画布语义）。
 * 域框是**视觉框架**且一定包住子节点，所以对象必须先判。
 */
function hitTestDropAt(clientX, clientY) {
  if (!cy) return null
  const rect = graphRef.value?.getBoundingClientRect?.()
  if (!rect || !rect.width || !rect.height) return null
  const x = Number(clientX) - rect.left
  const y = Number(clientY) - rect.top
  if (x < 0 || y < 0 || x > rect.width || y > rect.height) return null
  const objects = cy.nodes('.ontology-node').filter(node => {
    const box = node.renderedBoundingBox({ includeLabels: false })
    return x >= box.x1 && x <= box.x2 && y >= box.y1 && y <= box.y2
  })
  // 重叠时取渲染面积最小的（等价旧星云的"半径最小优先"）
  if (objects.length) {
    let best = objects[0]
    let bestArea = Infinity
    objects.forEach(node => {
      const box = node.renderedBoundingBox({ includeLabels: false })
      const area = Math.max(1, (box.x2 - box.x1) * (box.y2 - box.y1))
      if (area < bestArea) { best = node; bestArea = area }
    })
    return { kind: 'object', nodeId: String(best.id()) }
  }
  const frames = cy.nodes('.domain-compound').filter(node => {
    if (!node.visible()) return false
    const box = node.renderedBoundingBox({ includeLabels: true })
    return x >= box.x1 && x <= box.x2 && y >= box.y1 && y <= box.y2
  })
  if (frames.length) {
    // 域框不重叠（compound 是平铺的），有命中就取第一个
    const domainKey = String(frames[0].id()).replace(/^domain:/, '')
    return { kind: 'domain', domainKey }
  }
  return null
}

function navigateToRelation(relationOrFromClassName, toClassName) {
  if (!cy) return
  const relationKey = String(relationOrFromClassName || '')
  const elements = toClassName
    ? cy.elements().filter(item => {
        const raw = item.data('raw') || {}
        return item.data('relationKey') && String(raw.from_class) === relationKey && String(raw.to_class) === String(toClassName)
      })
    : relationElementsForKey(relationKey)
  // 同上：点选关系也不再自动放大，只居中。
  if (elements.length) withSuppressedLayoutChange(() => cy.animate({ center: { eles: elements.edges().connectedNodes().union(elements) } }, { duration: 260 }))
}

function updateStructureFocusAction(node, options = {}) {
  if (!node?.length || props.editTool !== 'select') {
    hideStructureFocusAction()
    return
  }
  keepStructureFocusActionVisible()
  const position = node.renderedPosition()
  structureFocusAction.value = {
    id: node.id(),
    raw: node.data('raw'),
    label: node.data('label') || t('本体对象'),
    x: Math.round(position.x + 32),
    y: Math.round(position.y - 38),
    pinned: Boolean(options.pinned),
  }
}

function keepStructureFocusActionVisible() {
  if (!structureFocusHideTimer) return
  window.clearTimeout(structureFocusHideTimer)
  structureFocusHideTimer = null
}

function scheduleStructureFocusActionHide() {
  if (structureFocusAction.value?.pinned) return
  keepStructureFocusActionVisible()
  structureFocusHideTimer = window.setTimeout(() => {
    structureFocusAction.value = null
    structureFocusHideTimer = null
  }, 420)
}

function hideStructureFocusAction() {
  keepStructureFocusActionVisible()
  structureFocusAction.value = null
}

function handleOpenStructureFocus() {
  const raw = structureFocusAction.value?.raw
  if (!raw) return
  hideStructureFocusAction()
  emit('structure-focus', raw)
}

// ── 画布框选 → 批量锁定（用户 2026-10-01）────────────────────────────
// 复用 cytoscape 自带的选择模型（boxSelectionEnabled，框选/点选都会置 :selected），
// 不新造一套多选状态；选中数量 > 0 时浮出操作条，锁的是"选中的本体对象"。
function syncSelectedNodeCount() {
  // 用户 2026-09-30：选中的「域」也要计入（域同样可锁定）。
  selectedNodeCount.value = cy ? cy.nodes('node.ontology-node:selected, node.domain-compound:selected').length : 0
}

function selectedOntologyItems() {
  if (!cy) return []
  return cy.nodes('node.ontology-node:selected, node.domain-compound:selected')
    .map(node => node.data('raw'))
    .filter(Boolean)
}

function emitSelectionLock(action) {
  const items = selectedOntologyItems()
  if (!items.length) return
  emit('lock-selection', { action, items })
}

function clearSelectedOntologyNodes() {
  if (!cy) return
  cy.nodes('node.ontology-node:selected').unselect()
  syncSelectedNodeCount()
}

onMounted(() => {
  // 用户 2026-09-29：已保存布局是**异步**读回的，图往往先建好；挂载后监听它变化并按"不重排"重建一次，
  // 即可原样恢复用户布局。注意：**必须放在 onMounted 内** —— 之前写在 setup 顶层曾导致整页白屏（真机复现）。
  watch(() => props.savedPositions, () => {
    if (!cy) return
    renderGraph({ relayout: false })
  }, { flush: 'post' })
  nextTick(() => {
    createGraph()
    if (graphRef.value) {
      resizeObserver = new ResizeObserver(() => {
        const bounds = graphRef.value?.getBoundingClientRect?.()
        const width = Number(bounds?.width || 0)
        if (width <= 0 || Number(bounds?.height || 0) <= 0) {
          graphWasHidden = true
          if (resizeFitTimer) window.clearTimeout(resizeFitTimer)
          resizeFitTimer = null
          return
        }
        const becameVisible = graphWasHidden
        graphWasHidden = false
        const widthChanged = width > 0 && Math.abs(width - lastGraphWidth) > 1
        lastGraphWidth = width || lastGraphWidth
        cy?.resize()
        updateAffectedNodeBadges()
        updateRelationConnectionHandles()
        /**
         * 用户八十一次反馈：「拖动中间的分隔条时，右侧画布有时候不可见或者闪烁」。
         *
         * 根因：拖分隔条会让容器宽度**每帧变化** ⇒ 这里每帧都排队一次 `fitRelationGraph(52)`
         * （80ms 防抖在连续拖动中会被不断重置，但帧间一停顿就真的执行）⇒ 视野被反复重排/缩放，
         * 窄宽度下 fit 还会把图缩到极小 ⇒ 看起来"空白 + 闪烁"。
         *
         * 口径：**拖分隔条期间只 resize、不 fit**；拖完也不 fit（与"自动重排不动用户缩放"一致）。
         * 真正需要装下全部时，用户自己点「装下全部」（或显式重新计算布局）。
         */
        if (props.suspendResizeFit) {
          if (resizeFitTimer) { window.clearTimeout(resizeFitTimer); resizeFitTimer = null }
          return
        }
        // 标签切换/全屏还原可能宽度相同，仅高度从 0 恢复；也必须重绘并恢复视口。
        if (widthChanged || becameVisible) {
          if (resizeFitTimer) window.clearTimeout(resizeFitTimer)
          resizeFitTimer = window.setTimeout(() => {
            resizeFitTimer = null
            cy?.resize()
            if (becameVisible) cy?.forceRender()
            // Coordinates are persisted in graph space. A resize should only
            // refit the viewport, otherwise a saved layout is overwritten on refresh.
            fitRelationGraph(52)
          }, 180)
        }
      })
      resizeObserver.observe(graphRef.value)
    }
  })
})

onBeforeUnmount(() => {
  hasPerformedInitialLayout = false
  hideStructureFocusAction()
  if (resizeFitTimer) window.clearTimeout(resizeFitTimer)
  resizeFitTimer = null
  if (layoutChangeTimer) window.clearTimeout(layoutChangeTimer)
  layoutChangeTimer = null
  window.removeEventListener('pointermove', updateRelationConnectionDrag)
  window.removeEventListener('pointerup', finishRelationConnectionDrag)
  resizeObserver?.disconnect()
  resizeObserver = null
  stopRelationFlow()
  cy?.destroy()
  cy = null
})

/**
 * 用户 2026-10-21（"页面很卡"）：大规模本体（86 对象 / 3261 属性）下，深度 watch 会
 * 递归遍历整份 graphData（含每个对象的 attributes 及其 raw/metadata），单次主线程可达数十秒；
 * 父组件每次都是整体替换 graphData（computed 返回新对象），**浅 watch 已足够触发重绘**。
 * 若将来确有原地修改数组的需求，请改由父组件替换引用，不要恢复 deep:true。
 */
watch(() => props.graphData, () => {
  // 提示保存的是旧边数据的投影；模型替换时清除，避免继续展示旧生成意图。
  edgeTip.value = null
  renderGraph({ relayout: false })
})
watch(() => [props.relationDomainFilter, props.relationGroupFilter], () => renderGraph())
watch(() => [props.highlightedNodeId, props.highlightedRelationId, props.highlightedRelationIds, props.relationNeighborhoodDepth, props.dimRelationLabels], () => {
  const { classes, relationships } = resolveFilteredGraph()
  syncRelationStyles(classes, relationships)
  /**
   * 用户六十七次反馈：「点击了某个对象，或者选中了某个关系后，不应该自动将画布的中心改变，这个不需要。」
   *
   * 这里原来会 `navigateToNode / navigateToRelation` 把视野平移到选中项 ⇒ 每点一下画布就"自己跳一下"，
   * 连续点几个对象时非常晕。**选中 ≠ 要移动视野**，所以高亮只做样式同步。
   * 真正需要"定位过去"的场景（搜索命中、跨面板跳转、宿主自己的定位入口）改由对外暴露的
   * `navigateToNode / navigateToRelation` 显式调用（见 `defineExpose`），不再由高亮状态隐式触发。
   */
})
watch(() => [props.editTool, props.linkSourceId], () => {
  const { classes, relationships } = resolveFilteredGraph()
  syncRelationStyles(classes, relationships)
})
watch(() => props.canEdit, () => updateRelationConnectionHandles())
watch(() => props.zeroSampleRelationIds, () => {
  if (!cy) return
  const activeIds = new Set((props.zeroSampleRelationIds || []).map(String))
  cy.edges('.ontology-edge').forEach(edge => edge.toggleClass('zero-sample-edge', activeIds.has(String(edge.data('relationKey') || edge.id()))))
}, { deep: true })
// 治理待办加载/刷新后，同步更新图谱上的问题徽标
watch(() => props.governanceIssueFlags, () => updateAffectedNodeBadges(), { deep: true })
// 加锁/解锁后同步图谱上的「锁」徽标（deep：宿主换整个数组也认）
watch(() => props.ontologyLocks, () => updateLockedNodeBadges(), { deep: true })

defineExpose({
  relayout,
  /** 平移模式开关（用户三十四次反馈：空格+左键 / 中键拖动 = 平移，与左画布一致）。
   *  `true` = 打开左键平移（同时关掉框选）；`false` = 还原"左键拖空白＝框选"。 */
  setPanMode,
  exportRelationLayout,
  restoreRelationLayout,
  navigateToNode,
  navigateToRelation,
  zoomBy,
  fitView,
  /** 屏幕点 → 对象节点 id（宿主拖字段落点用；没有命中返回空串）。 */
  hitTestNodeAt,
  /** 屏幕点 → 拖拽落点（对象 / 业务域框 / null；宿主拖字段落点用，见函数注释）。 */
  hitTestDropAt,
  /** 把某节点闪一下（宿主落库后的落点反馈）。 */
  flashNode,
  /** 高亮"拖拽会落到的节点"（空串＝清掉）。 */
  setDropHighlight,
  /** 视野移到某节点（可选同时设缩放）。 */
  focusNode,
  /** 节点在视口中的 client 坐标（跨画布连线锚点用）。 */
  getNodeClientPosition,
})
</script>

<template>
  <div
    class="workbench-relation-graph-wrap"
    :data-selected-count="selectedNodeCount"
  >
    <div
      v-if="affectedClassNames.length"
      class="change-affected-badge"
    >
      <span /> {{ $t('受影响对象 \u007b0\u007d', [affectedClassNames.length]) }}
    </div>
    <div
      ref="graphRef"
      class="workbench-relation-graph"
      :class="{
        'is-delete-mode': editTool === 'delete',
        'is-add-link-mode': editTool === 'addLink',
      }"
      @contextmenu.prevent
      @pointerdown="handleMiddleButtonPan"
      @wheel="handleWheelZoom"
    />
    <!-- 关系线的悬停简要说明（用户 2026-10-13）：摆在这条线的中点，不吃指针事件 -->
    <div
      v-if="edgeTip"
      class="relation-edge-tip"
      :class="{ 'is-semantic': edgeTip.semanticOnly }"
      :style="{ left: `${edgeTip.x}px`, top: `${edgeTip.y}px` }"
    >
      <strong>{{ edgeTip.label }}</strong>
      <span class="relation-edge-tip__path">{{ edgeTip.path }}</span>
      <em class="relation-edge-tip__note">{{ edgeTip.note }}</em>
      <em v-if="edgeTip.crossDomain" class="relation-edge-tip__tag">{{ $t('跨业务域') }}</em>
    </div>
    <div class="relation-canvas-corner-tools" role="toolbar" :aria-label="$t('关系画布工具')">
      <div v-if="canEdit && showCommands" class="relation-canvas-command-group" role="group" :aria-label="$t('关系编辑')">
        <a-tooltip :title="$t('选择对象或关系')">
          <a-button
            class="relation-canvas-command-button"
            :class="{ active: editTool === 'select' }"
            type="text"
            :aria-label="$t('选择对象或关系')"
            @click.stop="emit('edit-tool-change', 'select')"
          >
            <SelectOutlined />
          </a-button>
        </a-tooltip>
        <a-tooltip v-if="!hideAddNodeTool" :title="$t('新建本体对象')">
          <a-button
            class="relation-canvas-command-button"
            :class="{ active: editTool === 'addNode' }"
            type="text"
            :aria-label="$t('新建本体对象')"
            @click.stop="emit('edit-tool-change', 'addNode')"
          >
            <PlusOutlined />
          </a-button>
        </a-tooltip>
        <a-tooltip :title="$t('删除对象或关系')">
          <a-button
            class="relation-canvas-command-button"
            :class="{ active: editTool === 'delete' }"
            type="text"
            :aria-label="$t('删除对象或关系')"
            @click.stop="emit('edit-tool-change', 'delete')"
          >
            <DeleteOutlined />
          </a-button>
        </a-tooltip>
      </div>
      <div v-if="showCommands" class="relation-canvas-command-group" role="group" :aria-label="$t('关系布局')">
        <!-- 用户 2026-09-30：**移除自动保存开关** —— 自动保存与手动保存并存即可，不需要让用户切来切去；
             这里的按钮只负责"手动保存"（自动保存始终生效，见 ProjectWorkbench 的 autoSaveLayout）。
             布局持久化在**服务器**（PUT /v1/ontology/{id}/layout），不使用浏览器存储。 -->
        <a-tooltip :title="$t('保存布局：立即把当前布局写入服务器')">
          <a-button
            class="relation-canvas-command-button"
            type="text"
            :aria-label="$t('保存布局')"
            @click.stop="emit('save-layout-request', exportRelationLayout())"
          >
            <CloudUploadOutlined />
          </a-button>
        </a-tooltip>
        <a-tooltip :title="$t('重新计算布局')">
          <a-button
            class="relation-canvas-command-button"
            type="text"
            :aria-label="$t('重新计算布局')"
            @click.stop="emit('relayout-request')"
          >
            <ReloadOutlined />
          </a-button>
        </a-tooltip>
        <a-tooltip
          :title="showDomainFrames ? $t('隐藏各业务分域的边框块') : $t('显示各业务分域的边框块')"
        >
          <a-button
            class="relation-canvas-command-button"
            :class="{ active: showDomainFrames }"
            type="text"
            :aria-label="showDomainFrames ? $t('隐藏各业务分域的边框块') : $t('显示各业务分域的边框块')"
            @click.stop="toggleDomainFrames"
          >
            <BorderOuterOutlined />
          </a-button>
        </a-tooltip>
      </div>
      <div v-if="showCommands" class="relation-canvas-command-group" role="group" :aria-label="$t('关系连接诊断')">
        <a-tooltip :title="zeroSampleRelationsHighlighted
          ? $t('关闭样本试连为 0 的关系高亮（{0} 条）', [zeroSampleRelationCount])
          : $t('高亮样本试连为 0 的关系（{0} 条）', [zeroSampleRelationCount])">
          <a-button
            class="relation-canvas-command-button zero-sample-diagnostic"
            :class="{ active: zeroSampleRelationsHighlighted }"
            type="text"
            :aria-label="$t('样本试连为 0 的关系')"
            :aria-pressed="zeroSampleRelationsHighlighted"
            @click.stop="emit('toggle-zero-sample-relations')"
          >
            <WarningOutlined />
          </a-button>
        </a-tooltip>
      </div>
      <WorkbenchCanvasZoom
        class="relation-canvas-zoom"
        :value="relationZoom"
        @zoom-out="zoomBy(-0.1)"
        @reset="fitView"
        @zoom-in="zoomBy(0.1)"
      />
    </div>
    <svg
      v-if="connectionDrag"
      class="relation-connection-preview"
      aria-hidden="true"
    >
      <path
        :d="`M ${connectionDrag.startX} ${connectionDrag.startY} C ${connectionDrag.startX + 72} ${connectionDrag.startY}, ${connectionDrag.endX - 72} ${connectionDrag.endY}, ${connectionDrag.endX} ${connectionDrag.endY}`"
      />
    </svg>
    <button
      v-for="handle in relationConnectionHandles"
      :key="handle.id"
      type="button"
      class="relation-connection-handle workbench-native-tooltip"
      :class="{
        active: connectionDrag?.sourceId === handle.id,
        target: connectionDrag?.targetId === handle.id,
      }"
      :style="{
        left: `${handle.x}px`,
        top: `${handle.y}px`,
      }"
      :data-tip="$t('从 \u007b0\u007d 拖出关系线', [handle.label])"
      :aria-label="$t('从 \u007b0\u007d 拖出关系线', [handle.label])"
      @pointerenter="enterConnectionHandle(handle.id)"
      @pointerleave="leaveConnectionHandle(handle.id)"
      @pointerdown.stop.prevent="startRelationConnectionDrag(handle, $event)"
    />
    <button
      v-for="badge in lockedNodeBadges"
      :key="`locked-${badge.id}`"
      type="button"
      class="relation-lock-badge workbench-native-tooltip"
      :class="{ 'is-inherited': badge.scope !== 'self' }"
      :style="{
        left: `${badge.x}px`,
        top: `${badge.y}px`,
      }"
      :data-tip="badge.tooltip"
      :aria-label="badge.tooltip"
      @click.stop
    >
      {{ $t('锁') }}
    </button>
    <button
      v-for="badge in affectedNodeBadges"
      :key="badge.id"
      type="button"
      class="relation-node-change-badge workbench-native-tooltip"
      :style="{
        left: `${badge.x}px`,
        top: `${badge.y}px`,
      }"
      :data-tip="badge.tooltip"
      :aria-label="badge.tooltip"
      @click.stop
    >
      !
    </button>
    <button
      v-for="badge in governanceNodeBadges"
      :key="`governance-node-${badge.id}`"
      type="button"
      class="relation-governance-badge workbench-native-tooltip"
      :class="{ 'is-blocking': badge.blocking }"
      :style="{
        left: `${badge.x}px`,
        top: `${badge.y}px`,
      }"
      :data-tip="badge.tooltip"
      :aria-label="badge.tooltip"
      @click.stop
    >
      {{ badge.count }}
    </button>
    <button
      v-for="badge in governanceEdgeBadges"
      :key="`governance-edge-${badge.id}`"
      type="button"
      class="relation-governance-badge relation-governance-badge--edge workbench-native-tooltip"
      :class="{ 'is-blocking': badge.blocking }"
      :style="{
        left: `${badge.x}px`,
        top: `${badge.y}px`,
      }"
      :data-tip="badge.tooltip"
      :aria-label="badge.tooltip"
      @click.stop
    >
      {{ badge.count }}
    </button>
    <button
      v-if="structureFocusAction && showStructureFocusAction"
      type="button"
      class="open-structure-focus workbench-native-tooltip"
      :style="{
        left: `${structureFocusAction.x}px`,
        top: `${structureFocusAction.y}px`,
      }"
      :data-tip="structureFocusLabel"
      :aria-label="structureFocusLabel"
      @mouseenter="keepStructureFocusActionVisible"
      @mouseleave="scheduleStructureFocusActionHide"
      @click.stop.prevent="handleOpenStructureFocus"
    >
      {{ structureFocusLabel }}
    </button>
    <!-- 画布框选操作条（用户 2026-10-01）：框选/点选多个本体对象后可批量加锁、解锁。
         锁定后 AI 不可修改这些对象（只能新增指向它的关系），解锁只有人在这里操作。
         data-selected-count 给探针/自动化暴露当前框选数量（不可见，不参与视觉）。 -->
    <div
      v-if="selectedNodeCount > 1 && showStructureFocusAction"
      class="relation-selection-bar"
      role="toolbar"
      :aria-label="$t('已选本体对象操作')"
    >
      <span class="relation-selection-bar__count">{{ $t('已选 \u007b0\u007d 个对象', [selectedNodeCount]) }}</span>
      <button type="button" class="relation-selection-bar__btn" @click.stop="emitSelectionLock('lock')"> {{ $t('锁定') }} </button>
      <button type="button" class="relation-selection-bar__btn" @click.stop="emitSelectionLock('unlock')"> {{ $t('解锁') }} </button>
      <button type="button" class="relation-selection-bar__btn is-ghost" @click.stop="clearSelectedOntologyNodes"> {{ $t('取消') }} </button>
    </div>
  </div>
</template>

<style scoped>
.workbench-relation-graph-wrap {
  position: absolute;
  inset: 0;
}

/* 框选操作条：浮在画布顶部居中，不占布局、不影响拖拽与布局保存 */
.relation-selection-bar {
  position: absolute;
  top: 12px;
  left: 50%;
  z-index: 12;
  display: flex;
  flex-wrap: nowrap;
  align-items: center;
  gap: 8px;
  height: 32px;
  padding: 0 10px;
  transform: translateX(-50%);
  border: 1px solid #d8e0ec;
  border-radius: 999px;
  background: #fff;
  box-shadow: 0 6px 18px rgba(15, 23, 42, 0.1);
}

.relation-selection-bar__count {
  color: #475569;
  font-size: 12px;
  white-space: nowrap;
}

.relation-selection-bar__btn {
  height: 22px;
  display: inline-flex;
  align-items: center;
  padding: 0 10px;
  border: 1px solid #c7d2fe;
  border-radius: 999px;
  background: #eef2ff;
  color: #4338ca;
  font-size: 12px;
  line-height: 20px;
  white-space: nowrap;
  cursor: pointer;
}

.relation-selection-bar__btn:hover {
  background: #e0e7ff;
}

.relation-selection-bar__btn.is-ghost {
  border-color: #e2e8f0;
  background: #f8fafc;
  color: #64748b;
}

.workbench-relation-graph {
  position: absolute;
  inset: 0;
  z-index: 2;
  background:
    radial-gradient(circle at 1px 1px, rgba(148, 163, 184, 0.18) 1px, transparent 0),
    #fff;
  background-size: 22px 22px;
}

/* 关系线的悬停简要说明（用户 2026-10-13）：摆在这条线的中点，不吃指针事件 */
.relation-edge-tip {
  position: absolute;
  z-index: 12;
  transform: translate(-50%, calc(-100% - 10px));
  display: flex;
  flex-direction: column;
  gap: 2px;
  max-width: 280px;
  padding: 6px 9px;
  border: 1px solid #dbe3ee;
  border-radius: 8px;
  background: rgba(255, 255, 255, .97);
  box-shadow: 0 8px 20px rgba(15, 23, 42, .12);
  color: #334155;
  font-size: 11.5px;
  line-height: 1.45;
  pointer-events: none;
}
.relation-edge-tip strong { color: #1e293b; font-size: 12px; }
.relation-edge-tip__path { color: #64748b; }
.relation-edge-tip__note { color: #475569; font-style: normal; }
.relation-edge-tip.is-semantic { border-color: #c7d2fe; }
.relation-edge-tip.is-semantic .relation-edge-tip__note { color: #4338ca; }
.relation-edge-tip__tag {
  align-self: flex-start;
  margin-top: 1px;
  padding: 0 5px;
  border-radius: 999px;
  background: #eef2ff;
  color: #4338ca;
  font-size: 10px;
  font-style: normal;
}

.relation-canvas-corner-tools {
  position: absolute;
  top: 12px;
  right: var(--workbench-canvas-overlay-right, 12px);
  z-index: 11;
  display: flex;
  align-items: center;
  gap: 8px;
  pointer-events: auto;
}

.relation-canvas-command-group {
  flex: 0 0 auto;
  height: 32px;
  display: inline-flex;
  align-items: center;
  overflow: hidden;
  border: 1px solid #d8e0ec;
  border-radius: 6px;
  background: #fff;
  box-shadow: 0 6px 18px rgba(15, 23, 42, 0.08);
}

.relation-canvas-command-button.ant-btn {
  width: 32px;
  min-width: 32px;
  height: 30px;
  display: inline-grid;
  place-items: center;
  padding: 0;
  border: 0;
  border-right: 1px solid #e8edf4;
  border-radius: 0;
  background: transparent;
  color: #475569;
  font-size: 13px;
  line-height: 30px;
  box-shadow: none;
}

.relation-canvas-command-button.zero-sample-diagnostic.ant-btn {
  color: #b91c1c;
}

.relation-canvas-command-button.zero-sample-diagnostic.ant-btn.active {
  background: #fef2f2;
  color: #dc2626;
}

.relation-canvas-command-group :last-child .relation-canvas-command-button.ant-btn,
.relation-canvas-command-button.ant-btn:last-child {
  border-right: 0;
}

.relation-canvas-command-button.ant-btn:hover,
.relation-canvas-command-button.ant-btn:focus-visible {
  background: #f1f5f9;
  color: #4f46e5;
}

.relation-canvas-command-button.ant-btn.active {
  background: #e8f0ff;
  color: #1d4ed8;
}

.relation-canvas-corner-tools :deep(.workbench-canvas-zoom) {
  box-shadow: 0 6px 18px rgba(15, 23, 42, 0.08);
}

.change-affected-badge {
  position: absolute;
  left: 12px;
  bottom: 14px;
  z-index: 5;
  display: inline-flex;
  align-items: center;
  gap: 6px;
  height: 28px;
  padding: 0 10px;
  border: 1px solid #fed7aa;
  border-radius: 999px;
  background: rgba(255, 251, 235, 0.96);
  color: #92400e;
  font-size: 12px;
  font-weight: 600;
  box-shadow: 0 8px 18px rgba(146, 64, 14, 0.08);
}

.change-affected-badge span {
  width: 8px;
  height: 8px;
  border: 2px double #f59e0b;
  border-radius: 999px;
  background: #fff7ed;
}

/* 本体锁定徽标（用户 2026-10-14）：配色照抄左侧资源树的 `.tree-lock-chip`
   —— 自身锁=靛蓝、随上级锁=浅灰；同一件事在树/浮框/画布上长得一样。
   `workbench-native-tooltip` + `data-tip` 负责悬停说明（与治理徽标同一套）。 */
.relation-lock-badge {
  position: absolute;
  z-index: 5;
  min-width: 20px;
  height: 16px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  padding: 0 4px;
  border: 1px solid #c7d2fe;
  border-radius: 999px;
  background: #eef2ff;
  color: #4338ca;
  font-size: 10px;
  font-weight: 700;
  line-height: 1;
  cursor: help;
  transform: translate(-50%, -50%);
}

.relation-lock-badge.is-inherited {
  border-color: #e2e8f0;
  background: #f8fafc;
  color: #64748b;
}

.relation-node-change-badge {
  position: absolute;
  z-index: 5;
  width: 18px;
  height: 18px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  padding: 0;
  border: 2px solid #fff;
  border-radius: 999px;
  background: #f59e0b;
  color: #fff;
  font-size: 12px;
  font-weight: 800;
  line-height: 1;
  box-shadow: 0 8px 16px rgba(180, 83, 9, 0.22);
  cursor: help;
  transform: translate(-50%, -50%);
}

.relation-node-change-badge::after,
.open-structure-focus::after {
  content: attr(data-tip);
  position: absolute;
  left: 50%;
  bottom: calc(100% + 8px);
  z-index: 20;
  width: max-content;
  max-width: 260px;
  padding: 6px 8px;
  border-radius: 6px;
  background: rgba(15, 23, 42, 0.94);
  color: #fff;
  font-size: 12px;
  font-weight: 500;
  line-height: 1.45;
  white-space: normal;
  box-shadow: 0 10px 24px rgba(15, 23, 42, 0.18);
  opacity: 0;
  pointer-events: none;
  transform: translate(-50%, 4px);
  transition: opacity 0.14s ease, transform 0.14s ease;
}

.relation-node-change-badge::before,
.open-structure-focus::before {
  content: '';
  position: absolute;
  left: 50%;
  bottom: calc(100% + 3px);
  z-index: 20;
  width: 8px;
  height: 8px;
  background: rgba(15, 23, 42, 0.94);
  opacity: 0;
  pointer-events: none;
  transform: translate(-50%, 4px) rotate(45deg);
  transition: opacity 0.14s ease, transform 0.14s ease;
}

.relation-node-change-badge:hover::after,
.relation-node-change-badge:hover::before,
.open-structure-focus:hover::after,
.open-structure-focus:hover::before {
  opacity: 1;
  transform: translate(-50%, 0);
}

.relation-node-change-badge:hover {
  background: #dc2626;
  box-shadow: 0 10px 20px rgba(220, 38, 38, 0.28);
}

/* 本体治理待办问题徽标：对象节点右上角 / 关系线条文字右上角 */
.relation-governance-badge {
  position: absolute;
  z-index: 6;
  min-width: 18px;
  height: 18px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  padding: 0 5px;
  border: 2px solid #fff;
  border-radius: 999px;
  background: #f59e0b;
  color: #fff;
  font-size: 11px;
  font-weight: 800;
  line-height: 1;
  box-shadow: 0 8px 16px rgba(180, 83, 9, 0.22);
  cursor: help;
  transform: translate(-50%, -50%);
}

.relation-governance-badge.is-blocking {
  background: #dc2626;
  box-shadow: 0 10px 20px rgba(220, 38, 38, 0.3);
}

.relation-governance-badge--edge {
  min-width: 16px;
  height: 16px;
  font-size: 10px;
}

.relation-governance-badge::after,
.relation-governance-badge::before {
  content: attr(data-tip);
  position: absolute;
  left: 50%;
  bottom: calc(100% + 8px);
  z-index: 20;
  width: max-content;
  max-width: 260px;
  padding: 6px 8px;
  border-radius: 6px;
  background: rgba(15, 23, 42, 0.94);
  color: #fff;
  font-size: 12px;
  font-weight: 500;
  line-height: 1.45;
  white-space: normal;
  box-shadow: 0 10px 24px rgba(15, 23, 42, 0.18);
  opacity: 0;
  pointer-events: none;
  transform: translate(-50%, 4px);
  transition: opacity 0.14s ease, transform 0.14s ease;
}

.relation-governance-badge::before {
  content: '';
  bottom: calc(100% + 3px);
  width: 8px;
  height: 8px;
  transform: translate(-50%, 4px) rotate(45deg);
}

.relation-governance-badge:hover::after,
.relation-governance-badge:hover::before {
  opacity: 1;
  transform: translate(-50%, 0);
}

.workbench-relation-graph.is-delete-mode {
  cursor: not-allowed;
}

.workbench-relation-graph.is-add-link-mode {
  cursor: crosshair;
}

.relation-connection-preview {
  position: absolute;
  inset: 0;
  z-index: 6;
  overflow: visible;
  pointer-events: none;
}

.relation-connection-preview path {
  fill: none;
  stroke: #4f46e5;
  stroke-width: 2.4;
  stroke-linecap: round;
  stroke-dasharray: 7 5;
  filter: drop-shadow(0 4px 8px rgba(79, 70, 229, 0.18));
}

.relation-connection-handle {
  position: absolute;
  z-index: 7;
  width: 13px;
  height: 13px;
  padding: 0;
  border: 2px solid #fff;
  border-radius: 999px;
  background: #4f46e5;
  box-shadow: 0 8px 18px rgba(79, 70, 229, 0.22);
  cursor: crosshair;
  opacity: 0;
  transform: translate(-50%, -50%) scale(0.86);
  transition: opacity 0.14s ease, transform 0.14s ease, background 0.14s ease;
}

.workbench-relation-graph-wrap:hover .relation-connection-handle,
.relation-connection-handle.active,
.relation-connection-handle.target {
  opacity: 1;
}

.relation-connection-handle:hover,
.relation-connection-handle.active {
  transform: translate(-50%, -50%) scale(1.16);
}

.relation-connection-handle.target {
  background: #22c55e;
  transform: translate(-50%, -50%) scale(1.22);
  box-shadow: 0 8px 18px rgba(34, 197, 94, 0.24);
}

.relation-connection-handle::after {
  content: attr(data-tip);
  position: absolute;
  left: 50%;
  bottom: calc(100% + 8px);
  z-index: 20;
  width: max-content;
  max-width: 220px;
  padding: 6px 8px;
  border-radius: 6px;
  background: rgba(15, 23, 42, 0.94);
  color: #fff;
  font-size: 12px;
  font-weight: 500;
  line-height: 1.45;
  white-space: normal;
  box-shadow: 0 10px 24px rgba(15, 23, 42, 0.18);
  opacity: 0;
  pointer-events: none;
  transform: translate(-50%, 4px);
  transition: opacity 0.14s ease, transform 0.14s ease;
}

.relation-connection-handle:hover::after {
  opacity: 1;
  transform: translate(-50%, 0);
}

.open-structure-focus {
  position: absolute;
  z-index: 6;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  height: 28px;
  min-width: 122px;
  padding: 0 12px;
  border: 1px solid #dbeafe;
  border-radius: 6px;
  background: rgba(255, 255, 255, 0.96);
  color: #1d4ed8;
  font-size: 12px;
  font-weight: 600;
  line-height: 1;
  box-shadow: 0 10px 24px rgba(15, 23, 42, 0.14);
  cursor: pointer;
  transform: translateY(-50%);
  transition: background 0.16s ease, border-color 0.16s ease, box-shadow 0.16s ease;
}

.open-structure-focus:hover {
  border-color: #bfdbfe;
  background: #eff6ff;
  box-shadow: 0 12px 28px rgba(37, 99, 235, 0.18);
}
</style>









<style scoped>
/* 用户 2026-09-30 更正：上一版把整个 corner-tools 容器挪走了，连带把 command-group（选择/新建/删除/自动保存/
   保存/重新计算/域框）也搬到了右下角 —— 那是错的，那一组必须留在原位。现在只挪**缩放块本身**
   （.workbench-canvas-zoom / 关系视图的 .relation-canvas-zoom），用 fixed 定位到窗口右下：
   右栏画布本来就贴着窗口的右/下边缘，因此 fixed 等价于"画布右下角"；bottom 让开底部信息行。 */
.relation-canvas-corner-tools :deep(.workbench-canvas-zoom),
.relation-canvas-corner-tools :deep(.relation-canvas-zoom),
.relation-canvas-corner-tools :deep(.structure-canvas-zoom) {
  position: fixed;
  right: 12px;
  bottom: 14px;
  top: auto;
  left: auto;
  z-index: 30;
}
</style>


























