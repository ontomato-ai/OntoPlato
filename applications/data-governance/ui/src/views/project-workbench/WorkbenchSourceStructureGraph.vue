<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { message, Modal } from 'ant-design-vue'
import {
  SOURCE_RELATIONSHIP_FACT_DELETE_IMPACTS,
  confirmImpactDelete,
} from '@/utils/ontologyDeleteConfirm.js'
import {
  ApartmentOutlined,
  BranchesOutlined,
  EditOutlined,
  EyeOutlined,
  FilterOutlined,
  InfoCircleOutlined,
  CheckCircleFilled,
  CloseCircleFilled,
  LinkOutlined,
  LoadingOutlined,
  MoreOutlined,
  ReloadOutlined,
  SearchOutlined,
} from '@ant-design/icons-vue'
import { BaseEdge, EdgeLabelRenderer, Handle, MarkerType, Position, VueFlow, getBezierPath } from '@vue-flow/core'
import * as dagre from 'dagre'
import cytoscape from 'cytoscape'
import { buildSemanticGraphMetrics, buildSemanticInitialPositions } from '@/utils/semanticRelationGraphLayout.js'
import { modelingScopeTone as resolveModelingScopeTone } from './modelingScopeState.js'
import { packSourceGraphGroups, ringSourceGraphBoxes, sourceGraphTableLabel } from './sourceGraphLabels.js'
import api from '@/api'
import { buildSourceFieldKey } from './workbenchUtils'
import { formatTaskClock, formatTaskDuration, taskDurationEndIso } from '@/utils/taskDuration'
import {
  COLLAPSED_SOURCE_FIELD_LIMIT,
  sourceFieldViewportRowCount,
  visibleSourceFields,
} from './sourceStructureFieldVisibility'
import WorkbenchCanvasHeader from './components/WorkbenchCanvasHeader.vue'
import '@vue-flow/core/dist/style.css'
import { t } from '@/i18n'

const props = defineProps({
  sourceTables: { type: Array, default: () => [] },
  mappingDefinitions: { type: Array, default: () => [] },
  selectedSourceFieldKey: { type: String, default: '' },
  selectedSourceTableKey: { type: String, default: '' },
  highlightedSourceTableKeys: { type: Array, default: () => [] },
  highlightedSourceFieldKeys: { type: Array, default: () => [] },
  showMappingStatusFilter: { type: Boolean, default: true },
  // 工作台变更记录：用于在表卡右上角与字段行右侧显示变更徽标
  sourceChanges: { type: Array, default: () => [] },
  projectId: { type: [Number, String], default: '' },
  recognizing: { type: Boolean, default: false },
})

const emit = defineEmits([
  'select-table',
  'select-field',
  // 节点悬停工具条（用户 2026-11-25）：四个动作用独立事件抛给父级，复用左树同一套处理器
  'table-detail',
  'preview-table-data',
  'quick-map-source-table',
  'table-row-scope',
  'open-ontology-target',
  'relationships-changed',
  'edit-table',
  'remove-table',
  'recognize-relationships',
])

const keyword = ref('')
const datasourceFilter = ref('')
const mappingStatusFilter = ref('all')
const expandedTableKeys = ref(new Set())
const sourceViewport = ref({ x: 24, y: 24, zoom: 0.76 })
const sourceFlowRef = ref(null)
/** Cytoscape 画布（用户 2026-11-25：和本体图谱同一个引擎） */
const cyCanvasRef = ref(null)
let cyInstance = null
/** 画布每次重绘后，重新读取悬停节点的屏幕位置。 */
const cyRenderVersion = ref(0)
const hoverNodeId = ref('')
const sourceToolbarRef = ref(null)
const sourceToolbarSize = ref({ width: 0, height: 0 })
let nodeHoverTimer = null

function isExcludedSourceTable(table = {}) {
  const scope = table?.modelingScope
  if (!scope) return false
  const tone = modelingScopeToneOf(scope)
  return tone === 'exclude' || tone === 'inherited-exclude'
}

/** 覆盖层元素的缩放倍率：跟画布走，但夹在 0.85–1.4，避免极小/极大 */
function overlayScaleOf(zoom = 1) {
  return Math.min(1.4, Math.max(0.85, Number(zoom) || 1))
}

/** 与左树同一套范围语气（exclude / inherited-exclude / mixed …） */
function modelingScopeToneOf(scope = {}) {
  try {
    return resolveModelingScopeTone(scope)
  } catch (error) {
    return ''
  }
}

function syncSourceToolbar() {
  if (hoverNodeId.value) cyRenderVersion.value += 1
}

watch(sourceToolbarRef, (element, _, onCleanup) => {
  const measure = () => {
    sourceToolbarSize.value = { width: element?.offsetWidth || 0, height: element?.offsetHeight || 0 }
  }
  measure()
  if (!element || typeof ResizeObserver !== 'function') return
  const observer = new ResizeObserver(measure)
  observer.observe(element)
  onCleanup(() => observer.disconnect())
}, { flush: 'post' })

function holdNodeHover(nodeId = '') {
  if (nodeHoverTimer) { globalThis.clearTimeout(nodeHoverTimer); nodeHoverTimer = null }
  hoverNodeId.value = nodeId
  syncSourceToolbar()
}

function releaseNodeHover() {
  if (nodeHoverTimer) globalThis.clearTimeout(nodeHoverTimer)
  nodeHoverTimer = globalThis.setTimeout(() => { hoverNodeId.value = '' }, 320)
}

const hoveredSourceTable = computed(() => {
  const node = sourceFlowNodes.value.find(item => item.id === hoverNodeId.value)
  return node?.data?.table || null
})
const sourceToolbarActions = [
  { key: 'detail', title: '查看详情', icon: InfoCircleOutlined, event: 'table-detail' },
  { key: 'preview', title: '预览数据', icon: EyeOutlined, event: 'preview-table-data' },
  { key: 'map', title: '映射为本体对象', icon: BranchesOutlined, event: 'quick-map-source-table' },
  { key: 'scope', title: '设置数据行过滤', icon: FilterOutlined, event: 'table-row-scope' },
  { key: 'edit', title: '编辑表信息', icon: EditOutlined, event: 'edit-table' },
]
const sourceToolbarStyle = computed(() => {
  const hidden = { visibility: 'hidden' }
  const host = cyCanvasRef.value
  const size = sourceToolbarSize.value
  if (!host || !hoveredSourceTable.value || !size.width || !cyRenderVersion.value) return hidden
  const node = cyInstance?.getElementById(hoverNodeId.value)
  if (!node?.nonempty()) return hidden

  const { x, y } = node.renderedPosition()
  const canvasWidth = host.clientWidth
  const canvasHeight = host.clientHeight
  if (x < 0 || x > canvasWidth || y < 0 || y > canvasHeight) return hidden

  const inset = 6
  const gap = 5
  const scale = Math.min(overlayScaleOf(cyInstance.zoom()), (canvasWidth - inset * 2) / size.width)
  if (scale <= 0) return hidden
  const width = size.width * scale
  const height = size.height * scale
  const labelTop = node.renderedBoundingBox({ includeOverlays: false, includeUnderlays: false }).y1
  const circleBottom = y + node.renderedOuterHeight() / 2
  const above = labelTop - gap - height
  const left = Math.max(inset, Math.min(x - width / 2, canvasWidth - inset - width))
  const top = above >= inset ? above : Math.max(inset, Math.min(circleBottom + gap, canvasHeight - inset - height))
  return { left: `${left}px`, top: `${top}px`, transform: `scale(${scale})` }
})
const sourceCanvasRef = ref(null)
const manualNodePositions = ref(new Map())
const lastFocusedSourceSelectionKey = ref('')
const suppressSourceCardSelection = ref(false)
let sourceFitScheduleToken = 0
let sourceCanvasResizeObserver = null

const localAddedFacts = ref([])
const localRemovedFactKeys = ref(new Set())
// 手动连线模式：开启后字段手柄可见可拖，从来源字段拖到目标字段建立关系

// ── 表维护入口（仅文件型数据来源）：编辑表信息 / 标记为不需要 ────────────
const FILE_TABLE_EDIT_TYPES = new Set(['excel', 'csv', 'json', 'parquet', 'tsv'])

function isFileTableEditable(table = {}) {
  return FILE_TABLE_EDIT_TYPES.has(String(table.datasourceType || '').toLowerCase())
}

function buildTableEditTarget(table = {}) {
  const raw = table.raw || {}
  return {
    datasourceId: table.datasourceId,
    datasourceName: table.datasourceName || '',
    datasourceType: table.datasourceType || '',
    tableName: table.tableName || table.tableRef || '',
    tableRef: table.tableRef || '',
    tableComment: raw.table_comment || table.tableAlias || '',
    columns: Array.isArray(raw.columns) ? raw.columns : [],
  }
}

function handleSourceTableMenuAction(table, event = {}) {
  const key = String(event?.key || '')
  if (key === 'edit-comment') {
    emit('edit-table', buildTableEditTarget(table))
  } else if (key === 'remove-table') {
    emit('remove-table', buildTableEditTarget(table))
  }
}

// 按钮点击：已收敛到 Harness——交由父级打开 AI 工作台，由 Agent 用确定性关系线索扫描识别
function runRelationshipRecognition() {
  // The Gewu shell supplies project context through the bridge, so relationship recognition does not depend on the initial projectId.
  if (!tables.value.length) {
    message.warning(t('暂无可识别的表结构'))
    return
  }
  emit('recognize-relationships')
}


function handleSourceEdgeClick(event, edge) {
  if (!edge?.data?.editable) return
  openRelationshipEdit(edge)
}

// ── 关系编辑（闭环：可添加 / 可编辑 / 可删除，仅平台与人工事实；DDL 外键只读） ──
const relationshipEditOpen = ref(false)
const relationshipEditSaving = ref(false)
const relationshipEditDeleting = ref(false)
const relationshipEditTarget = ref(null)
const relationshipEditForm = reactive({
  reason: '',
  sourceTable: '',
  sourceField: '',
  targetTable: '',
  targetField: '',
})

const relationshipEditTableOptions = computed(() => tables.value.map(table => ({
  value: String(table.tableName || ''),
  label: [table.tableAlias, table.tableName].filter(Boolean).join(' / ') || String(table.tableName || ''),
})))

function relationshipEditFieldOptions(role = 'source') {
  const tableName = role === 'source' ? relationshipEditForm.sourceTable : relationshipEditForm.targetTable
  const table = tables.value.find(item => String(item.tableName || '') === String(tableName || ''))
  return (table?.fields || []).map(field => ({
    value: fieldName(field),
    label: fieldAlias(field) || fieldName(field),
  }))
}

function openRelationshipEdit(edge = {}) {
  const data = edge?.data || {}
  relationshipEditTarget.value = data
  relationshipEditForm.reason = data.semanticReason || data.caption || ''
  relationshipEditForm.sourceTable = data.factSource?.table_name || ''
  relationshipEditForm.sourceField = data.factSource?.field_name || ''
  relationshipEditForm.targetTable = data.factTarget?.table_name || ''
  relationshipEditForm.targetField = data.factTarget?.field_name || ''
  relationshipEditOpen.value = true
}

async function saveRelationshipEdit() {
  const data = relationshipEditTarget.value || {}
  const source = data.factSource || {}
  const target = data.factTarget || {}
  const nextSource = {
    datasource_id: source.datasource_id ?? '',
    table_name: relationshipEditForm.sourceTable,
    field_name: relationshipEditForm.sourceField,
  }
  const nextTarget = {
    datasource_id: target.datasource_id ?? '',
    table_name: relationshipEditForm.targetTable,
    field_name: relationshipEditForm.targetField,
  }
  if (!nextSource.table_name || !nextSource.field_name || !nextTarget.table_name || !nextTarget.field_name) {
    message.warning(t('请完整选择来源与目标的表和字段'))
    return
  }
  if (String(nextSource.table_name) === String(nextTarget.table_name)) {
    message.warning(t('暂不支持同一张表内的自关联'))
    return
  }
  relationshipEditSaving.value = true
  try {
    const response = await api.dataAccess.updateRelationship(Number(props.projectId), {
      source,
      target,
      semantic_reason: relationshipEditForm.reason || null,
      new_source: nextSource,
      new_target: nextTarget,
    })
    const result = response?.data || response || {}
    // 画布局部更新：端点变化时移除旧关系显示并叠加新关系，不触发整画布重载
    const oldSignature = relationSignatureOf(source, target)
    localRemovedFactKeys.value = new Set([...localRemovedFactKeys.value, oldSignature])
    localAddedFacts.value = localAddedFacts.value.filter(item => (
      relationSignatureOf(item.source || {}, item.target || {}) !== oldSignature
    ))
    if (result.endpoints_changed) {
      localAddedFacts.value.push({
        source: { ...nextSource },
        target: { ...nextTarget },
        semantic_reason: relationshipEditForm.reason || null,
      })
    }
    message.success(result.endpoints_changed ? t('关系已更新并重新落事实') : t('关系已更新'))
    relationshipEditOpen.value = false
    relationshipEditTarget.value = null
  } catch (error) {
    message.error(error?.response?.data?.detail || error?.message || t('关系更新失败'))
  } finally {
    relationshipEditSaving.value = false
  }
}

function confirmDeleteRelationshipEdit() {
  const data = relationshipEditTarget.value || {}
  const source = data.factSource || {}
  const target = data.factTarget || {}
  if (!source.table_name || !target.table_name) {
    message.warning(t('缺少关系两端信息，无法删除'))
    return
  }
  // 删的是"平台识别出的关系事实"这一层：讲清它不动数据来源结构、也不会自动删本体关系/目标端数据
  confirmImpactDelete({
    title: t('删除这条关系事实？'),
    subject: t('关系「{0} → {1}」', [source.table_name, target.table_name]),
    impacts: SOURCE_RELATIONSHIP_FACT_DELETE_IMPACTS,
    onOk: async () => {
      relationshipEditDeleting.value = true
      try {
        await api.dataAccess.deleteRelationship(Number(props.projectId), { source, target })
        // 画布局部更新：仅移除本地关系，不触发整画布重载
        localRemovedFactKeys.value = new Set([
          ...localRemovedFactKeys.value,
          relationSignatureOf(source, target),
        ])
        message.success(t('关系已删除'))
        relationshipEditOpen.value = false
        relationshipEditTarget.value = null
      } catch (error) {
        message.error(error?.response?.data?.detail || error?.message || t('关系删除失败'))
      } finally {
        relationshipEditDeleting.value = false
      }
    },
  })
}

// ── 人工添加关系：拖拽字段手柄连线（有边界：DDL 外键不可重复/修改） ─────
const fieldHandleIndex = computed(() => {
  const index = new Map()
  for (const node of erGraphModel.value.nodes) {
    for (const field of node.table.fields || []) {
      index.set(sourceFieldHandleId(node.table, field, 'source'), { table: node.table, field, side: 'source' })
      index.set(sourceFieldHandleId(node.table, field, 'target'), { table: node.table, field, side: 'target' })
    }
  }
  return index
})

function tableTitle(table = {}) {
  return table.tableName || table.table_name || table.name || ''
}


function handleFieldConnect(connection = {}) {
  const sourceInfo = fieldHandleIndex.value.get(connection.sourceHandle)
  const targetInfo = fieldHandleIndex.value.get(connection.targetHandle)
  if (!sourceInfo || !targetInfo) return // 表级手柄不参与连线
  let from = sourceInfo
  let to = targetInfo
  if (from.side === 'target' && to.side === 'source') {
    [from, to] = [to, from]
  }
  if (from.side !== 'source' || to.side !== 'target') {
    message.warning(t('请从字段右侧圆点拖到目标字段左侧圆点建立关系'))
    return
  }
  const sourceTableName = tableTitle(from.table)
  const targetTableName = tableTitle(to.table)
  const sourceField = fieldName(from.field)
  const targetField = fieldName(to.field)
  if (!sourceTableName || !targetTableName || !sourceField || !targetField) return
  if (sourceTableName === targetTableName) {
    message.warning(t('暂不支持同一张表内的自关联，请选择不同表'))
    return
  }
  // 边界：与 DDL 声明外键或已有关系重复时拒绝
  for (const relation of tableRelationHints(from.table)) {
    if (relation.targetTable !== targetTableName) continue
    if (relation.sourceField === sourceField && relation.targetField === targetField) {
      if (!relation.editable) {
        message.warning(t('该关系已由数据库声明外键约束，不可重复添加'))
      } else {
        message.info(t('该关系已存在'))
      }
      return
    }
  }
  void confirmManualRelationship({
    source: {
      datasource_id: from.table.datasourceId ?? from.table.datasource_id ?? '',
      table_name: sourceTableName,
      field_name: sourceField,
    },
    target: {
      datasource_id: to.table.datasourceId ?? to.table.datasource_id ?? '',
      table_name: targetTableName,
      field_name: targetField,
    },
  })
}

async function confirmManualRelationship(candidate = {}) {
  const currentProjectId = Number(props.projectId)
  if (!currentProjectId) {
    message.warning(t('缺少项目上下文，无法保存关系'))
    return
  }
  try {
    const response = await api.dataAccess.confirmRelationships(currentProjectId, [
      { ...candidate, composite: false, reason: '用户在画布中手动添加的关系' },
    ])
    const data = response?.data || response || {}
    if (data.confirmed_count) {
      // 画布局部更新：把新关系叠加到本地集合，画布即时显示新边，不整画布重载
      localAddedFacts.value.push({
        source: { ...(candidate.source || {}) },
        target: { ...(candidate.target || {}) },
        semantic_reason: candidate.reason || '用户在画布中手动添加的关系',
      })
      message.success(t('人工关系已保存'))
    } else {
      message.warning(t('关系未保存（端点校验未通过）'))
    }
  } catch (error) {
    message.error(error?.response?.data?.detail || error?.message || t('人工关系保存失败'))
  }
}

const mappingStatusOptions = [
  { label: t('全部状态'), value: 'all' },
  { label: t('已映射'), value: 'mapped' },
  { label: t('已忽略'), value: 'ignored' },
  { label: t('未映射'), value: 'unmapped' },
  { label: t('多源合并'), value: 'merge' },
  { label: t('拆分'), value: 'split' },
  { label: t('新建'), value: 'new' },
]

const tables = computed(() => props.sourceTables || [])
const mappingDefinitions = computed(() => props.mappingDefinitions || [])

// ── 画布变更徽标：按表/字段聚合待处理变更 ──────────────────────────────
const PENDING_CHANGE_STATUS_KEYS = new Set(['detected', 'classified', 'waiting_approval', 'blocked', 'failed', 'pending', 'review'])

function isPendingSourceChange(change = {}) {
  const label = String(change.status || '')
  if ([t('待确认'), t('待融合'), t('待处理'), t('处理中'), t('应用中')].includes(label)) return true
  const status = String(change.statusKey || change.raw?.status || '').toLowerCase()
  return PENDING_CHANGE_STATUS_KEYS.has(status)
}

function changeTableKeys(change = {}) {
  return Array.from(new Set([
    change.tableName,
    ...(Array.isArray(change.tableNames) ? change.tableNames : []),
    ...(Array.isArray(change.raw?.table_names) ? change.raw.table_names : []),
  ].map(normalizeTableIdentity).filter(Boolean)))
}

// 表 → { structure: 待处理结构变更数, data: 待确认数据批次数 }
const tableChangeIndex = computed(() => {
  const index = new Map()
  for (const change of props.sourceChanges || []) {
    if (!isPendingSourceChange(change)) continue
    const raw = change.raw || change
    const isBatch = String(raw.change_type || raw.type || '').toLowerCase() === 'data_batch'
      || String(raw.kind || '').toLowerCase() === 'data_batch'
      || String(raw.id || '').startsWith('batch:')
    for (const key of changeTableKeys(change)) {
      const entry = index.get(key) || { structure: 0, data: 0 }
      if (isBatch) entry.data += 1
      else entry.structure += 1
      index.set(key, entry)
    }
  }
  return index
})

// 表::字段 → 待处理结构变更数（列级变更）
const fieldChangeIndex = computed(() => {
  const index = new Map()
  for (const change of props.sourceChanges || []) {
    if (!isPendingSourceChange(change)) continue
    const raw = change.raw || change
    const type = String(raw.change_type || raw.type || '').toLowerCase()
    if (type.startsWith('data') || type.startsWith('row_')) continue
    const tableName = change.tableName
    const fieldNameValue = change.fieldName
    if (!tableName || !fieldNameValue) continue
    const key = normalizeTableIdentity(tableName) + '::' + String(fieldNameValue).trim()
    index.set(key, (index.get(key) || 0) + 1)
  }
  return index
})

function tableChangeBadges(table = {}) {
  const key = normalizeTableIdentity(table.tableName || table.tableRef)
  return tableChangeIndex.value.get(key) || { structure: 0, data: 0 }
}

function fieldChangeCount(table = {}, field = {}) {
  const key = normalizeTableIdentity(table.tableName || table.tableRef) + '::' + String(fieldName(field) || '').trim()
  return fieldChangeIndex.value.get(key) || 0
}
const isCompactZoom = computed(() => sourceViewport.value.zoom < 0.72)
const isDetailZoom = computed(() => sourceViewport.value.zoom >= 0.92)
const highlightedSourceTableKeySet = computed(() => new Set(props.highlightedSourceTableKeys || []))
const highlightedSourceFieldKeySet = computed(() => new Set(props.highlightedSourceFieldKeys || []))

const fieldMappingIndex = computed(() => {
  const index = new Map()
  for (const definition of mappingDefinitions.value) {
    const sourceFields = normalizeSourceFields(definition)
    for (const field of sourceFields) {
      const key = sourceFieldKey(field.datasourceId, field.tableName, field.fieldName)
      if (!key) continue
      if (!index.has(key)) index.set(key, [])
      index.get(key).push(definition)
    }
  }
  return index
})

const datasourceOptions = computed(() => {
  const options = new Map()
  for (const table of tables.value) {
    const value = datasourceKey(table)
    if (!options.has(value)) options.set(value, { value, label: table.datasourceName || t('未命名数据来源') })
  }
  return [{ value: '', label: t('全部数据来源') }, ...Array.from(options.values())]
})

const filteredDatasourceGroups = computed(() => {
  const groups = new Map()
  for (const table of tables.value) {
    if (datasourceFilter.value && datasourceKey(table) !== datasourceFilter.value) continue
    const filteredFields = (table.fields || []).filter(field => matchFieldFilter(table, field))
    const tableMatches = matchKeyword(tableSearchText(table)) && matchStatusFilter(table, filteredFields)
    if (!tableMatches && !filteredFields.length) continue
    const nextTable = {
      ...table,
      fields: filteredFields.length || keyword.value || mappingStatusFilter.value !== 'all'
        ? filteredFields
        : (table.fields || []),
    }
    const key = datasourceKey(table)
    if (!groups.has(key)) {
      groups.set(key, {
        key,
        datasourceId: table.datasourceId,
        datasourceName: table.datasourceName || t('未命名数据来源'),
        tables: [],
      })
    }
    groups.get(key).tables.push(nextTable)
  }
  return Array.from(groups.values())
})

const relationEndpointIndex = computed(() => buildRelationEndpointIndex(filteredDatasourceGroups.value))

const SOURCE_TABLE_NODE_WIDTH = 340
// 圆节点直径（用户 2026-11-25：不再用卡片节点）
const SOURCE_NODE_SIZE = 92
const SOURCE_COMPACT_TABLE_NODE_HEIGHT = 132
const SOURCE_TABLE_BASE_HEIGHT = 126
const SOURCE_FIELD_ROW_HEIGHT = 47
const SOURCE_LAYOUT_PADDING = 96
const SOURCE_LAYOUT_COLUMN_GAP = 150
const SOURCE_LAYOUT_ROW_GAP = 96

const erGraphModel = computed(() => buildErGraphModel(filteredDatasourceGroups.value))
const shouldShowNoRelationsHint = computed(() => (
  erGraphModel.value.nodes.length > 1 && erGraphModel.value.edges.length === 0
))
const sourceFlowNodes = computed(() => erGraphModel.value.nodes.map(node => ({
  id: node.id,
  type: 'source-table',
  position: manualNodePositions.value.get(node.id) || node.position,
  sourcePosition: Position.Bottom,
  targetPosition: Position.Top,
  draggable: true,
  // 语义布局按 metrics 的圆直径算间距，渲染必须用同一个尺寸，否则按 92 画就会压成一片
  visualSize: node.visualSize,
  core: node.core,
  data: {
    node,
    table: node.table,
    datasourceName: node.datasourceName,
  },
})))
const sourceFlowEdges = computed(() => erGraphModel.value.edges.map(edge => ({
  id: edge.id,
  source: edge.source,
  target: edge.target,
  sourceHandle: edge.sourceHandle,
  targetHandle: edge.targetHandle,
  label: edge.label,
  type: 'source-er-relation-edge',
  animated: false,
  markerEnd: MarkerType.ArrowClosed,
  data: {
    label: edge.label,
    caption: t('{0}{1}', [edge.crossSource ? t('跨数据来源 · ') : '', edge.caption || '']),
    crossSource: Boolean(edge.crossSource),
    editable: Boolean(edge.editable),
    factSource: edge.factSource,
    factTarget: edge.factTarget,
  },
  style: {
    stroke: '#64748b',
    strokeWidth: 2.2,
    // 跨数据来源关系是候选语义连接，用虚线区分同源物理外键
    ...(edge.crossSource ? { strokeDasharray: '7 5' } : {}),
  },
  labelBgStyle: { fill: '#ffffff', fillOpacity: 0.95 },
  labelStyle: { fill: '#475569', fontSize: 11, fontWeight: 700 },
})))

function datasourceKey(table = {}) {
  return String(table.datasourceId || table.datasourceName || 'unknown')
}

function normalizeSourceFields(definition = {}) {
  if (Array.isArray(definition.sourceFields) && definition.sourceFields.length) return definition.sourceFields
  if (Array.isArray(definition.source_fields) && definition.source_fields.length) {
    return definition.source_fields.map(item => ({
      datasourceId: item.datasourceId || item.datasource_id || definition.source?.datasource_id || '',
      tableName: item.tableName || item.table_name || item.table || '',
      fieldName: item.fieldName || item.field_name || item.field || item.name || '',
    }))
  }
  return [{
    datasourceId: definition.datasourceId || definition.datasource_id || definition.source?.datasource_id || '',
    tableName: definition.sourceTable || definition.source_table || definition.source?.table_name || '',
    fieldName: definition.sourceField || definition.source_field || definition.source?.field_name || '',
  }]
}

function sourceFieldKey(datasourceId = '', tableName = '', fieldName = '') {
  const table = String(tableName || '').trim()
  const field = String(fieldName || '').trim()
  return table && field ? buildSourceFieldKey(table, field, datasourceId) : ''
}

function normalizeSourceStructureFieldKey(tableName = '', fieldName = '', datasourceId = '') {
  return buildSourceFieldKey(tableName, fieldName, datasourceId)
}

function sourceTableKey(table = {}) {
  return [table.datasourceId || '', table.tableName || table.tableRef || ''].join('::')
}

function isHighlightedSourceTable(table = {}) {
  return highlightedSourceTableKeySet.value.has(sourceTableKey(table))
}

function isHighlightedSourceField(table = {}, field = {}) {
  return highlightedSourceFieldKeySet.value.has(sourceFieldKey(table.datasourceId, table.tableName, fieldName(field)))
}

function fieldName(field = {}) {
  return field.fieldName || field.name || field.column_name || ''
}

function fieldAlias(field = {}) {
  return field.fieldAlias || field.alias || field.comment || field.label || ''
}

function fieldType(field = {}) {
  return field.fieldType || field.type || field.data_type || 'string'
}

function fieldMappings(table = {}, field = {}) {
  const fromDefinition = fieldMappingIndex.value.get(sourceFieldKey(table.datasourceId, table.tableName, fieldName(field))) || []
  if (fromDefinition.length) return fromDefinition
  return Array.isArray(field.mappings) ? field.mappings : []
}

function hasFieldMapping(field = {}) {
  // 处置状态优先用**上游算好的唯一口径**（field.disposition，见 workbenchFieldDisposition）：
  // 画布自己按 datasourceId 严格键匹配的旧口径会在键不一致时把已映射字段判成未映射，
  // 与左侧树给出的结论互相矛盾（2026-09-17 用户实测）。
  const disposition = String(field.disposition || '').trim().toLowerCase()
  if (disposition === 'mapped') return true
  if (disposition === 'ignored') return false
  return Number(field.mappingCount || 0) > 0 || (field.mappingSummary && field.mappingSummary !== '未映射') || (field.ontology && field.ontology !== '未映射')
}

function fieldMappingLabel(table = {}, field = {}) {
  // 被明确忽略的字段显示「已忽略」，不能显示成「未映射」——两者是完全不同的处置。
  if (field.ignored === true || String(field.disposition || '').trim().toLowerCase() === 'ignored') {
    return t('已忽略')
  }
  const mappings = fieldMappings(table, field)
  if (!mappings.length && !hasFieldMapping(field)) return t('未映射')
  const targets = mappings.map(item => mappingTargetLabel(item)).filter(Boolean)
  return targets.length ? targets.slice(0, 2).join('、') : (field.mappingTargets || field.mappingSummary || field.ontology || t('已映射'))
}

function mappingTargetLabel(item = {}) {
  const classLabel = item.targetClassAlias || item.classAlias || item.targetClass || item.className || item.target?.class_alias || item.target?.entity_key || item.target?.class_name || ''
  const attrLabel = item.targetAttributeAlias || item.attributeAlias || item.targetAttribute || item.attributeName || item.target?.attribute_alias || item.target?.attribute_name || ''
  return `${classLabel}.${attrLabel}`.replace(/^\./, '').replace(/\.$/, '')
}

function mappingTargetPayload(item = {}) {
  const className = item.targetClass || item.className || item.target?.entity_key || item.target?.class_name || ''
  const attributeName = item.targetAttribute || item.attributeName || item.target?.attribute_name || ''
  if (!className || !attributeName) return null
  return {
    className,
    attributeName,
    attributeAlias: item.targetAttributeAlias || item.attributeAlias || item.target?.attribute_alias || '',
    classAlias: item.targetClassAlias || item.classAlias || item.target?.class_alias || '',
    mapping: item,
  }
}

function mappingTargetObjectPayload(item = {}) {
  const className = item.targetClass || item.className || item.target?.entity_key || item.target?.class_name || ''
  if (!className) return null
  return {
    className,
    classAlias: item.targetClassAlias || item.classAlias || item.target?.class_alias || '',
    mapping: item,
  }
}

function tableOntologyTarget(table = {}) {
  const targets = new Map()
  for (const field of table.fields || []) {
    for (const mapping of fieldMappings(table, field)) {
      const target = mappingTargetObjectPayload(mapping)
      if (!target) continue
      const key = target.className.toLowerCase()
      if (!targets.has(key)) targets.set(key, { ...target, count: 0 })
      targets.get(key).count += 1
    }
  }
  return Array.from(targets.values()).sort((left, right) => right.count - left.count)[0] || null
}

function fieldMappingKind(table = {}, field = {}) {
  // 被明确忽略的字段自成一类：既不显示「未映射」也不显示「已映射」（2026-09-17 用户要求）。
  if (field.ignored === true || String(field.disposition || '').trim().toLowerCase() === 'ignored') {
    return 'ignored'
  }
  const mappings = fieldMappings(table, field)
  // 兜底：字段行没带处置状态时，直接看命中的映射记录本身是不是 ignored
  // （忽略记录没有目标属性，会被下面的逻辑算成 unmapped）。
  if (mappings.length && mappings.every(item => {
    const status = String(item?.status ?? item?.disposition ?? '').trim().toLowerCase()
    return status === 'ignored' || status === 'ignore' || status === '已忽略'
      || String(item?.mapping_type ?? item?.mappingType ?? '').trim().toLowerCase() === 'field_ignore'
  })) {
    return 'ignored'
  }
  if (!mappings.length && !hasFieldMapping(field)) return 'unmapped'
  // 按 (数据来源::表::字段) 去重后统计来源字段数，避免后端 payload 中
  // source 与 source_fields 的同名字段镜像把单字段映射误判为多源合并。
  const sourceCount = Math.max(...mappings.map(item => {
    const keys = new Set(normalizeSourceFields(item)
      .map(sourceField => sourceFieldKey(sourceField.datasourceId, sourceField.tableName, sourceField.fieldName))
      .filter(Boolean))
    return keys.size || 1
  }), 1)
  if (sourceCount > 1) return 'merge'
  // 规则摘要（如 "session.Split -> dialogue.split"）会把来源/目标字段名带进文本，
  // 关键词正则因此误伤含 split/join/merge 的标识符；先剔除 "X -> Y" 摘要再匹配。
  const rawText = `${field.mappingRules || ''} ${mappings.map(item => item.mappingType || item.mapping_type || item.transformType || item.transform_type || item.mappingRule || '').join(' ')}`
  const text = rawText.replace(/[^\s]+?\s*->\s*[^\s]+/g, ' ')
  if (/merge|concat|join|合并|拼接/.test(text)) return 'merge'
  if (/split|拆分/.test(text)) return 'split'
  if (/new|create|新增|新建/.test(text)) return 'new'
  return 'mapped'
}

function fieldMappingKindLabel(kind = '') {
  const labels = {
    mapped: t('已映射'),
    ignored: t('已忽略'),
    unmapped: t('未映射'),
    merge: t('多源合并'),
    split: t('拆分'),
    new: t('新建'),
  }
  return labels[kind] || t('已映射')
}

function fieldMappingClass(table = {}, field = {}) {
  return fieldMappingKind(table, field)
}

function tableQualitySummary(table = {}) {
  if (table.qualityBadge) return table.qualityBadge
  const summary = table.qualitySummary || {}
  const risks = [
    Number(summary.nullFields || 0) > 0 ? t('{0} 空值', [summary.nullFields]) : '',
    Number(summary.duplicateFields || 0) > 0 ? t('{0} 重复', [summary.duplicateFields]) : '',
    Number(summary.formatIssueFields || 0) > 0 ? t('{0} 格式', [summary.formatIssueFields]) : '',
    Number(summary.enumIssueFields || 0) > 0 ? t('{0} 枚举', [summary.enumIssueFields]) : '',
  ].filter(Boolean)
  if (risks.length) return risks.join(' / ')
  if (summary.status && summary.status !== '未评估') return summary.status
  return t('质量未评估')
}

function tableRelationHints(table = {}) {
  const rawRelations = Array.isArray(table.relations) ? table.relations : []
  const tableName = table.tableName || table.table_name || table.name || ''
  const baseEntries = rawRelations
    .map(item => {
      if (typeof item === 'string') return { label: item, caption: t('表关联'), detail: '', targetTable: item, editable: false, origin: 'ddl' }
      const target = item.target_table || item.referenced_table || item.to_table || item.table || item.targetTable || ''
      const sourceField = item.source_column || item.source_field || item.from_column || item.field || item.column || ''
      const targetField = item.target_column || item.referenced_column || item.to_column || item.targetField || ''
      const label = target || item.name || item.relation_name || ''
      const relationType = item.relation_type || item.type || item.kind || ''
      const detail = [sourceField, targetField].filter(Boolean).join(' -> ')
      const caption = relationTypeLabel(relationType, sourceField, targetField)
      // 可编辑边界：平台识别/人工来源的关系事实可编辑删除；DDL 声明外键只读
      const editable = Boolean(
        item.relationship_key
        || item.origin_metadata
        || item.composite
        || item.origin === 'fact'
        || item.origin === 'manual'
      )
      const origin = editable ? 'fact' : 'ddl'
      const sourceDatasourceId = item.source_datasource_id
        || item.datasource_id
        || table.datasourceId
        || table.datasource_id
        || ''
      const targetDatasourceId = item.target_datasource_id
        || item.referenced_datasource_id
        || item.target_datasource_id
        || ''
      const semanticReason = item.semantic_reason || item.relation_name || item.name || ''
      return label ? {
        label,
        targetTable: target,
        sourceField,
        targetField,
        detail,
        caption,
        editable,
        origin,
        semanticReason,
        sourceDatasourceId,
        targetDatasourceId,
      } : null
    })
    .filter(Boolean)

  // 画布局部更新：过滤掉本地已删除的端点，并叠加本地新增的人工关系
  const kept = baseEntries.filter(entry => {
    const signature = relationSignatureOf(
      {
        datasource_id: entry.sourceDatasourceId,
        table_name: tableName,
        field_name: entry.sourceField,
      },
      {
        datasource_id: entry.targetDatasourceId,
        table_name: entry.targetTable || entry.label || '',
        field_name: entry.targetField,
      },
    )
    return !localRemovedFactKeys.value.has(signature)
  }).slice(0, 4)

  const baseSignatures = new Set(kept.map(entry => relationSignatureOf(
    {
      datasource_id: entry.sourceDatasourceId,
      table_name: tableName,
      field_name: entry.sourceField,
    },
    {
      datasource_id: entry.targetDatasourceId,
      table_name: entry.targetTable || entry.label || '',
      field_name: entry.targetField,
    },
  )))

  const localEntries = []
  for (const fact of localAddedFacts.value) {
    const source = fact.source || {}
    const target = fact.target || {}
    if (String(source.table_name || '') !== String(tableName)) continue
    const signature = relationSignatureOf(source, target)
    if (baseSignatures.has(signature) || localRemovedFactKeys.value.has(signature)) continue
    baseSignatures.add(signature)
    localEntries.push({
      label: target.table_name || '',
      targetTable: target.table_name || '',
      sourceField: source.field_name || '',
      targetField: target.field_name || '',
      detail: [source.field_name, target.field_name].filter(Boolean).join(' -> '),
      caption: t('人工添加关系'),
      editable: true,
      origin: 'fact',
      semanticReason: fact.semantic_reason || '',
      sourceDatasourceId: source.datasource_id || '',
      targetDatasourceId: target.datasource_id || '',
    })
  }
  return [...kept, ...localEntries]
}

function relationSignatureOf(source = {}, target = {}) {
  return [
    source.datasource_id,
    String(source.table_name || ''),
    String(source.fields || source.field_name || ''),
    target.datasource_id,
    String(target.table_name || ''),
    String(target.fields || target.field_name || ''),
  ].join('|')
}

function buildRelationEndpointIndex(groups = []) {
  const tableIndex = new Map()
  const endpointIndex = new Map()

  for (const group of groups) {
    for (const table of group.tables || []) {
      tableIndex.set(normalizeTableIdentity(table.tableName), table)
      tableIndex.set(normalizeTableIdentity(table.tableRef), table)
    }
  }

  for (const group of groups) {
    for (const table of group.tables || []) {
      for (const relation of tableRelationHints(table)) {
        if (relation.sourceField) {
          addRelationEndpoint(endpointIndex, table, relation.sourceField, 'source')
        }
        const targetTable = tableIndex.get(normalizeTableIdentity(relation.targetTable || relation.label))
        if (targetTable && relation.targetField) {
          addRelationEndpoint(endpointIndex, targetTable, relation.targetField, 'target')
        }
      }
    }
  }

  return endpointIndex
}

function addRelationEndpoint(endpointIndex = new Map(), table = {}, field = '', endpoint = '') {
  const key = relationEndpointKey(table, field)
  if (!key || !endpoint) return
  if (!endpointIndex.has(key)) endpointIndex.set(key, new Set())
  endpointIndex.get(key).add(endpoint)
}

function relationEndpointKey(table = {}, field = '') {
  const tableKey = normalizeTableIdentity(table.tableName || table.tableRef)
  const fieldKey = normalizeTableIdentity(field)
  return tableKey && fieldKey ? `${tableKey}.${fieldKey}` : ''
}

function fieldRelationEndpointKind(table = {}, field = {}) {
  const endpoints = relationEndpointIndex.value.get(relationEndpointKey(table, fieldName(field)))
  if (!endpoints?.size) return ''
  if (endpoints.has('source') && endpoints.has('target')) return 'both'
  return endpoints.has('source') ? 'source' : 'target'
}

function hasFieldRelationEndpoint(table = {}, field = {}, endpoint = '') {
  const kind = fieldRelationEndpointKind(table, field)
  return kind === 'both' || kind === endpoint
}

function fieldRelationEndpointClasses(table = {}, field = {}) {
  return {
    'source-field-row--relation-source': hasFieldRelationEndpoint(table, field, 'source'),
    'source-field-row--relation-target': hasFieldRelationEndpoint(table, field, 'target'),
    'source-field-row--relation-both': fieldRelationEndpointKind(table, field) === 'both',
  }
}

function fieldRelationEndpointTitle(table = {}, field = {}, endpoint = '') {
  const name = fieldName(field)
  return endpoint === 'source'
    ? t('外键起点：{0}', [name])
    : t('外键终点：{0}', [name])
}

function relationTypeLabel(type = '', sourceField = '', targetField = '') {
  const text = String(type || '').toLowerCase()
  const relationLabel = text.includes('infer') || text.includes('推断') ? t('推断关系') : t('外键关联')
  if (sourceField && targetField) return t('{0}：{1} 指向 {2}', [relationLabel, sourceField, targetField])
  if (sourceField) return t('{0}：来源字段 {1}', [relationLabel, sourceField])
  return relationLabel
}

function buildErGraphModel(groups = []) {
  const graph = new dagre.graphlib.Graph()
  graph.setDefaultEdgeLabel(() => ({}))
  graph.setGraph({
    rankdir: 'TB',
    ranksep: isCompactZoom.value ? 170 : 250,
    nodesep: isCompactZoom.value ? 84 : 140,
    edgesep: 92,
    marginx: SOURCE_LAYOUT_PADDING,
    marginy: SOURCE_LAYOUT_PADDING,
    acyclicer: 'greedy',
    ranker: 'network-simplex',
  })

  const rawNodes = []
  const rawEdges = []
  const tableIndex = new Map()
  const degreeMap = resolveTableGraphDegreeMap(groups)

  for (const group of groups) {
    sortTablesForErLayout(group.tables, degreeMap).forEach(table => {
      const id = tableNodeId(table)
      const node = {
        id,
        table,
        datasourceName: group.datasourceName,
        datasourceKey: String(
          group.datasourceId
          || group.datasource_name
          || group.datasourceName
          || group.name
          || 'unknown'
        ),
      }
      rawNodes.push(node)
      const nodeHeight = estimateTableNodeHeight(table)
      graph.setNode(id, { width: SOURCE_TABLE_NODE_WIDTH, height: nodeHeight })
      tableIndex.set(normalizeTableIdentity(table.tableName), node)
      tableIndex.set(normalizeTableIdentity(table.tableRef), node)
    })
  }

  for (const node of rawNodes) {
    for (const relation of tableRelationHints(node.table)) {
      const targetNode = tableIndex.get(normalizeTableIdentity(relation.targetTable || relation.label))
      if (!targetNode || targetNode.id === node.id) continue
      // 跨数据来源（如 MySQL 表 ↔ Excel 表）的关系是跨源候选语义连接，
      // 与同源物理外键不同，用虚线呈现
      const crossSource = Boolean(
        node.datasourceKey
        && targetNode.datasourceKey
        && node.datasourceKey !== targetNode.datasourceKey
      )
      const edge = {
        id: `${node.id}->${targetNode.id}:${relation.detail || relation.label}`,
        source: node.id,
        target: targetNode.id,
        sourceHandle: resolveRelationFieldHandle(node.table, relation.sourceField, 'source'),
        targetHandle: resolveRelationFieldHandle(targetNode.table, relation.targetField, 'target'),
        label: relation.sourceField ? `FK ${relation.sourceField}` : relation.label,
        caption: relation.caption || relationTypeLabel('', relation.sourceField, relation.targetField),
        semanticReason: relation.semanticReason || '',
        crossSource,
        editable: Boolean(relation.editable),
        factSource: relation.editable
          ? {
              datasource_id: relation.sourceDatasourceId || node.table.datasourceId || node.table.datasource_id || '',
              table_name: node.table.tableName || node.table.table_name || node.table.name || '',
              field_name: relation.sourceField,
            }
          : null,
        factTarget: relation.editable
          ? {
              datasource_id: relation.targetDatasourceId || targetNode.table.datasourceId || targetNode.table.datasource_id || '',
              table_name: targetNode.table.tableName || targetNode.table.table_name || targetNode.table.name || '',
              field_name: relation.targetField,
            }
          : null,
      }
      rawEdges.push(edge)
      graph.setEdge(edge.source, edge.target)
    }
  }

  // 布局换成**本体图谱同款语义布局**（用户 2026-11-25）：
  // 数据来源=域、表=对象、表间关系=边，直接复用 relation 图谱那套
  // buildSemanticInitialPositions（每域一个核心、其余按跳数分环）——
  // 数据来源图画的是"结构关系"，不是流程图，dagre 的上下分层在这里读不出东西。
  // 旧的 dagre graph 构建保留着（setNode/setEdge 只是记账），不再影响坐标。
  const semanticClasses = rawNodes.map(node => ({
    class_name: node.id,
    domain: node.datasourceKey || '__ungrouped__',
  }))
  const semanticRelations = rawEdges.map(edge => ({ from_class: edge.source, to_class: edge.target }))
  // 和本体图谱同一套：metrics 决定每个圆的相对大小（核心对象更大）+ 位置（按跳数分环）
  const semanticMetrics = buildSemanticGraphMetrics(semanticClasses, semanticRelations)
  const semanticPositions = buildSemanticInitialPositions(semanticClasses, semanticRelations, {
    scale: 1,
    singleGroup: new Set(rawNodes.map(node => node.datasourceKey)).size <= 1,
  })
  // 与本体图谱**完全同一口径**（用户 2026-11-25）：位置直接用 semanticPositions 的圆心，
  // 直径直接用 metrics.visualSize（34 + min(12, degree*2)），不加间距系数、不再放大。
  const sizes = {}
  rawNodes.forEach(node => {
    const metric = semanticMetrics.nodes[node.id] || {}
    sizes[node.id] = Number(metric.visualSize) || 40
  })
  // 语义布局对"只靠跨域边相连"的节点会把几个点放在同一处，直接画就叠在一起。
  // 这里补一遍两两排斥（保持聚类形状，只把靠得太近的点推开）。
  relaxNodeOverlaps(semanticPositions, sizes)
  const nodes = rawNodes.map(node => {
    const center = semanticPositions[node.id] || { x: 0, y: 0 }
    return {
      ...node,
      visualSize: sizes[node.id],
      core: Boolean(semanticMetrics.nodes[node.id]?.core),
      position: { x: center.x, y: center.y },
    }
  })

  return {
    nodes,
    edges: dedupeErEdges(rawEdges),
  }
}

/** 两点排斥：保证任意两个圆的间距 ≥ 半径和 + gap，不改聚类中心 */
function relaxNodeOverlaps(positions = {}, sizes = {}, gap = 34, iterations = 90) {
  const ids = Object.keys(positions)
  if (ids.length < 2) return positions
  for (let iter = 0; iter < iterations; iter += 1) {
    let moved = false
    for (let i = 0; i < ids.length; i += 1) {
      for (let j = i + 1; j < ids.length; j += 1) {
        const a = positions[ids[i]]
        const b = positions[ids[j]]
        if (!a || !b) continue
        const minDist = (Number(sizes[ids[i]] || 40) + Number(sizes[ids[j]] || 40)) / 2 + gap
        let dx = b.x - a.x
        let dy = b.y - a.y
        let dist = Math.sqrt(dx * dx + dy * dy)
        if (dist >= minDist) continue
        if (dist < 0.01) { dx = 1; dy = 0; dist = 1 }
        const push = (minDist - dist) / 2 + 0.5
        const ux = (dx / dist) * push
        const uy = (dy / dist) * push
        a.x -= ux
        a.y -= uy
        b.x += ux
        b.y += uy
        moved = true
      }
    }
    if (!moved) break
  }
  return positions
}

function rebalanceSourceErLayout(nodes = []) {
  const positions = new Map(nodes.map(node => [node.id, node.position]))
  if (nodes.length < 8) return positions
  const bounds = nodes.reduce((next, node) => {
    const height = estimateTableNodeHeight(node.table)
    return {
      minX: Math.min(next.minX, node.position.x),
      maxX: Math.max(next.maxX, node.position.x + SOURCE_TABLE_NODE_WIDTH),
      minY: Math.min(next.minY, node.position.y),
      maxY: Math.max(next.maxY, node.position.y + height),
    }
  }, { minX: Infinity, maxX: -Infinity, minY: Infinity, maxY: -Infinity })
  const width = bounds.maxX - bounds.minX
  const height = bounds.maxY - bounds.minY
  if (width > 900 || height < width * 1.18) return positions

  const columnCount = Math.ceil(Math.sqrt(nodes.length))
  const rowCount = Math.ceil(nodes.length / columnCount)
  const orderedNodes = [...nodes].sort((left, right) => {
    const leftY = left.position.y
    const rightY = right.position.y
    if (Math.abs(leftY - rightY) > 24) return leftY - rightY
    return left.position.x - right.position.x
  })
  const columnHeights = Array.from({ length: columnCount }, () => 0)
  orderedNodes.forEach((node, index) => {
    const columnIndex = index % columnCount
    const rowIndex = Math.floor(index / columnCount)
    const x = SOURCE_LAYOUT_PADDING + columnIndex * (SOURCE_TABLE_NODE_WIDTH + SOURCE_LAYOUT_COLUMN_GAP)
    const y = SOURCE_LAYOUT_PADDING
      + rowIndex * SOURCE_LAYOUT_ROW_GAP
      + columnHeights[columnIndex]
    positions.set(node.id, { x, y })
    columnHeights[columnIndex] += estimateTableNodeHeight(node.table)
  })
  return positions
}

function resolveTableGraphDegreeMap(groups = []) {
  const tableIndex = new Map()
  const degreeMap = new Map()
  for (const group of groups) {
    for (const table of group.tables || []) {
      const id = tableNodeId(table)
      degreeMap.set(id, 0)
      tableIndex.set(normalizeTableIdentity(table.tableName), id)
      tableIndex.set(normalizeTableIdentity(table.tableRef), id)
    }
  }
  for (const group of groups) {
    for (const table of group.tables || []) {
      const sourceId = tableNodeId(table)
      for (const relation of tableRelationHints(table)) {
        const targetId = tableIndex.get(normalizeTableIdentity(relation.targetTable || relation.label))
        if (!targetId || targetId === sourceId) continue
        degreeMap.set(sourceId, (degreeMap.get(sourceId) || 0) + 1)
        degreeMap.set(targetId, (degreeMap.get(targetId) || 0) + 1)
      }
    }
  }
  return degreeMap
}

function sortTablesForErLayout(tables = [], degreeMap = new Map()) {
  return [...tables].sort((left, right) => {
    const leftDegree = degreeMap.get(tableNodeId(left)) || 0
    const rightDegree = degreeMap.get(tableNodeId(right)) || 0
    if (rightDegree !== leftDegree) return rightDegree - leftDegree
    return String(left.tableAlias || left.tableName || '').localeCompare(String(right.tableAlias || right.tableName || ''), 'zh-Hans-CN')
  })
}

function resolveSourceEdgePath(edgeProps = {}) {
  const [path] = getBezierPath({
    sourceX: edgeProps.sourceX || 0,
    sourceY: edgeProps.sourceY || 0,
    sourcePosition: edgeProps.sourcePosition || Position.Bottom,
    targetX: edgeProps.targetX || 0,
    targetY: edgeProps.targetY || 0,
    targetPosition: edgeProps.targetPosition || Position.Top,
    curvature: 0.34,
  })
  return path
}

function sourceEdgeLabelStyle(edgeProps = {}) {
  const x = ((edgeProps.sourceX || 0) + (edgeProps.targetX || 0)) / 2
  const y = ((edgeProps.sourceY || 0) + (edgeProps.targetY || 0)) / 2
  return {
    transform: `translate(-50%, -50%) translate(${x}px, ${y}px)`,
  }
}

function handleSourceNodeDragStop(event = {}) {
  globalThis.setTimeout?.(() => {
    suppressSourceCardSelection.value = false
  }, 160)
  const node = event.node || event
  if (!node?.id || !node.position) return
  const next = new Map(manualNodePositions.value)
  next.set(node.id, { ...node.position })
  manualNodePositions.value = next
}

function handleSourceNodeDragStart() {
  suppressSourceCardSelection.value = true
}

async function fitSourceStructureView() {
  await nextTick()
  fitCytoscapeView()
  return true
}

// 和本体画布一样限制反向补偿，极远景的标签与布局同比缩放。
const sourceLabelLayoutZoom = 1 / 3
const labelScaleLimit = 1 / sourceLabelLayoutZoom
const labelWidth = 112
function fitCytoscapeView() {
  if (!cyInstance) return
  const host = cyCanvasRef.value
  if (!host || host.clientWidth < 80 || host.clientHeight < 80) return
  const bounds = cyInstance.nodes().boundingBox({ includeOverlays: false, includeUnderlays: false })
  if (!bounds.w || !bounds.h) return
  cyInstance.resize()
  // 总览按完整分组取景，给左上角筛选栏和画布四周留白。
  const fitZoom = Math.min(1.5, (host.clientWidth - 48) / bounds.w, (host.clientHeight - 112) / bounds.h)
  cyInstance.zoom({ level: Math.max(cyInstance.minZoom(), fitZoom) })
  cyInstance.center(cyInstance.nodes())
  cyInstance.panBy({ x: 0, y: 20 })
}

/** 建/重建画布：元素来自 sourceFlowNodes·sourceFlowEdges，坐标来自语义布局 */
function renderSourceCytoscape() {
  const host = cyCanvasRef.value
  if (!host) return
  const nodes = sourceFlowNodes.value || []
  const edges = sourceFlowEdges.value || []
  const groups = new Map()
  nodes.forEach(node => {
    const key = String(node.data?.node?.datasourceKey || node.data?.datasourceName || 'unknown')
    if (!groups.has(key)) {
      groups.set(key, {
        name: node.data?.datasourceName || key,
        tableCount: 0,
      })
    }
    const group = groups.get(key)
    group.tableCount += 1

  })
  const elements = []
  groups.forEach((group, key) => {
    elements.push({
      group: 'nodes',
      data: { id: `domain:${key}`, sourceGroup: key, label: t('{0} · {1} 张表', [group.name, group.tableCount]), diameter: 100 },
      position: { x: 0, y: 0 },
      classes: 'domain-compound',
      grabbable: false,
      selectable: false,
    })
  })
  nodes.forEach(node => {
    const key = String(node.data?.node?.datasourceKey || node.data?.datasourceName || 'unknown')
    const selected = props.selectedSourceTableKey === sourceTableKey(node.data.table)
    elements.push({
      group: 'nodes',
      data: {
        id: node.id,
        label: sourceGraphTableLabel(node.data.table),
        table: node.data.table,
        visualSize: node.visualSize || node.data?.node?.visualSize || 40,
        sourceGroup: key,
      },
      position: { x: node.position.x, y: node.position.y },
      classes: [
        'source-node',
        isExcludedSourceTable(node.data?.table) ? 'is-excluded' : '',
        (node.core ?? node.data?.node?.core) ? 'is-core' : '',
        selected ? 'is-selected' : '',
        isHighlightedSourceTable(node.data.table) ? 'is-highlighted' : '',
      ].filter(Boolean).join(' '),
    })
  })
  edges.forEach(edge => {
    elements.push({
      group: 'edges',
      data: {
        id: edge.id,
        source: edge.source,
        target: edge.target,
        label: edge.data?.label || edge.label || '',
      },
    })
  })

  if (cyInstance) { cyInstance.destroy(); cyInstance = null }
  const labelFontSize = 12
  const tableLabelMargin = -8
  const groupLabelMargin = -6
  cyInstance = cytoscape({
    container: host,
    elements,
    minZoom: 0.08,
    maxZoom: 2.5,
    style: [
      {
        selector: 'node.source-node',
        style: {
          'z-index-compare': 'manual',
          'z-index': 2,
          width: 'data(visualSize)',
          height: 'data(visualSize)',
          shape: 'ellipse',
          // 普通表用靛蓝实心，选中表加深，不参与建模的表保留灰色虚线。
          'background-color': '#c7d2fe',
          'background-opacity': 1,
          'border-width': 1,
          'border-color': '#a5b4fc',
          label: 'data(label)',
          color: '#3a3f46',
          'font-size': labelFontSize,
          'font-weight': 500,
          'text-wrap': 'wrap',
          'text-overflow-wrap': 'anywhere',
          'text-max-width': labelWidth * labelScaleLimit,
          'text-valign': 'top',
          'text-halign': 'center',
          'text-margin-y': tableLabelMargin,
          'overlay-opacity': 0,
        },
      },
      {
        selector: 'node.source-node.is-selected',
        style: {
          'background-color': '#a5b4fc',
          'border-width': 1.6,
          'border-color': '#6366f1',
          'underlay-color': '#aeb5bf',
          'underlay-opacity': 0.16,
          'underlay-padding': 6,
        },
      },
      {
        // 不参与建模的表：虚线描边（与徽标里的红点同一含义）
        selector: 'node.source-node.is-excluded',
        style: {
          'background-color': '#f4f5f7',
          'border-style': 'dashed',
          'border-color': '#d5d9df',
        },
      },
      {
        selector: 'node.source-node.is-highlighted',
        style: { 'border-color': '#b4bac4', 'border-width': 1.4 },
      },
      {
        // 与本体图谱 semantic-core 同一套表达：核心对象加一圈淡底
        selector: 'node.source-node.is-core',
        style: {
          'underlay-color': '#bcc2cb',
          'underlay-opacity': 0.1,
          'underlay-padding': 5,
        },
      },
      {
        selector: 'node.domain-compound',
        style: {
          shape: 'ellipse',
          width: 'data(diameter)',
          height: 'data(diameter)',
          'z-index-compare': 'manual',
          'z-index': 0,
          events: 'no',
          'background-color': '#f0f3ff',
          'background-opacity': 0.56,
          'border-color': '#dce3f8',
          'border-width': 1,
          label: 'data(label)',
          color: '#64748b',
          'font-size': labelFontSize,
          'text-valign': 'top',
          'text-halign': 'center',
          'text-margin-y': groupLabelMargin,
          'text-wrap': 'wrap',
          'text-overflow-wrap': 'anywhere',
          'text-max-width': 200 * labelScaleLimit,
          'overlay-opacity': 0,
        },
      },
      {
        // 边只留线：这个节点密度下 FK 标签会盖住表名，而表名才是要读的东西
        selector: 'edge',
        style: {
          width: 2.4,
          'z-index-compare': 'manual',
          'z-index': 5,
          label: '',
          'font-size': 11,
          color: '#8b95a5',
          'text-background-color': '#ffffff',
          'text-background-opacity': 0.9,
          'text-background-padding': 2,
          'line-color': '#475569',
          'target-arrow-color': '#475569',
          'target-arrow-shape': 'triangle',
          'curve-style': 'bezier',
          'control-point-step-size': 34,
          'arrow-scale': 0.8,
          'overlay-opacity': 0,
        },
      },
    ],
    layout: { name: 'preset' },
  })
  // DEV 调试钩子（生产构建摇掉）：便于量 pan/zoom，也方便端到端点节点
  if (import.meta.env.DEV) globalThis.__sourceCy = cyInstance
  cyInstance.on('tap', 'node.source-node', event => {
    const table = event.target.data('table')
    if (table) handleTableClick(table)
  })
  cyInstance.on('mouseover', 'node.source-node', event => holdNodeHover(event.target.id()))
  cyInstance.on('mouseout', 'node.source-node', () => releaseNodeHover())
  cyInstance.on('render', syncSourceToolbar)
  const graph = cyInstance
  const labelNodes = graph.nodes('node.source-node, node.domain-compound')
  let lastLabelZoom = 0
  let labelTimer
  function updateLabels(force = false) {
    if (graph.destroyed()) return
    const zoom = graph.zoom()
    if (!force && Math.abs(zoom - lastLabelZoom) < lastLabelZoom * 0.02) return
    lastLabelZoom = zoom
    const scale = Math.min(labelScaleLimit, Math.max(1, 1 / zoom))
    graph.batch(() => {
      labelNodes.forEach(node => {
        const margin = node.hasClass('source-node') ? tableLabelMargin : groupLabelMargin
        node.style({ 'font-size': labelFontSize * scale, 'text-margin-y': margin * scale, 'text-max-width': (node.hasClass('source-node') ? labelWidth : 200) * scale })
      })
    })
  }
  graph.on('zoom', () => {
    updateLabels()
    clearTimeout(labelTimer)
    labelTimer = setTimeout(() => updateLabels(true), 140)
  })
  graph.on('destroy', () => clearTimeout(labelTimer))
  // 使用近似本体画布的字号补偿上限测量完整占位，确保缩放时表名仍有空间。
  graph.zoom(sourceLabelLayoutZoom)
  updateLabels(true)
  const tablesByGroup = new Map()
  graph.nodes('.source-node').forEach(node => {
    const key = node.data('sourceGroup')
    if (!tablesByGroup.has(key)) tablesByGroup.set(key, [])
    tablesByGroup.get(key).push(node)
  })
  const groupNodes = graph.nodes('.domain-compound')
  const boundsOptions = { includeOverlays: false, includeUnderlays: false }
  const viewportAspect = Math.min(1.8, Math.max(0.42, (host.clientWidth - 48) / Math.max(1, host.clientHeight - 112)))
  const clusterLayouts = groupNodes.map(group => {
    const members = tablesByGroup.get(group.data('sourceGroup'))
    members.sort((a, b) => Number(b.hasClass('is-core')) - Number(a.hasClass('is-core')))
    const boxes = members.map(node => node.boundingBox(boundsOptions))
    const { positions, radius } = ringSourceGraphBoxes(boxes, 16)
    group.data('diameter', (radius + 32) * 2)
    return { members, boxes, positions }
  })
  const groupBoxes = groupNodes.map(node => node.boundingBox(boundsOptions))
  const placements = packSourceGraphGroups(groupBoxes, 56, viewportAspect)
  graph.batch(() => {
    groupNodes.forEach((group, index) => {
      const dx = placements[index].x - groupBoxes[index].x1
      const dy = placements[index].y - groupBoxes[index].y1
      group.position({ x: dx, y: dy })
      const { members, boxes, positions } = clusterLayouts[index]
      members.forEach((node, i) => node.position({
        x: node.position('x') + positions[i].x - boxes[i].x1 + dx,
        y: node.position('y') + positions[i].y - boxes[i].y1 + dy,
      }))
    })
  })
  syncSourceToolbar()
  fitCytoscapeView()
  // 首帧容器高度还是 0（父级 flex 还没算完），fit 会把图挤到下半屏；补两帧再取一次景。
  requestAnimationFrame(() => requestAnimationFrame(() => {
    if (cyInstance) fitCytoscapeView()
  }))
}


function hasVisibleSourceCanvas() {
  const rect = sourceCanvasRef.value?.getBoundingClientRect?.()
  return Boolean(rect && rect.width > 80 && rect.height > 80)
}

function waitForSourceGraphPaint() {
  return new Promise(resolve => {
    if (typeof globalThis.requestAnimationFrame === 'function') {
      globalThis.requestAnimationFrame(() => resolve())
      return
    }
    globalThis.setTimeout?.(() => resolve(), 16)
  })
}

async function scheduleSourceStructureFit({
  duration = 0,
  maxZoom = 0.78,
  attempts = 10,
  respectSelection = true,
} = {}) {
  const token = ++sourceFitScheduleToken
  for (let attempt = 0; attempt < attempts; attempt += 1) {
    await nextTick()
    await waitForSourceGraphPaint()
    await waitForSourceGraphPaint()
    if (token !== sourceFitScheduleToken) return false
    if (respectSelection && (props.selectedSourceTableKey || props.selectedSourceFieldKey)) return false
    if (!sourceFlowNodes.value.length) return false
    if (!hasVisibleSourceCanvas()) continue
    return fitSourceStructureView({
      duration: attempt === 0 ? duration : 0,
      maxZoom,
    })
  }
  return false
}

async function relayoutSourceStructure() {
  manualNodePositions.value = new Map()
  expandedTableKeys.value = new Set()
  renderSourceCytoscape()
  fitCytoscapeView()
  message.success(t('已重新计算布局'))
}

function dedupeErEdges(edges = []) {
  const seen = new Set()
  return edges.filter(edge => {
    const key = `${edge.source}->${edge.target}:${edge.label}`
    if (seen.has(key)) return false
    seen.add(key)
    return true
  })
}

function estimateTableNodeHeight(table = {}) {
  if (isCompactZoom.value) return SOURCE_COMPACT_TABLE_NODE_HEIGHT
  const expanded = tableExpanded(table)
  const fieldCount = sourceFieldViewportRowCount(orderedFields(table).length, { expanded })
  const moreHeight = canExpandTable(table) ? 34 : 0
  return SOURCE_TABLE_BASE_HEIGHT + fieldCount * SOURCE_FIELD_ROW_HEIGHT + moreHeight
}

function normalizeTableIdentity(value = '') {
  return String(value || '').trim().split('.').pop().toLowerCase()
}

function tableNodeId(table = {}) {
  return `source-table-${table.datasourceId || 'ds'}-${table.schemaName || 'schema'}-${table.tableName || table.tableRef || 'table'}`
}

function normalizeHandleSegment(value = '') {
  return String(value || '')
    .trim()
    .toLowerCase()
    .replace(/[^a-z0-9_\u4e00-\u9fa5-]+/gi, '-')
    .replace(/^-+|-+$/g, '') || 'unknown'
}

function tableHandleId(table = {}, side = 'source') {
  return `${normalizeHandleSegment(tableNodeId(table))}-${side}-table`
}

function sourceFieldHandleId(table = {}, field = {}, side = 'source') {
  return `${normalizeHandleSegment(tableNodeId(table))}-${side}-${normalizeHandleSegment(fieldName(field))}`
}

function resolveRelationFieldHandle(table = {}, fieldNameValue = '', side = 'source') {
  const matchedField = findTableFieldByIdentity(table, fieldNameValue)
  return matchedField ? sourceFieldHandleId(table, matchedField, side) : tableHandleId(table, side)
}

function orderedFields(table = {}) {
  const fields = table.fields || []
  const relationFields = relationFieldNames(table)
  const relationOrdered = fields.filter(field => relationFields.has(normalizeTableIdentity(fieldName(field))))
  const mapped = fields.filter(field => fieldMappingKind(table, field) !== 'unmapped' && !relationFields.has(normalizeTableIdentity(fieldName(field))))
  const unmapped = fields.filter(field => fieldMappingKind(table, field) === 'unmapped' && !relationFields.has(normalizeTableIdentity(fieldName(field))))
  return [...relationOrdered, ...mapped, ...unmapped]
}

function relationFieldNames(table = {}) {
  const names = new Set()
  for (const field of table.fields || []) {
    if (fieldRelationEndpointKind(table, field)) names.add(normalizeTableIdentity(fieldName(field)))
  }
  return names
}

function findTableFieldByIdentity(table = {}, wantedFieldName = '') {
  const wanted = normalizeTableIdentity(wantedFieldName)
  if (!wanted) return null
  return (table.fields || []).find(field => normalizeTableIdentity(fieldName(field)) === wanted) || null
}

function visibleFields(table = {}) {
  const expanded = expandedTableKeys.value.has(tableNodeId(table))
  return visibleSourceFields(orderedFields(table), {
    compact: isCompactZoom.value,
    expanded,
  })
}

function canExpandTable(table = {}) {
  return !isCompactZoom.value && (table.fields?.length || 0) > COLLAPSED_SOURCE_FIELD_LIMIT
}

function toggleTableExpanded(table = {}) {
  const key = tableNodeId(table)
  const next = new Set(expandedTableKeys.value)
  if (next.has(key)) next.delete(key)
  else next.add(key)
  expandedTableKeys.value = next
}

function tableExpanded(table = {}) {
  return expandedTableKeys.value.has(tableNodeId(table))
}

function selectedFieldNameForTable(table = {}) {
  if (!props.selectedSourceFieldKey) return ''
  const legacyParts = String(props.selectedSourceFieldKey).split('.')
  const sourceFieldParts = String(props.selectedSourceFieldKey).split(':')
  const selectedTableName = sourceFieldParts[0] === 'source-field' ? sourceFieldParts[1] : legacyParts[0]
  const selectedFieldName = sourceFieldParts[0] === 'source-field' ? sourceFieldParts[2] : legacyParts[1]
  if (!selectedTableName || !selectedFieldName) return ''
  return normalizeTableIdentity(selectedTableName) === normalizeTableIdentity(table.tableName || table.tableRef)
    ? normalizeTableIdentity(selectedFieldName)
    : ''
}

function resolveSelectedSourceTable() {
  const selectedTableKey = props.selectedSourceTableKey
  const selectedFieldKey = props.selectedSourceFieldKey
  const fieldKeyParts = String(selectedFieldKey || '').split(':')
  const fieldTableName = fieldKeyParts[0] === 'source-field'
    ? fieldKeyParts[1]
    : selectedFieldKey ? selectedFieldKey.split('.')[0] : ''
  return tables.value.find(table => {
    if (selectedTableKey && sourceTableKey(table) === selectedTableKey) return true
    return fieldTableName && normalizeTableIdentity(table.tableName || table.tableRef) === normalizeTableIdentity(fieldTableName)
  }) || null
}

function expandTableForSelectedField(table = {}) {
  if (!props.selectedSourceFieldKey) return false
  const selectedFieldName = selectedFieldNameForTable(table)
  if (!selectedFieldName) return false
  const hasSelectedField = (table.fields || []).some(field => normalizeTableIdentity(fieldName(field)) === selectedFieldName)
  if (!hasSelectedField) return false
  const key = tableNodeId(table)
  if (expandedTableKeys.value.has(key)) return false
  const next = new Set(expandedTableKeys.value)
  next.add(key)
  expandedTableKeys.value = next
  return true
}

async function focusSelectedSourceStructure() {
  const selectionKey = selectedSourceFocusKey()
  if (!selectionKey) {
    lastFocusedSourceSelectionKey.value = ''
    return false
  }
  if (selectionKey === lastFocusedSourceSelectionKey.value) return false
  const table = resolveSelectedSourceTable()
  if (!table) return false
  const expanded = expandTableForSelectedField(table)
  if (expanded) await nextTick()
  const focused = focusSourceTableNode(table, props.selectedSourceFieldKey ? 'field' : 'table')
  if (focused) lastFocusedSourceSelectionKey.value = selectionKey
  return focused
}

function focusSourceTableNode(table = {}, mode = 'table') {
  if (!cyInstance) return false
  const node = cyInstance.getElementById(tableNodeId(table))
  if (!node || node.empty()) return false
  const level = mode === 'field' ? 1.1 : 0.9
  cyInstance.animate({ center: { eles: node }, zoom: level }, { duration: 260 })
  return true
}

function selectedSourceFocusKey() {
  if (props.selectedSourceFieldKey) return `field:${props.selectedSourceFieldKey}`
  if (props.selectedSourceTableKey) return `table:${props.selectedSourceTableKey}`
  return ''
}

watch(
  () => [selectedSourceFocusKey(), sourceFlowNodes.value.length],
  () => focusSelectedSourceStructure(),
  { flush: 'post' },
)

watch(
  () => [
    sourceFlowNodes.value.map(node => node.id).join('|'),
    sourceFlowEdges.value.length,
  ],
  () => {
    if (props.selectedSourceTableKey || props.selectedSourceFieldKey) return
    scheduleSourceStructureFit({ duration: 0, maxZoom: 0.78 })
  },
  { flush: 'post', immediate: true },
)

onMounted(() => {
  renderSourceCytoscape()
  scheduleSourceStructureFit({ duration: 0, maxZoom: 0.78 })
})

// 数据变了才重建（选中态只改 class，不重建，避免每次点表都回到初始取景）
watch(
  () => [erGraphModel.value.nodes.length, erGraphModel.value.edges.length, tables.value.length],
  () => { renderSourceCytoscape() },
  { flush: 'post' },
)

watch(
  () => props.selectedSourceTableKey,
  key => {
    if (!cyInstance) return
    cyInstance.nodes('.source-node').removeClass('is-selected')
    if (!key) return
    cyInstance.nodes('.source-node').forEach(node => {
      if (sourceTableKey(node.data('table')) === key) node.addClass('is-selected')
    })
  },
  { flush: 'post' },
)

watch(
  () => sourceCanvasRef.value,
  canvas => {
    sourceCanvasResizeObserver?.disconnect?.()
    sourceCanvasResizeObserver = null
    if (!canvas || typeof globalThis.ResizeObserver !== 'function') return
    sourceCanvasResizeObserver = new globalThis.ResizeObserver(() => {
      if (props.selectedSourceTableKey || props.selectedSourceFieldKey) return
      scheduleSourceStructureFit({ duration: 0, maxZoom: 0.78, attempts: 3 })
    })
    sourceCanvasResizeObserver.observe(canvas)
  },
  { flush: 'post' },
)

onBeforeUnmount(() => {
  if (nodeHoverTimer) globalThis.clearTimeout(nodeHoverTimer)
  if (cyInstance) { cyInstance.destroy(); cyInstance = null }
  sourceFitScheduleToken += 1
  sourceCanvasResizeObserver?.disconnect?.()
  sourceCanvasResizeObserver = null
})

function tableSearchText(table = {}) {
  return [
    table.tableName,
    table.tableAlias,
    table.datasourceName,
    table.schemaName,
    ...(table.fields || []).flatMap(field => [fieldName(field), fieldAlias(field), fieldType(field), field.mappingTargets, field.mappingSummary]),
  ].join(' ').toLowerCase()
}

function fieldSearchText(table = {}, field = {}) {
  return [
    table.tableName,
    table.tableAlias,
    fieldName(field),
    fieldAlias(field),
    fieldType(field),
    field.mappingTargets,
    field.mappingSummary,
    field.mappingRules,
  ].join(' ').toLowerCase()
}

function matchKeyword(text = '') {
  const key = keyword.value.trim().toLowerCase()
  return !key || String(text || '').toLowerCase().includes(key)
}

function matchStatusFilter(table = {}, fields = []) {
  if (mappingStatusFilter.value === 'all') return true
  return fields.some(field => fieldMappingKind(table, field) === mappingStatusFilter.value)
}

function matchFieldFilter(table = {}, field = {}) {
  if (!matchKeyword(fieldSearchText(table, field))) return false
  if (mappingStatusFilter.value === 'all') return true
  return fieldMappingKind(table, field) === mappingStatusFilter.value
}

function fieldBadges(table = {}, field = {}) {
  const badges = []
  const raw = field.raw || {}
  if (raw.primary_key || raw.is_primary_key || field.isPrimaryKey) badges.push(t('主键'))
  if (field.nullable === '否' || raw.nullable === false) badges.push(t('必填'))
  const kind = fieldMappingKind(table, field)
  if (kind === 'merge') badges.push(t('多源'))
  if (kind === 'split') badges.push(t('拆分'))
  return badges
}

function handleTableClick(table = {}) {
  if (suppressSourceCardSelection.value) return
  emit('select-table', buildTableResource(table))
}

function handleFieldClick(table = {}, field = {}) {
  if (suppressSourceCardSelection.value) return
  emit('select-field', buildFieldResource(table, field))
}

function openOntologyTarget(table = {}, field = {}) {
  const target = fieldMappings(table, field).map(mappingTargetPayload).find(Boolean)
  if (!target) return
  emit('open-ontology-target', {
    ...target,
    sourceTable: table.tableName,
    sourceField: fieldName(field),
    sourceFieldKey: sourceFieldKey(table.datasourceId, table.tableName, fieldName(field)),
  })
}

function openTableOntologyTarget(table = {}) {
  const target = tableOntologyTarget(table)
  if (!target?.className) return
  emit('open-ontology-target', {
    className: target.className,
    classAlias: target.classAlias,
    sourceTable: table.tableName,
    sourceField: '',
    sourceFieldKey: '',
  })
}

function buildTableResource(table = {}) {
  return {
    type: 'source-table',
    title: table.tableAlias || table.tableName || t('源表'),
    kind: t('源数据表'),
    summary: t('{0} 个字段', [table.fields?.length || 0]),
    defaultDrawerTab: 'detail',
    payload: table,
    datasourceId: table.datasourceId,
    datasourceName: table.datasourceName,
    tableName: table.tableName,
    tableRef: table.tableRef,
    schemaName: table.schemaName,
  }
}

function buildFieldResource(table = {}, field = {}) {
  const mappings = fieldMappings(table, field)
  const name = fieldName(field)
  return {
    type: 'source-field',
    title: fieldAlias(field) || name || t('源字段'),
    kind: t('源字段'),
    summary: fieldMappingLabel(table, field),
    defaultDrawerTab: mappings.length || hasFieldMapping(field) ? 'mapping' : 'issues',
    payload: { ...field, fieldName: name, mappings },
    datasourceId: table.datasourceId,
    datasourceName: table.datasourceName,
    tableName: table.tableName,
    fieldName: name,
    fieldType: fieldType(field),
    mappings,
  }
}
</script>

<template>
  <section class="source-structure-view">
    <!-- 画布顶部那一栏只有标题「数据来源结构图」，纯占地方（用户 2026-09-25 要求去掉）：
         模块名左栏与右栏标签都已标明，画布直接开始展示内容。 -->

    <!-- 用户 2026-09-25：不再占一整行通栏 —— 筛选改成**浮在画布上**的小卡（画布的一部分），
         搜索去掉（左树自带搜索，重复）；操作按钮与缩放仍在右上角浮动工具栏。 -->
    <div
      v-if="tables.length"
      class="source-canvas-toolbar"
      role="toolbar"
      :aria-label="$t('源结构画布工具栏')"
    >
      <div class="source-structure-filter-row">
        <a-select
          v-model:value="datasourceFilter"
          size="small"
          class="source-filter source-filter--source"
          :aria-label="$t('筛选数据来源')"
          :options="datasourceOptions"
        />
        <a-select
          v-if="showMappingStatusFilter"
          v-model:value="mappingStatusFilter"
          size="small"
          class="source-filter source-filter--status"
          :aria-label="$t('筛选映射状态')"
          :options="mappingStatusOptions"
        />
      </div>
    </div>

    <!-- 浮动工具栏：布局刷新 / 关系识别 / 手动连线，固定锚定画布右上角，
         不随右侧数据详情浮框移动；顶栏只保留筛选与搜索，避免通栏被挤压。
         缩放按钮与百分比已移除（2026-09-17 用户拍板）：Vue Flow 1.48 没有
         `update:viewport`，`sourceViewport` 只是本地镜像、永远停在初始 0.76，
         百分比与实际缩放不同步且加减按钮从陈旧值起算，属于无效控件；
         画布本身仍支持滚轮缩放（Vue Flow `zoomOnScroll` 默认开启）。 -->
    <div class="source-canvas-actions">
      <template v-if="tables.length">
        <a-tooltip :title="$t('重新计算源结构布局')">
          <button
            type="button"
            class="source-canvas-actions__icon"
            :aria-label="$t('重新计算源结构布局')"
            @click="relayoutSourceStructure"
          >
            <ReloadOutlined />
          </button>
        </a-tooltip>
        <a-tooltip :title="$t('打开 AI 工作台识别表间关系：确定性关系线索扫描 + 受控样本核验，采纳后写入来源关系')">
          <button
            type="button"
            class="source-canvas-actions__icon"
            :class="{ 'is-loading': recognizing }"
            :disabled="recognizing"
            :aria-label="$t('识别表间关系')"
            @click="runRelationshipRecognition"
          >
            <LoadingOutlined v-if="recognizing" spin />
            <LinkOutlined v-else />
          </button>
        </a-tooltip>
      </template>
    </div>

    <div
      v-if="!tables.length"
      class="source-structure-empty"
    >
      <ApartmentOutlined />
      <strong>{{ $t('暂无源结构') }}</strong>
      <span>{{ $t('在左侧数据来源上执行「识别结构」后，这里会显示表和字段。') }}</span>
    </div>

    <div
      v-else-if="!filteredDatasourceGroups.length"
      class="source-structure-empty"
    >
      <SearchOutlined />
      <strong>{{ $t('没有匹配的字段') }}</strong>
      <span>{{ $t('清空筛选条件后重新查看。') }}</span>
    </div>

    <div
      v-else
      ref="sourceCanvasRef"
      class="source-structure-canvas source-er-canvas"
    >
      <!-- 画布底层换成 Cytoscape（用户 2026-11-25）：和本体图谱同一个引擎、同一套
           语义布局（buildSemanticInitialPositions）、同样的圆节点与域框，
           只是节点填充用中性灰，跟本体对象的分域色区分开。 -->
      <div
        ref="cyCanvasRef"
        class="source-cy-canvas"
        :class="{ 'is-empty': !sourceFlowNodes.length }"
      ></div>
      <!-- Cytoscape 节点由 canvas 渲染，工具条通过覆盖层跟随节点屏幕坐标。 -->
      <div class="source-node-overlay">
        <div
          v-if="hoveredSourceTable"
          ref="sourceToolbarRef"
          class="source-node-toolbar"
          :style="sourceToolbarStyle"
          @mouseenter="holdNodeHover(hoverNodeId)"
          @mouseleave="releaseNodeHover"
        >
          <template v-if="isExcludedSourceTable(hoveredSourceTable)">
            <span class="sn-tool-scope">{{ $t('不建模') }}</span>
            <span class="sn-tool-sep" aria-hidden="true"></span>
          </template>
          <button
            v-for="action in sourceToolbarActions"
            :key="action.key"
            type="button"
            class="sn-tool-btn"
            :data-tip="$t(action.title)"
            :aria-label="$t(action.title)"
            @click.stop="emit(action.event, hoveredSourceTable)"
          >
            <component :is="action.icon" />
          </button>
        </div>
      </div>

    </div>
  </section>

  <a-modal
    v-model:open="relationshipEditOpen"
    :title="$t('编辑关系')"
    width="min(560px, calc(100vw - 48px))"
    :mask-closable="false"
  >
    <div class="source-rel-edit">
      <div class="source-rel-edit-field">
        <label>{{ $t('关系说明') }}</label>
        <a-textarea
          v-model:value="relationshipEditForm.reason"
          :rows="2"
          :maxlength="300"
          :placeholder="$t('例如：退货单通过服务单ID关联服务订单')"
        />
      </div>
      <div class="source-rel-edit-field">
        <label>{{ $t('来源') }}</label>
        <div class="source-rel-edit-endpoint">
          <a-select
            v-model:value="relationshipEditForm.sourceTable"
            :options="relationshipEditTableOptions"
            show-search
            option-filter-prop="label"
            :placeholder="$t('选择表')"
            @change="relationshipEditForm.sourceField = ''"
          />
          <a-select
            v-model:value="relationshipEditForm.sourceField"
            :options="relationshipEditFieldOptions('source')"
            show-search
            option-filter-prop="label"
            :placeholder="$t('选择字段')"
          />
        </div>
      </div>
      <div class="source-rel-edit-field">
        <label>{{ $t('目标') }}</label>
        <div class="source-rel-edit-endpoint">
          <a-select
            v-model:value="relationshipEditForm.targetTable"
            :options="relationshipEditTableOptions"
            show-search
            option-filter-prop="label"
            :placeholder="$t('选择表')"
            @change="relationshipEditForm.targetField = ''"
          />
          <a-select
            v-model:value="relationshipEditForm.targetField"
            :options="relationshipEditFieldOptions('target')"
            show-search
            option-filter-prop="label"
            :placeholder="$t('选择字段')"
          />
        </div>
      </div>
      <div class="source-rel-edit-note"> {{ $t('仅平台识别与人工添加的关系可编辑、可删除；数据库声明外键为只读。修改端点会按新增时的系统校验重新写入事实，校验失败时原关系保持不变。') }} </div>
    </div>
    <template #footer>
      <a-button
        class="source-rel-edit-delete"
        danger
        :loading="relationshipEditDeleting"
        @click="confirmDeleteRelationshipEdit"
      > {{ $t('删除') }} </a-button>
      <a-button @click="relationshipEditOpen = false">{{ $t('取消') }}</a-button>
      <a-button type="primary" :loading="relationshipEditSaving" @click="saveRelationshipEdit">{{ $t('保存') }}</a-button>
    </template>
  </a-modal>

</template>

<style scoped>
.source-structure-view {
  position: relative;
  width: 100%;
  height: 100%;
  display: flex;
  flex-direction: column;
  background:
    radial-gradient(circle at 20px 20px, rgba(148, 163, 184, 0.14) 1px, transparent 1px) 0 0 / 24px 24px,
    #ffffff;
}

.source-canvas-toolbar {
  position: absolute;
  top: 10px;
  left: 10px;
  z-index: 10;
  flex: 0 0 auto;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  width: auto;
  max-width: calc(100% - 140px);
  padding: 5px 7px;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  background: rgba(255, 255, 255, 0.95);
  box-shadow: 0 6px 18px rgba(15, 23, 42, 0.08);
}

.source-structure-filter-row {
  min-width: 0;
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}

.source-filter--source {
  width: 156px;
}

.source-filter--status {
  width: 124px;
}

.source-search {
  width: 190px;
}

/* 画布右上角浮动工具栏：只放源结构操作按钮（重算布局 / 识别关系 / 手动连线），
   固定锚定画布右缘，不随右侧数据详情浮框移动（详情浮框 z 更高，打开时自然覆盖） */
.source-canvas-actions {
  position: absolute;
  top: 112px;
  right: 12px;
  z-index: 11;
  display: inline-flex;
  align-items: center;
  height: 32px;
  overflow: hidden;
  border: 1px solid #d8e0ec;
  border-radius: 6px;
  background: #fff;
  box-shadow: 0 6px 18px rgba(15, 23, 42, 0.08);
}

.source-canvas-actions__icon,
.source-canvas-actions__text {
  height: 30px;
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 0 10px;
  border: 0;
  border-right: 1px solid #e8edf4;
  background: transparent;
  color: #475569;
  font-size: 12px;
  font-weight: 600;
  line-height: 30px;
  letter-spacing: 0;
  cursor: pointer;
  transition: background .14s ease, color .14s ease;
}

.source-canvas-actions__icon {
  width: 32px;
  justify-content: center;
  padding: 0;
}

.source-canvas-actions__icon:hover,
.source-canvas-actions__text:hover {
  background: #f1f5f9;
  color: #4f46e5;
}

.source-canvas-actions__icon.is-active,
.source-canvas-actions__text.is-active {
  background: #eef2ff;
  color: #4338ca;
}

.source-canvas-actions__icon.is-loading,
.source-canvas-actions__text.is-loading {
  color: #94a3b8;
  cursor: progress;
}

.source-canvas-actions__icon:disabled,
.source-canvas-actions__text:disabled {
  color: #94a3b8;
  cursor: progress;
}

.source-canvas-actions__icon :deep(svg),
.source-canvas-actions__text :deep(svg) {
  font-size: 12px;
}

.source-structure-canvas {
  position: relative;
  flex: 1;
  min-height: 0;
  padding-top: 0;
}

.source-relation-empty-hint {
  position: absolute;
  left: 50%;
  /* 用户 2026-09-25：这条提示从顶部挪到底部。注意左下角有统计数据栏（bottom:12px + 高约 34px），
     所以 bottom 取 54px 落在统计栏**上方**，两者不重叠（画布宽 399 时统计栏几乎占满整宽，
     若按 bottom:12px 居中会直接压在统计栏上）。 */
  bottom: 54px;
  z-index: 8;
  display: inline-flex;
  align-items: center;
  gap: 7px;
  max-width: min(520px, calc(100% - 48px));
  padding: 7px 10px;
  border: 1px solid #dbeafe;
  border-radius: 8px;
  background: rgba(239, 246, 255, 0.94);
  color: #475569;
  font-size: 12px;
  line-height: 1.35;
  transform: translateX(-50%);
  pointer-events: none;
}

.source-relation-empty-hint :deep(svg) {
  flex: 0 0 auto;
  color: #2563eb;
  font-size: 15px;
}

.source-relation-empty-hint span {
  color: #1e3a8a;
  font-weight: 600;
  white-space: nowrap;
}

.source-relation-empty-hint em {
  overflow: hidden;
  color: #64748b;
  font-style: normal;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.source-er-flow {
  width: 100%;
  height: 100%;
}

/* Cytoscape 画布容器：必须自己撑满（VueFlow 时代是组件自带高度） */
.source-cy-canvas {
  position: absolute;
  inset: 0;
  width: 100%;
  height: 100%;
  /* 与本体图谱画布同一底色（.workbench-relation-graph）：白底 + 冷灰点阵 22px */
  background:
    radial-gradient(circle at 1px 1px, rgba(148, 163, 184, 0.18) 1px, transparent 0),
    #fff;
  background-size: 22px 22px;
}

.source-er-flow :deep(.vue-flow__renderer),
.source-er-flow :deep(.vue-flow__pane) {
  cursor: grab;
}

.source-er-flow :deep(.vue-flow__edge-path) {
  stroke: #64748b;
  stroke-width: 2.2;
  opacity: 0.9;
}

.source-er-edge-path {
  stroke: #64748b;
  stroke-width: 2.2;
  fill: none;
  opacity: 0.9;
}

.source-er-edge-label {
  position: absolute;
  display: inline-flex;
  flex-direction: column;
  align-items: center;
  gap: 1px;
  min-width: 88px;
  max-width: 176px;
  padding: 5px 9px;
  border: 1px solid rgba(148, 163, 184, 0.82);
  border-radius: 7px;
  background: rgba(255, 255, 255, 0.94);
  color: #64748b;
  font-size: 12px;
  line-height: 1.25;
  text-align: center;
  box-shadow: 0 6px 14px rgba(15, 23, 42, 0.05);
  pointer-events: none;
}

.source-er-edge-label strong,
.source-er-edge-label span {
  overflow: hidden;
  max-width: 100%;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.source-er-edge-label strong {
  color: #334155;
  font-size: 12px;
  font-weight: 700;
}

.source-er-edge-label span {
  color: #64748b;
  font-size: 11px;
}

/* 可编辑关系（平台识别/人工事实）：标签可点击，进入编辑/删除弹框 */
.source-er-edge-label.is-editable {
  pointer-events: auto;
  cursor: pointer;
}

.source-er-edge-label.is-editable:hover {
  border-color: #818cf8;
  background: #eef2ff;
}

.source-er-edge-label.is-editable:hover strong,
.source-er-edge-label.is-editable:hover span {
  color: #4338ca;
}

.source-er-flow :deep(.vue-flow__node) {
  width: 340px;
  pointer-events: all;
}

.source-er-flow :deep(.vue-flow__node-source-table) {
  cursor: grab;
  /* VueFlow 的节点外壳默认按内容撑开（实测被撑到 211px），圆只有 92px，
     外壳一大节点就不在布局坐标上，还会互相压住。这里钉死尺寸。 */
  width: 92px !important;
  height: 92px !important;
  padding: 0 !important;
  border: 0 !important;
  background: transparent !important;
  box-shadow: none !important;
}

.source-er-flow :deep(.vue-flow__node-source-table:active) {
  cursor: grabbing;
}

.source-table-card {
  position: relative;
  width: 340px;
  min-width: 0;
  padding: 12px;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  background: rgba(255, 255, 255, 0.98);
  box-shadow: 0 10px 24px rgba(15, 23, 42, 0.05);
  cursor: grab;
  transition: border-color 0.16s ease, box-shadow 0.16s ease, transform 0.16s ease;
  user-select: none;
}

.source-er-flow :deep(.source-table-handle),
.source-er-flow :deep(.source-field-handle) {
  width: 8px;
  height: 8px;
  border: 0;
  background: transparent;
  box-shadow: none;
  opacity: 0;
  pointer-events: none;
}

/* 连线模式：字段手柄可见、可拖拽 */
.source-er-canvas--connect-mode .source-er-flow :deep(.source-field-handle) {
  opacity: 1;
  pointer-events: auto;
  cursor: crosshair;
  width: 11px;
  height: 11px;
  border: 2px solid #eef2ff;
  background: #4f46e5;
  box-shadow: 0 0 0 3px rgba(79, 70, 229, 0.18);
}

.source-er-canvas--connect-mode .source-er-flow :deep(.source-field-handle:hover) {
  background: #6366f1;
  box-shadow: 0 0 0 4px rgba(79, 70, 229, 0.26);
}

.source-connect-hint {
  position: absolute;
  top: 10px;
  left: 50%;
  transform: translateX(-50%);
  z-index: 12;
  display: inline-flex;
  align-items: center;
  gap: 6px;
  max-width: min(620px, calc(100% - 48px));
  padding: 7px 12px;
  border: 1px solid #c7d2fe;
  border-radius: 8px;
  background: #eef2ff;
  color: #3730a3;
  font-size: 12px;
  line-height: 18px;
}

.source-er-flow :deep(.source-table-handle--target),
.source-er-flow :deep(.source-table-handle--target) {
  top: -5px;
}

.source-er-flow :deep(.source-table-handle--source),
.source-er-flow :deep(.source-table-handle--source) {
  bottom: -5px;
}

.source-er-flow :deep(.source-table-handle) {
  left: 50%;
}

.source-er-flow :deep(.source-field-handle) {
  top: 50%;
  transform: translateY(-50%);
}

.source-er-flow :deep(.source-field-handle--target) {
  left: -5px;
}

.source-er-flow :deep(.source-field-handle--source) {
  right: -5px;
  left: auto;
}

.source-table-card:hover {
  border-color: #c7d2fe;
  box-shadow: 0 14px 28px rgba(79, 70, 229, 0.09);
}

.source-er-table-card.active {
  border-color: #818cf8;
  box-shadow: 0 0 0 3px rgba(99, 102, 241, 0.12), 0 14px 28px rgba(79, 70, 229, 0.1);
}

.source-er-table-card--highlighted {
  border-color: #93c5fd;
  background: #f8fbff;
  box-shadow: 0 0 0 3px rgba(59, 130, 246, 0.1), 0 12px 26px rgba(37, 99, 235, 0.08);
}

.source-er-table-card.compact {
  min-height: 104px;
}

.source-table-title,
.source-table-meta {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 8px;
}

.source-table-title div {
  min-width: 0;
}

.source-table-title-actions {
  display: inline-flex;
  align-items: center;
  flex-shrink: 0;
  gap: 5px;
}

.source-table-title div > strong,
.source-table-title div > span {
  display: block;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.source-table-title div > strong {
  color: #0f172a;
  font-size: 14px;
}

.source-table-title div > span,
.source-table-meta {
  color: #94a3b8;
  font-size: 12px;
}

.source-table-title em {
  flex-shrink: 0;
  padding: 2px 6px;
  border-radius: 999px;
  background: #eef2ff;
  color: #4f46e5;
  font-size: 12px;
  font-style: normal;
  font-weight: 700;
}

/* 表卡右上角变更徽标：挂在卡片外沿，不遮挡标题与操作 */
.source-table-change-badges {
  position: absolute;
  top: -9px;
  right: -6px;
  z-index: 3;
  display: inline-flex;
  align-items: center;
  gap: 4px;
}

.source-table-change-badge {
  display: inline-flex;
  align-items: center;
  min-height: 18px;
  padding: 0 7px;
  border-radius: 999px;
  font-size: 11px;
  font-style: normal;
  font-weight: 700;
  line-height: 18px;
  white-space: nowrap;
  box-shadow: 0 2px 6px rgba(15, 23, 42, .18);
}

.source-table-change-badge--structure {
  background: #fee2e2;
  color: #b91c1c;
  border: 1px solid #fecaca;
}

.source-table-change-badge--data {
  background: #dbeafe;
  color: #1d4ed8;
  border: 1px solid #bfdbfe;
}

/* 字段行右侧变更徽标 */
.source-field-change-badge {
  flex: none;
  display: inline-flex;
  align-items: center;
  min-height: 16px;
  padding: 0 5px;
  border-radius: 999px;
  background: #fff7ed;
  border: 1px solid #fed7aa;
  color: #c2410c;
  font-size: 10px;
  font-style: normal;
  font-weight: 700;
  line-height: 16px;
  white-space: nowrap;
}

.source-table-target {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 22px;
  height: 22px;
  border-radius: 6px;
  color: #64748b;
  cursor: pointer;
  pointer-events: auto;
}

.source-table-target:hover {
  background: #dbeafe;
  color: #2563eb;
}

.source-table-menu-trigger {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 22px;
  height: 22px;
  border-radius: 6px;
  color: #94a3b8;
  cursor: pointer;
  pointer-events: auto;
  font-size: 13px;
}

.source-table-menu-trigger:hover {
  background: #eef2ff;
  color: #4f46e5;
}

.source-table-meta {
  margin-top: 6px;
}

.source-table-modeling-status,
.source-table-quality-summary {
  display: flex;
  align-items: center;
  min-width: 0;
  margin-top: 7px;
  color: #64748b;
  font-size: 11px;
  line-height: 18px;
}

.source-table-modeling-status {
  justify-content: space-between;
  gap: 8px;
}

.source-table-modeling-status span {
  flex: none;
  padding: 1px 6px;
  border-radius: 999px;
  background: #eef2ff;
  color: #4f46e5;
  font-weight: 700;
}

.source-table-modeling-status strong,
.source-table-quality-summary {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.source-table-modeling-status strong {
  min-width: 0;
  color: #475569;
  font-size: 11px;
  font-weight: 600;
}

.source-table-quality-summary {
  padding: 3px 6px;
  border-radius: 6px;
  background: #f8fafc;
}

.source-table-meter {
  height: 4px;
  margin: 10px 0;
  overflow: hidden;
  border-radius: 999px;
  background: #e2e8f0;
}

.source-table-meter i {
  display: block;
  height: 100%;
  border-radius: inherit;
  background: #4f46e5;
}

.source-table-relations {
  display: flex;
  align-items: center;
  gap: 5px;
  min-width: 0;
  margin-top: 8px;
  overflow: hidden;
  color: #64748b;
  font-size: 11px;
}

.source-table-relations span {
  flex-shrink: 0;
  color: #94a3b8;
}

.source-table-relations i {
  display: inline-flex;
  align-items: center;
  gap: 3px;
  max-width: 120px;
  padding: 2px 5px;
  overflow: hidden;
  border-radius: 5px;
  background: #f1f5f9;
  color: #475569;
  font-style: normal;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.source-table-relations em {
  overflow: hidden;
  color: #94a3b8;
  font-style: normal;
  text-overflow: ellipsis;
}

.source-field-list {
  display: flex;
  flex-direction: column;
  gap: 5px;
}

.source-field-list--expanded {
  max-height: 846px;
  overflow-y: auto;
  overscroll-behavior: contain;
}

.source-field-row {
  position: relative;
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto;
  align-items: center;
  gap: 10px;
  width: 100%;
  min-height: 42px;
  padding: 6px 7px 6px 8px;
  border: 1px solid transparent;
  border-radius: 6px;
  background: #f8fafc;
  color: #475569;
  text-align: left;
  cursor: pointer;
  pointer-events: auto;
}

.source-field-row:hover,
.source-field-row.active {
  border-color: #c7d2fe;
  background: #eef2ff;
}

.source-field-row--highlighted {
  border-color: #bfdbfe;
  background: #eff6ff;
}

.source-field-row--relation-source,
.source-field-row--relation-target {
  border-color: rgba(148, 163, 184, 0.42);
}

.source-field-row--relation-both {
  background: linear-gradient(90deg, rgba(236, 253, 245, 0.62), rgba(239, 246, 255, 0.72));
}

.source-field-relation-marker {
  position: absolute;
  top: 50%;
  z-index: 2;
  width: 9px;
  height: 9px;
  border-radius: 999px;
  transform: translateY(-50%);
  pointer-events: none;
}

.source-field-relation-marker--target {
  left: -5px;
  border: 2px solid #10b981;
  background: #ffffff;
  box-shadow: 0 0 0 3px rgba(16, 185, 129, 0.14);
}

.source-field-relation-marker--source {
  right: -5px;
  border: 2px solid #ffffff;
  background: #2563eb;
  box-shadow: 0 0 0 3px rgba(37, 99, 235, 0.16);
}

.source-field-info {
  display: flex;
  flex-direction: column;
  justify-content: center;
  gap: 3px;
  min-width: 0;
}

.source-field-name {
  min-width: 0;
}

.source-field-name strong,
.source-field-name em {
  display: block;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.source-field-name strong {
  color: #1e293b;
  font-size: 12px;
  max-width: 100%;
}

.source-field-name em,
.source-field-type {
  color: #94a3b8;
  font-size: 11px;
  font-style: normal;
}

.source-field-subline {
  display: flex;
  align-items: center;
  gap: 5px;
  min-width: 0;
}

.source-field-badges {
  display: inline-flex;
  align-items: center;
  gap: 3px;
  flex-shrink: 0;
}

.source-field-badges i {
  padding: 1px 4px;
  border-radius: 5px;
  background: #e2e8f0;
  color: #64748b;
  font-size: 10px;
  font-style: normal;
}

.source-field-actions {
  display: inline-flex;
  align-items: center;
  justify-content: flex-end;
  gap: 8px;
  min-width: 96px;
  max-width: 142px;
}

.source-field-status {
  display: flex;
  flex-direction: column;
  align-items: flex-end;
  min-width: 0;
}

.source-field-status b,
.source-field-status em {
  display: block;
  overflow: hidden;
  max-width: 100%;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.source-field-status b {
  color: #64748b;
  font-size: 11px;
}

.source-field-status em {
  color: #94a3b8;
  font-size: 11px;
  font-style: normal;
  font-weight: 500;
}

.source-field-row--mapped .source-field-status b,
.source-field-row--merge .source-field-status b,
.source-field-row--split .source-field-status b,
.source-field-row--new .source-field-status b {
  color: #4f46e5;
}

.source-field-row--unmapped .source-field-status b {
  color: #dc2626;
}

/* 已忽略（字段级处置，不参与建模）：琥珀色，与「已映射（靛蓝）」「未映射（红）」区分。
   2026-09-17 用户要求：画布上必须有文字/颜色表明这个字段被忽略了。 */
.source-field-row--ignored .source-field-status b {
  color: #b45309;
}

.source-field-row--ignored {
  background: #fffbeb;
}

.source-field-target {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 22px;
  height: 22px;
  flex: 0 0 22px;
  border-radius: 6px;
  color: #64748b;
  cursor: pointer;
  pointer-events: auto;
}

.source-field-target:hover {
  background: #dbeafe;
  color: #2563eb;
}

.source-table-more {
  width: 100%;
  margin-top: 8px;
  padding: 4px 6px;
  border: 0;
  border-radius: 6px;
  background: #f1f5f9;
  color: #64748b;
  font-size: 12px;
  cursor: pointer;
  pointer-events: auto;
}

.source-structure-empty {
  margin: auto;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 6px;
  color: #94a3b8;
  font-size: 12px;
}

.source-structure-empty :deep(svg) {
  color: #94a3b8;
  font-size: 24px;
}

.source-structure-empty strong {
  color: #334155;
  font-size: 15px;
}

.source-field-synthetic-tag {
  display: inline-block;
  padding: 0 4px;
  border-radius: 4px;
  background: #eef2ff;
  color: #4f46e5;
  font-size: 9px;
  font-style: normal;
  line-height: 14px;
  white-space: nowrap;
}

.source-relationship-modal-state {
  padding: 18px 0;
  color: #64748b;
  font-size: 12px;
  text-align: center;
}

.source-relationship-modal-summary {
  margin: 0 0 10px;
  color: #475569;
  font-size: 12px;
  line-height: 18px;
}

/* 结果弹框：用途说明卡 */
.source-rel-result-purpose {
  display: grid;
  gap: 4px;
  margin-bottom: 10px;
  padding: 10px 12px;
  border: 1px solid #e0e7ff;
  border-radius: 10px;
  background: #f5f7ff;
}

.source-rel-result-purpose strong {
  color: #312e81;
  font-size: 12px;
}

.source-rel-result-purpose p {
  margin: 0;
  color: #475569;
  font-size: 12px;
  line-height: 18px;
}

/* 左右分栏：左列表 + 右详情 */
.source-rel-result-layout {
  display: grid;
  grid-template-columns: minmax(0, 1fr) minmax(0, 1.15fr);
  gap: 12px;
  align-items: start;
}

.source-relationship-candidates {
  display: grid;
  gap: 6px;
  max-height: 52vh;
  overflow: auto;
  padding: 2px;
}

.source-relationship-candidate {
  display: flex;
  gap: 8px;
  align-items: flex-start;
  padding: 7px 10px;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  background: #fff;
  cursor: pointer;
  transition: border-color .14s ease, background .14s ease;
}

.source-relationship-candidate:hover {
  border-color: #c7d2fe;
  background: #f8faff;
}

.source-relationship-candidate.is-detail-active {
  border-color: #818cf8;
  background: #eef2ff;
}

.source-relationship-candidate-body {
  min-width: 0;
  display: grid;
  gap: 2px;
}

.source-relationship-candidate-line {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
  align-items: center;
  font-size: 12px;
  color: #0f172a;
}

.source-relationship-candidate-line em {
  color: #64748b;
  font-style: normal;
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-size: 11px;
}

.source-relationship-candidate-reason {
  color: #94a3b8;
  font-size: 11px;
  line-height: 16px;
  overflow-wrap: anywhere;
}

/* 右侧详情面板 */
.source-rel-detail {
  display: grid;
  gap: 10px;
  max-height: 52vh;
  overflow: auto;
  padding: 12px 14px;
  border: 1px solid #e2e8f0;
  border-radius: 10px;
  background: #fbfdff;
}

.source-rel-detail-head {
  display: flex;
  align-items: center;
  gap: 8px;
}

.source-rel-detail-head strong {
  color: #0f172a;
  font-size: 13px;
}

.source-rel-detail-section {
  display: grid;
  gap: 6px;
}

.source-rel-detail-section h4 {
  margin: 0;
  color: #64748b;
  font-size: 11px;
  font-weight: 600;
  letter-spacing: .4px;
}

.source-rel-detail-section p {
  margin: 0;
  color: #334155;
  font-size: 12px;
  line-height: 18px;
  overflow-wrap: anywhere;
}

.source-rel-detail-endpoint {
  display: grid;
  grid-template-columns: 34px minmax(0, 1fr);
  gap: 8px;
  align-items: center;
  padding: 6px 10px;
  border: 1px solid #f1f5f9;
  border-radius: 8px;
  background: #fff;
}

.source-rel-detail-endpoint-role {
  color: #94a3b8;
  font-size: 11px;
}

.source-rel-detail-endpoint-copy {
  min-width: 0;
  display: grid;
  gap: 1px;
}

.source-rel-detail-endpoint-copy strong {
  color: #1e293b;
  font-size: 12px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.source-rel-detail-endpoint-copy em {
  color: #64748b;
  font-style: normal;
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-size: 11px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.source-rel-detail-arrow {
  color: #94a3b8;
  font-size: 12px;
  text-align: center;
}

.source-rel-detail-metrics {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}

.source-rel-detail-metrics span {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 4px 10px;
  border: 1px solid #f1f5f9;
  border-radius: 999px;
  background: #fff;
  color: #64748b;
  font-size: 11px;
}

.source-rel-detail-metrics strong {
  color: #0f172a;
  font-size: 12px;
}

.source-rel-detail-metrics strong.is-warn {
  color: #b45309;
}

.source-rel-detail-note {
  color: #94a3b8 !important;
  font-size: 11px !important;
}

.source-rel-detail-note.is-warn {
  color: #b45309 !important;
}

.source-rel-detail-samples {
  display: grid;
  gap: 4px;
}

.source-rel-detail-sample {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 18px minmax(0, 1fr);
  gap: 6px;
  align-items: center;
  padding: 4px 8px;
  border: 1px solid #f1f5f9;
  border-radius: 6px;
  background: #fff;
}

.source-rel-detail-sample code {
  overflow: hidden;
  color: #1e293b;
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-size: 11px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.source-rel-detail-sample i {
  color: #94a3b8;
  font-size: 11px;
  font-style: normal;
  text-align: center;
}

.source-relationship-modal-actions {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
  margin-top: 12px;
}

/* ── 表间关系识别：功能说明弹框 ── */
.source-rel-intro {
  display: grid;
  gap: 12px;
}

.source-rel-intro-lead {
  margin: 0;
  color: #334155;
  font-size: 13px;
  line-height: 20px;
}

.source-rel-intro-steps {
  margin: 0;
  padding: 12px 14px;
  display: grid;
  gap: 8px;
  border: 1px solid #e2e8f0;
  border-radius: 10px;
  background: #fff;
}

.source-rel-intro-steps li {
  display: grid;
  grid-template-columns: 96px minmax(0, 1fr);
  gap: 8px;
  align-items: baseline;
  font-size: 12px;
  line-height: 18px;
}

.source-rel-intro-steps strong { color: #1e293b; font-weight: 600; }
.source-rel-intro-steps span { color: #64748b; }

.source-rel-intro-note {
  display: grid;
  gap: 6px;
  padding: 10px 12px;
  border: 1px solid #e0e7ff;
  border-radius: 10px;
  background: #f5f7ff;
}

.source-rel-intro-note p {
  margin: 0;
  color: #475569;
  font-size: 12px;
  line-height: 18px;
}

/* ── 表间关系识别：步骤进度弹框 ── */
.source-rel-progress {
  display: grid;
  gap: 12px;
}

.source-rel-progress-row {
  display: flex;
  align-items: center;
  gap: 10px;
}

.source-rel-progress-row :deep(.ant-progress) { flex: 1; }

.source-rel-progress-label {
  flex: 0 0 auto;
  color: #64748b;
  font-size: 12px;
}

.source-rel-progress-meta {
  margin: -4px 0 0;
  color: #94a3b8;
  font-size: 11px;
}

.source-rel-progress-steps {
  display: grid;
  gap: 4px;
  padding: 12px 14px;
  border: 1px solid #e2e8f0;
  border-radius: 10px;
  background: #fff;
}

.source-rel-progress-step {
  display: flex;
  align-items: flex-start;
  gap: 8px;
  padding: 6px 8px;
  border-radius: 8px;
}

.source-rel-progress-step-icon {
  flex: 0 0 auto;
  width: 18px;
  margin-top: 1px;
  color: #94a3b8;
  font-size: 14px;
  display: inline-flex;
  justify-content: center;
}

.source-rel-progress-step.is-completed .source-rel-progress-step-icon { color: #16a34a; }
.source-rel-progress-step.is-running .source-rel-progress-step-icon { color: #4f46e5; }
.source-rel-progress-step.is-failed .source-rel-progress-step-icon { color: #dc2626; }

.source-rel-progress-step.is-running { background: #eef2ff; }
.source-rel-progress-step.is-failed { background: #fef2f2; }

.source-rel-progress-step-dot {
  width: 16px;
  height: 16px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  border-radius: 50%;
  background: #e2e8f0;
  color: #64748b;
  font-size: 10px;
  font-weight: 600;
}

.source-rel-progress-step-copy {
  min-width: 0;
  display: grid;
  gap: 1px;
}

.source-rel-progress-step-copy strong { color: #334155; font-size: 12px; font-weight: 600; }

.source-rel-progress-step-copy small {
  color: #94a3b8;
  font-size: 11px;
  line-height: 16px;
  overflow-wrap: anywhere;
}

.source-rel-progress-failed {
  display: flex;
  align-items: flex-start;
  gap: 10px;
  padding: 12px 14px;
  border: 1px solid #fecaca;
  border-radius: 10px;
  background: #fef2f2;
}

.source-rel-progress-failed > .anticon { color: #dc2626; font-size: 18px; margin-top: 2px; }
.source-rel-progress-failed div { flex: 1; min-width: 0; display: grid; gap: 2px; }
.source-rel-progress-failed strong { color: #7f1d1d; font-size: 12px; }
.source-rel-progress-failed span { color: #b91c1c; font-size: 11px; }

.source-rel-progress-note {
  margin: 0;
  color: #64748b;
  font-size: 12px;
}

.source-rel-progress-footer {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
}

/* ── 关系编辑弹框（添加/编辑/删除闭环） ── */
.source-rel-edit {
  display: grid;
  gap: 12px;
}

.source-rel-edit-field {
  display: grid;
  gap: 6px;
}

.source-rel-edit-field label {
  color: #334155;
  font-size: 12px;
  font-weight: 600;
}

.source-rel-edit-endpoint {
  display: grid;
  grid-template-columns: 1.2fr 1fr;
  gap: 8px;
}

.source-rel-edit-note {
  padding: 10px 12px;
  border: 1px solid #e0e7ff;
  border-radius: 10px;
  background: #f5f7ff;
  color: #475569;
  font-size: 12px;
  line-height: 18px;
}

.source-rel-edit-delete {
  margin-right: auto;
}
</style>


<style scoped>
/* 用户 2026-09-25：顶部那栏原本是整行通栏，现在改成浮在画布左上角的小卡（画布的一部分），
   不再单独占一行；搜索框已移除（左树自带搜索）。 */
.source-canvas-toolbar {
  position: absolute;
  top: 10px;
  left: 10px;
  z-index: 6;
  display: inline-flex;
  align-items: center;
  padding: 4px 6px;
  border: 1px solid #e8ecf3;
  border-radius: 8px;
  background: rgba(255, 255, 255, 0.96);
  box-shadow: 0 1px 2px rgba(15, 23, 42, .04), 0 2px 8px -4px rgba(15, 23, 42, .06);
}
</style>


<style scoped>
/* 用户 2026-09-25：右上角浮动工具栏要与左上角筛选卡**同一顶线**。
   原来的 top:112px 是旧布局遗留（那时上面还有整行筛选栏 + 标题栏，共约 112px）；
   现在筛选已是浮层（top:10px）、标题栏也已删除，112px 就悬在半空了。
   高度同时统一成 34px，两颗控件才真正齐平（原来右 32px / 左 34px，差 2px 仍看得出错位）。 */
.source-canvas-actions {
  top: 10px;
  height: 34px;
}
</style>

<style scoped>
/* 同一行摆两个浮层时，画布只有 399px：左卡实测 302 + 右栏 98 = 400 > 399 → 会重叠 24px。
   这里给左卡留出右栏的位置（右栏 98 + 右边距 12 + 间隙 10 ≈ 120），并让两个筛选可收缩。 */
.source-canvas-toolbar {
  max-width: calc(100% - 122px);
}
.source-canvas-toolbar .source-structure-filter-row {
  min-width: 0;
  flex-wrap: nowrap;
}
.source-canvas-toolbar .source-filter {
  flex: 0 1 auto;
  min-width: 0;
}
.source-canvas-toolbar .source-filter--source { width: 144px; }
.source-canvas-toolbar .source-filter--status { width: 98px; }
</style>

<style scoped>
/* 数据来源结构图的圆节点（用户 2026-11-25）
   和本体图谱同一套视觉语言：圆、无卡片、只留表名；
   颜色刻意用中性灰——本体对象有分域色，两者要一眼分得开。 */
.source-graph-node {
  position: relative;
  width: 92px;
  height: 92px;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 1px;
  padding: 10px;
  box-sizing: border-box;
  border: 1.5px solid #cbd5e1;
  border-radius: 50%;
  background: #f1f5f9;
  color: #475569;
  cursor: pointer;
  user-select: none;
  transition: border-color .14s ease, background .14s ease, box-shadow .14s ease;
}
.source-graph-node:hover { border-color: #94a3b8; background: #e8eef6; }
.source-graph-node.is-highlighted { box-shadow: 0 0 0 3px rgba(99, 102, 241, .16); }
.source-graph-node.is-active {
  border-color: #6366f1;
  background: #fff;
  color: #312e81;
  box-shadow: 0 0 0 3px rgba(99, 102, 241, .22);
}
.source-graph-node-label {
  max-width: 72px;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
  font-size: 12px;
  font-weight: 600;
  line-height: 1.25;
  text-align: center;
  word-break: break-word;
}
.source-graph-node-meta { font-size: 10px; color: #94a3b8; }
.source-graph-node.is-active .source-graph-node-meta { color: #818cf8; }
.source-graph-node-flag {
  position: absolute;
  top: 8px;
  right: 14px;
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: #f59e0b;
  border: 1.5px solid #fff;
}
/* 手柄要留着（边的锚点），但不许露出来 */
.source-graph-handle {
  width: 1px;
  height: 1px;
  min-width: 0;
  min-height: 0;
  border: 0;
  background: transparent;
  opacity: 0;
  pointer-events: none;
}

/* ── 节点覆盖层：徽标 + 悬停工具条 ───────────────────────────── */
.source-node-overlay {
  position: absolute;
  inset: 0;
  z-index: 3;
  pointer-events: none;
  overflow: hidden;
}
.sn-tool-scope {
  padding: 0 5px;
  border-radius: 4px;
  background: #fbf1f1;
  color: #b06262;
  font-size: 11px;
  line-height: 18px;
  white-space: nowrap;
}
.sn-tool-sep {
  width: 1px;
  height: 18px;
  margin: 0 2px;
  background: #eceff4;
}

.source-node-toolbar {
  position: absolute;
  transform-origin: left top;
  display: flex;
  align-items: center;
  width: max-content;
  gap: 1px;
  padding: 3px 4px;
  border: 1px solid #e2e7ee;
  border-radius: 10px;
  background: #fff;
  box-shadow: 0 8px 22px -12px rgba(15, 23, 42, .38), 0 1px 2px rgba(15, 23, 42, .05);
  pointer-events: auto;
}
.sn-tool-btn {
  position: relative;
  display: inline-grid;
  place-items: center;
  width: 28px;
  height: 28px;
  padding: 0;
  border: 0;
  border-radius: 7px;
  background: transparent;
  color: #556070;
  font-size: 15px;
  cursor: pointer;
  transition: background-color .12s ease, color .12s ease;
}
.sn-tool-btn:hover { background: #eef2f7; color: #1f2937; }
/* 自绘提示气泡：不用浏览器原生 title（用户 2026-11-25），也不依赖弹层组件
   （这个覆盖层是 transform 出来的，弹层定位容易跑偏） */
.sn-tool-btn::after {
  content: attr(data-tip);
  position: absolute;
  left: 50%;
  bottom: calc(100% + 7px);
  z-index: 5;
  padding: 3px 8px;
  border-radius: 6px;
  background: rgba(30, 38, 50, .94);
  color: #fff;
  font-size: 11px;
  line-height: 16px;
  white-space: nowrap;
  opacity: 0;
  transform: translateX(-50%) translateY(2px);
  transition: opacity .12s ease, transform .12s ease;
  pointer-events: none;
}
.sn-tool-btn:hover::after,
.sn-tool-btn:focus-visible::after {
  opacity: 1;
  transform: translateX(-50%) translateY(0);
}
</style>
