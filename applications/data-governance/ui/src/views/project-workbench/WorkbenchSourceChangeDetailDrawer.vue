<script setup>
import { computed, ref, watch } from 'vue'
import { message, Modal } from 'ant-design-vue'
import { DownOutlined } from '@ant-design/icons-vue'
import { sourceChangeDetailActions } from './sourceChangeDetailActions'
import api from '@/api'
import { canCreateIncrementalSync } from './workbenchChangeState'
import { normalizeChangeStatus } from './changePresentation'
import {
  changeTypeLabel,
  compatibilityDescription,
  compatibilityLabel,
  impactStatusDescription,
  policyDecisionLabel,
  riskLevelLabel,
} from './workbenchChangeLabels'
import { t } from '@/i18n'

const props = defineProps({
  open: { type: Boolean, default: false },
  projectId: { type: Number, default: 0 },
  change: { type: Object, default: null },
  renameReviewIds: { type: Array, default: () => [] },
})

const emit = defineEmits(['update:open', 'changed'])
const loading = ref(false)
const actionLoading = ref('')
const syncLoading = ref(false)
const error = ref('')
const detail = ref(null)
const renameBindingOpen = ref(false)
const renameCandidatesLoading = ref(false)
const renameCandidates = ref([])
const renameCandidateId = ref(null)
const renameBindingReason = ref('')
const renameError = ref('')
let renameRequestId = 0
const selectedRenameCandidate = computed(() => renameCandidates.value.find(candidate => candidate.id === renameCandidateId.value))
const renameSubmitting = computed(() => actionLoading.value === 'rename-binding')

const detailChange = computed(() => {
  const { raw, ...change } = props.change || {}
  const { raw: detailRaw, ...current } = detail.value?.change || {}
  return { ...change, ...raw, ...detailRaw, ...current, statusKey: current.status || raw?.status || change.statusKey }
})
const impact = computed(() => detail.value?.impact || detailChange.value.impact_payload || {})
const decision = computed(() => detail.value?.decision || {})
const changeId = computed(() => detailChange.value.id)
const isDataChange = computed(() => (
  String(changeId.value || '').startsWith('batch:')
  || String(changeId.value || '').startsWith('event:')
  || ['data_batch', 'row_insert', 'row_update', 'row_delete'].includes(String(detailChange.value.change_type || '').toLowerCase())
  || ['data_batch', 'data_event'].includes(String(detailChange.value.kind || '').toLowerCase())
))
const isBatch = computed(() => String(changeId.value || '').startsWith('batch:') || detailChange.value.change_type === 'data_batch')
const isDataEvent = computed(() => (
  String(changeId.value || '').startsWith('event:')
  || String(detailChange.value.kind || '').toLowerCase() === 'data_event'
  || ['row_insert', 'row_update', 'row_delete'].includes(String(detailChange.value.change_type || '').toLowerCase())
))
const status = computed(() => String(detailChange.value.status || '').toLowerCase())
const approvalStatus = computed(() => String(detailChange.value.approval_status || '').toLowerCase())
const isRecordedBatch = computed(() => isBatch.value && approvalStatus.value === 'pending' && detailChange.value.review_required === false)
const displayStatusLabel = computed(() => isRecordedBatch.value ? t('仅记录') : normalizeChangeStatus(detailChange.value))
const operationBusy = computed(() => loading.value || Boolean(actionLoading.value) || syncLoading.value || renameCandidatesLoading.value)
const policyBlocked = computed(() => ['block', 'blocked'].includes(String(detailChange.value.policy_decision || '').toLowerCase()) || status.value === 'blocked')
const canCreateSync = computed(() => canCreateIncrementalSync(detailChange.value))
const canBindExplicitRename = computed(() => (
  !isDataChange.value
  && ['column_added', 'column_removed'].includes(String(detailChange.value.change_type || '').toLowerCase())
  && ['detected', 'classified', 'waiting_approval', 'auto_approved', 'blocked', 'failed'].includes(status.value)
))
const renameBinding = computed(() => detailChange.value.approval_payload?.rename_binding || null)
const currentFieldWasAdded = computed(() => detailChange.value.change_type === 'column_added')
const renamePair = computed(() => {
  const counterpart = selectedRenameCandidate.value?.column_name
  const current = detailChange.value.column_name
  if (!current || !counterpart) return null
  return currentFieldWasAdded.value ? { old: counterpart, next: current } : { old: current, next: counterpart }
})
const staleItems = computed(() => {
  const payload = impact.value || {}
  const candidates = payload.release_candidates || payload.stale_release_candidates || payload.stale_candidates
  if (Array.isArray(candidates) && candidates.length) return candidates
  const stale = detailChange.value.stale || detailChange.value.source_change_stale || detailChange.value.release_candidate_stale
  return stale ? [{ status: 'stale', reason: detailChange.value.stale_reason || t('发布候选引用的来源版本已过期') }] : []
})
const blockedItems = computed(() => {
  const payload = impact.value || {}
  return payload.blocked_items || payload.blockers || (policyBlocked.value ? [payload.reason || detailChange.value.description || t('策略阻断')] : [])
})

// ===== 面向用户的文案 =====

const compatibilityKey = computed(() => String(impact.value.compatibility_class || detailChange.value.compatibility_class || '').toLowerCase())
const impactStatusKey = computed(() => String(impact.value.impact_status || detailChange.value.impact_status || '').toLowerCase())
const hasImpactResult = computed(() => ['blocking', 'warning', 'none', 'approved'].includes(impactStatusKey.value))
const directApplyBlocked = computed(() => impactStatusKey.value === 'blocking' || compatibilityKey.value === 'breaking')

const actions = computed(() => sourceChangeDetailActions({
  status: status.value,
  approvalStatus: approvalStatus.value,
  isDataChange: isDataChange.value,
  isBatch: isBatch.value,
  hasSnapshot: Boolean(detailChange.value.snapshot_after_id),
  policyBlocked: policyBlocked.value,
  directApplyBlocked: directApplyBlocked.value,
  canCreateSync: canCreateSync.value && detailChange.value.incremental_available === true,
  reviewRequired: detailChange.value.review_required,
}))

const headline = computed(() => isBatch.value ? t('数据变更批次') : changeTypeLabel(detailChange.value.change_type || props.change?.change))
const sourcePath = computed(() => {
  const source = detailChange.value.source_name || detailChange.value.datasourceName || t('数据来源')
  const target = [detailChange.value.table_name || detailChange.value.tableName, detailChange.value.column_name || detailChange.value.fieldName].filter(Boolean).join('.')
  return target ? `${source} / ${target}` : source
})

const operationHint = computed(() => {
  if (isBatch.value) {
    if (approvalStatus.value === 'rejected') return t('此批次已排除，不会用于生成增量同步任务。')
    if (detailChange.value.review_reason === 'saved_file_revision') return t('文件数据已保存，可在数据同步中使用当前版本。')
    if (detailChange.value.review_reason === 'manual_file_publish' && actions.value.primary === 'approve') return t('确认后，可在数据同步中发布这批文件变更。')
    if (actions.value.primary === 'approve') return t('确认后，这批数据可纳入增量同步。')
    if (detailChange.value.review_required === false && approvalStatus.value === 'pending') {
      const reason = detailChange.value.review_reason
      if (reason === 'before_first_publish') return t('本体尚未发布，此批次仅供查看。')
      if (reason === 'before_first_sync') return t('同步目标尚无基准，请先在「数据同步」完成首次同步。')
      if (reason === 'automatic_approval') return t('项目配置为自动确认，此批次无需人工操作。')
      return t('此批次当前无需人工决定。同步条件可在「数据同步」中查看。')
    }
    if (status.value === 'failed') return t('上次同步失败，请在「数据同步」中查看失败原因。')
    if (['release_queued', 'release_running'].includes(status.value)) return t('请在「数据同步」中查看任务进度。')
    if (actions.value.primary === 'sync') return t('按本批变更的行生成增量同步。')
    return ''
  }
  if (isDataChange.value) return t('该记录随所属数据批次处理。')
  if (detailChange.value.review_required === false) return t('可在本体建模时按需选用这项结构变化。')
  if (policyBlocked.value) return t('处理阻断原因后，可重新分析影响。')
  if (actions.value.primary === 'impact') return t('先分析这次变更涉及的本体、映射和同步任务。')
  if (actions.value.primary === 'approve') return t('请核对上方的结构变化。确认只记录结果，随后可单独应用。')
  if (actions.value.primary === 'apply') return t('应用后，平台会更新来源结构版本，并将受影响的映射和发布配置标记为待复核。')
  if (status.value === 'auto_approved' && directApplyBlocked.value) return t('这项变更需要先处理影响，无法直接应用。')
  if (['waiting_approval', 'classified', 'auto_approved'].includes(status.value) && !detailChange.value.snapshot_after_id) return t('缺少对应的结构版本，暂时无法继续处理。')
  return ''
})

const primaryLabel = computed(() => ({
  approve: isBatch.value ? t('纳入增量同步') : t('确认结构变更'),
  apply: t('应用结构变更'),
  impact: hasImpactResult.value ? t('重新分析') : t('分析影响'),
  sync: t('生成增量同步'),
}[actions.value.primary] || ''))

const moreLabels = computed(() => ({
  ignore: t('忽略此变更'),
  reject: isBatch.value ? t('不纳入增量同步') : t('标记为误报'),
  reopen: t('重新打开'),
}))

function runPrimaryAction() {
  const handler = { approve, apply, impact: previewImpact, sync: createSync }[actions.value.primary]
  if (!operationBusy.value) return handler?.()
}

function runMoreAction({ key }) {
  if (operationBusy.value || !actions.value.more.includes(key)) return
  const descriptions = {
    reject: isBatch.value ? t('此操作会排除此批次的增量同步资格，确认后无法重新纳入。源库数据保持原状，后续全量同步仍按发布范围读取数据。') : t('适用于数据来源实际未发生这项变化。提案会退出待办。'),
    ignore: t('适用于变化真实存在，但不需要纳入后续治理。提案会退出待办。'),
    reopen: t('提案将回到待处理状态。'),
  }
  Modal.confirm({
    title: moreLabels.value[key],
    content: descriptions[key],
    okText: moreLabels.value[key],
    cancelText: t('取消'),
    onOk: { reject, ignore, reopen }[key],
  })
}

const blockedSummary = computed(() => {
  const parts = blockedItems.value.map(item => blockedItemText(item)).filter(Boolean)
  if (parts.length) return parts.join('；')
  const code = detailChange.value.policy_decision || decision.value.reason_code
  if (code) return t('策略决定：{0}', [policyDecisionLabel(code)])
  return t('请检查项目的变更策略。')
})

const batchFacts = computed(() => {
  const payload = isBatch.value ? (impact.value || {}) : {}
  const facts = []
  const tables = extractTableNames(payload)
  if (tables.length) facts.push({ label: t('涉及数据表'), value: t('{0} 张表', [tables.length]) })
  if (payload.row_count != null) {
    facts.push({ label: detailChange.value.origin === 'sql_dataset' ? t('写入行数') : t('变更行数'), value: t('{0} 行', [payload.row_count]) })
  }
  const eventCount = Number(payload.event_count ?? payload.event_ids?.length ?? 0)
  if (eventCount > 0 && eventCount !== Number(payload.row_count)) {
    facts.push({ label: t('变更事件数'), value: String(eventCount) })
  }
  if (detailChange.value.origin !== 'sql_dataset') {
    for (const [key, label] of [['insert', t('新增')], ['update', t('修改')], ['delete', t('删除')]]) {
      if (Number(payload[key]) > 0) facts.push({ label, value: t('{0} 行', [payload[key]]) })
    }
  }
  const deleteMode = payload.delete_mode
  if (deleteMode) {
    const modeLabels = { block: t('不允许删除'), ignore: t('忽略删除'), enabled: t('允许删除'), allow: t('允许删除') }
    facts.push({ label: t('删除处理方式'), value: modeLabels[String(deleteMode).toLowerCase()] || String(deleteMode) })
  }
  return facts
})

const rowsLoading = ref(false)
const rowsError = ref('')
const rowsData = ref({ items: [], columns: [], total: 0 })
const rowsTable = ref('')
const rowsState = ref('all')
const rowsPage = ref(1)
const rowsPageSize = ref(50)
// 预览接口返回的真实表清单（表名与行数），优先于批次摘要中的表名
const previewTables = ref([])
// 明细按需读取。切换批次或筛选时，旧响应不能覆盖当前预览。
const detailCollapseKeys = ref([])
const isPreviewPanelOpen = computed(() => detailCollapseKeys.value.includes('batch-preview'))
let rowsRequestId = 0

const tableRowBreakdown = computed(() => {
  // 优先使用预览接口返回的真实表清单；尚未加载时回退到批次摘要中的表名
  if (previewTables.value.length) {
    return previewTables.value.map(item => ({
      table_name: String(item?.table_name || '').trim(),
      row_count: Number(item?.row_count || 0),
    })).filter(item => item.table_name)
  }
  const payload = impact.value || {}
  const rows = payload.table_rows || []
  const counts = payload.table_row_counts || detailChange.value.table_row_counts || {}
  if (Array.isArray(rows) && rows.length) {
    return rows.map(item => ({
      table_name: String(item?.table_name || '').trim(),
      row_count: Number(item?.row_count || 0),
    })).filter(item => item.table_name)
  }
  return Object.keys(counts).map(name => ({
    table_name: name,
    row_count: Number(counts[name] || 0),
  }))
})

const rowTableOptions = computed(() => [
  { value: '', label: t('全部表') },
  ...previewTables.value.map(item => ({
    value: item.table_name,
    label: t('{0}（{1} 行）', [item.table_name, item.row_count]),
  })),
])
const hasRowPreview = computed(() => previewTables.value.length > 0 || rowsData.value.total > 0)

const rowStateOptions = [
  { value: 'all', label: t('全部变更') },
  { value: 'insert', label: t('新增') },
  { value: 'update', label: t('修改') },
  { value: 'delete', label: t('删除') },
]

const rowOperationLabels = {
  insert: t('新增'), update: t('修改'), delete: t('删除'), write: t('本批写入'), unknown: t('变更类型未记录'),
}

function previewValue(data, key) {
  if (!data || !Object.hasOwn(data, key)) return t('未记录')
  const value = data[key]
  if (value === null) return t('空值')
  if (value === '') return t('空字符串')
  return typeof value === 'object' ? JSON.stringify(value) : String(value)
}

function previewTransition(record, key) {
  const operation = record.operation
  const hasBefore = Object.hasOwn(record.before_data ?? {}, key)
  const hasAfter = Object.hasOwn((operation ? record.after_data : record.row_data) ?? {}, key)
  if (!hasBefore && !hasAfter) return '—'
  const before = operation === 'insert' ? t('无') : previewValue(record.before_data, key)
  const after = operation === 'delete' ? t('无') : previewValue(operation ? record.after_data : record.row_data, key)
  if (!operation || operation === 'write' || operation === 'unknown') return after
  if (operation === 'update' && record.before_data && record.after_data
    && Object.hasOwn(record.before_data, key) && Object.hasOwn(record.after_data, key)
    && JSON.stringify(record.before_data[key]) === JSON.stringify(record.after_data[key])) return after
  return `${before} → ${after}`
}

const rowColumns = computed(() => [
  { title: t('变更类型'), key: '_operation', width: 112, customRender: ({ record }) => rowOperationLabels[record.operation] || rowOperationLabels.unknown },
  ...(!rowsTable.value && previewTables.value.length > 1
    ? [{ title: t('表名'), key: '_table', dataIndex: 'table_name', ellipsis: true }]
    : []),
  // ant-design-vue 4 使用 customRender 渲染单元格；render 字段会被忽略导致整列空白
  ...(rowsData.value.columns || []).map(key => ({
    title: key,
    key,
    dataIndex: key,
    ellipsis: true,
    customRender: ({ record }) => previewTransition(record, key),
  })),
])

async function loadRows() {
  // 仅在「变更数据预览」面板展开时加载，避免打开弹框就请求大表数据
  if (!isBatch.value || !isPreviewPanelOpen.value) return
  const requestId = ++rowsRequestId
  rowsLoading.value = true
  rowsError.value = ''
  try {
    const response = unwrap(await api.dataAccess.getChangeRows(changeId.value, props.projectId, {
      page: rowsPage.value,
      page_size: rowsPageSize.value,
      table_name: rowsTable.value || undefined,
      operation: rowsState.value === 'all' ? undefined : rowsState.value,
    }))
    if (requestId !== rowsRequestId) return
    previewTables.value = Array.isArray(response?.tables) ? response.tables : []
    rowsData.value = {
      items: Array.isArray(response?.items) ? response.items : [],
      columns: Array.isArray(response?.columns) ? response.columns : [],
      total: Number(response?.total || 0),
    }
  } catch (err) {
    if (requestId !== rowsRequestId) return
    rowsError.value = resolveErrorMessage(err, t('变更数据读取失败'))
    rowsData.value = { items: [], columns: [], total: 0 }
  } finally {
    if (requestId === rowsRequestId) rowsLoading.value = false
  }
}

function handleRowsTableChange(pagination) {
  rowsPage.value = Number(pagination?.current || 1)
  rowsPageSize.value = Number(pagination?.pageSize || 50)
  void loadRows()
}

watch([rowsTable, rowsState], () => {
  if (!isBatch.value || !isPreviewPanelOpen.value) return
  rowsPage.value = 1
  void loadRows()
})

watch(isPreviewPanelOpen, opened => {
  if (opened) void loadRows()
})

watch([() => props.open, () => props.change?.id, () => props.projectId], () => {
  rowsRequestId += 1
  detailCollapseKeys.value = []
  rowsLoading.value = false
  rowsError.value = ''
  rowsData.value = { items: [], columns: [], total: 0 }
  rowsPage.value = 1
  rowsTable.value = ''
  rowsState.value = 'all'
  previewTables.value = []
}, { flush: 'sync' })

function extractTableNames(payload = {}) {
  const names = []
  const push = value => {
    const text = String(value ?? '').trim()
    if (text && !names.includes(text)) names.push(text)
  }
  for (const item of payload.tables || []) {
    if (typeof item === 'string') push(item)
    else push(item?.table_name || item?.table)
  }
  for (const item of payload.table_names || []) push(item)
  if (payload.table_name) push(payload.table_name)
  if (payload.table_row_counts && typeof payload.table_row_counts === 'object') {
    for (const key of Object.keys(payload.table_row_counts)) push(key)
  }
  return names
}

const columnFieldLabels = {
  name: '字段名',
  column_name: t('字段名'),
  field_name: t('字段名'),
  type: '类型',
  data_type: '类型',
  nullable: t('允许为空'),
  default: '默认值',
  default_value: t('默认值'),
  comment: t('说明'),
  length: t('长度'),
  precision: t('精度'),
  scale: t('小数位'),
  primary_key: t('主键'),
  table_name: t('表名'),
  columns: '包含字段',
  physical_id: t('物理标识'),
}

function displayCellValue(value) {
  if (value === null || value === undefined || value === '') return t('（空）')
  if (typeof value === 'boolean') return value ? t('是') : t('否')
  if (typeof value === 'object') {
    try {
      const text = JSON.stringify(value)
      return text.length > 120 ? text.slice(0, 117) + '…' : text
    } catch {
      return String(value)
    }
  }
  return String(value)
}

const comparisonMode = computed(() => {
  const type = String(detailChange.value.change_type || '')
  if (['column_added', 'table_added'].includes(type)) return 'added'
  if (['column_removed', 'table_removed'].includes(type)) return 'removed'
  return 'diff'
})

const beforeAfterRows = computed(() => {
  if (isBatch.value) return []
  const before = detailChange.value.before_value ?? detailChange.value.old_value ?? impact.value.before
  const after = detailChange.value.after_value ?? detailChange.value.new_value ?? impact.value.after
  const beforeObj = before && typeof before === 'object' && !Array.isArray(before) ? before : {}
  const afterObj = after && typeof after === 'object' && !Array.isArray(after) ? after : {}
  const keys = Array.from(new Set([...Object.keys(beforeObj), ...Object.keys(afterObj)]))
  if (!keys.length) return []
  const orderedKeys = [
    'name', 'column_name', 'field_name', 'type', 'data_type', 'nullable', 'default', 'default_value', 'comment', 'length', 'precision', 'scale', 'primary_key',
  ]
  const ordered = isDataEvent.value
    ? keys
    : [
        ...orderedKeys.filter(key => keys.includes(key)),
        ...keys.filter(key => !orderedKeys.includes(key)),
      ]
  return ordered.slice(0, 30).map(key => {
    const beforeValue = beforeObj[key]
    const afterValue = afterObj[key]
    return {
      label: columnFieldLabels[key] || key,
      before: displayCellValue(beforeValue),
      after: displayCellValue(afterValue),
      changed: JSON.stringify(beforeValue ?? null) !== JSON.stringify(afterValue ?? null),
      empty: (beforeValue === null || beforeValue === undefined || beforeValue === '')
        && (afterValue === null || afterValue === undefined || afterValue === ''),
    }
  }).filter(row => !row.empty)
})

const impactItemActionLabels = {
  needs_review: t('需要复核'),
  candidate: t('可作为候选'),
  none: t('无需处理'),
  unresolved: t('待重新确认'),
  revalidate: t('需要重新验证'),
  revalidate_data: t('数据需重新验证'),
  block: t('被阻断'),
  stale: t('已过期'),
  blocked: t('已阻断'),
  retire: t('需要停用'),
  pause_and_review: t('建议暂停并复核'),
  pause: t('建议暂停'),
  recheck: t('需要复查'),
}

const impactFactDefs = [
  { key: 'ontology_entities', label: t('本体对象'), nameKeys: ['entity_key', 'key', 'name', 'id'] },
  { key: 'ontology_attributes', label: t('本体属性'), nameKeys: ['attr_key', 'key', 'name', 'id'] },
  { key: 'ontology_relationships', label: t('本体关系'), nameKeys: ['relationship_key', 'key', 'name', 'id'] },
  { key: 'mappings', label: t('字段映射'), nameKeys: ['mapping_key', 'key', 'name', 'id'] },
  { key: 'rule_versions', label: t('映射规则版本'), nameKeys: ['mapping_definition_id', 'key', 'name', 'id'] },
  { key: 'release_candidates', label: t('发布候选'), nameKeys: ['candidate_id', 'key', 'name', 'id'] },
  { key: 'modeling_scope', label: t('建模范围'), nameKeys: ['resource_key', 'key', 'name', 'id'] },
  { key: 'sync_tasks', label: t('同步任务'), nameKeys: ['key', 'name', 'id'] },
  { key: 'questions_and_quality', label: t('质量发现'), nameKeys: ['finding_id', 'key', 'name', 'id'] },
]

const impactFacts = computed(() => {
  const payload = impact.value || {}
  const facts = []
  for (const def of impactFactDefs) {
    const list = Array.isArray(payload[def.key]) ? payload[def.key] : []
    if (!list.length) continue
    const names = list.slice(0, 4).map(item => {
      if (typeof item === 'string') return item
      if (!item || typeof item !== 'object') return ''
      for (const nameKey of def.nameKeys) {
        if (item[nameKey] !== undefined && item[nameKey] !== null && String(item[nameKey]).trim()) return String(item[nameKey])
      }
      return ''
    }).filter(Boolean)
    const first = list[0] && typeof list[0] === 'object' ? list[0] : {}
    const actionKey = String(first.action || payload[def.key.replace(/s$/, '') + '_action'] || '').toLowerCase()
    facts.push({
      label: def.label,
      count: list.length,
      names,
      more: list.length - names.length,
      action: impactItemActionLabels[actionKey] || (actionKey ? first.action : ''),
    })
  }
  return facts
})

function formatTime(value) {
  if (!value) return '-'
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return String(value)
  const pad = number => String(number).padStart(2, '0')
  return date.getFullYear() + '-' + pad(date.getMonth() + 1) + '-' + pad(date.getDate()) + ' ' + pad(date.getHours()) + ':' + pad(date.getMinutes())
}

function blockedItemText(item) {
  if (typeof item === 'string') return item
  if (item && typeof item === 'object') {
    return item.reason || item.message || item.description || item.action || ''
  }
  return ''
}

function staleItemText(item) {
  if (typeof item === 'string') return item
  if (item && typeof item === 'object') {
    const id = item.id || item.candidate_id || ''
    const reason = item.reason || ''
    return (id ? t('发布候选 {0}', [id]) : t('发布候选')) + '（' + (item.status || t('已过期')) + (reason ? '：' + reason : '') + '）'
  }
  return String(item || '')
}

// ===== 原有交互逻辑 =====

function unwrap(response) {
  return response?.data || response || {}
}

function resolveErrorMessage(err, fallback) {
  const body = err?.response?.data || {}
  const detail = body?.detail
  if (typeof detail === 'string' && detail.trim()) return detail
  if (detail && typeof detail === 'object') {
    if (typeof detail.message === 'string' && detail.message.trim()) return detail.message
    if (typeof detail.code === 'string' && detail.code.trim()) return detail.code
  }
  if (typeof body?.message === 'string' && body.message.trim()) return body.message
  if (typeof err?.message === 'string' && err.message.trim()) return err.message
  return fallback
}

function setDetail(response) {
  const body = unwrap(response)
  if (body?.change) {
    detail.value = { ...(detail.value || {}), ...body, change: body.change }
  } else if (body && typeof body === 'object') {
    detail.value = { ...(detail.value || {}), change: body }
  }
  return body
}

async function loadDetail() {
  const id = props.change?.id
  if (!props.open || !id) {
    detail.value = props.change ? { change: props.change } : null
    return
  }
  loading.value = true
  error.value = ''
  detail.value = { change: props.change }
  try {
    setDetail(await api.dataAccess.getChange(id, props.projectId))
  } catch (err) {
    error.value = resolveErrorMessage(err, t('变更详情加载失败'))
  } finally {
    loading.value = false
  }
}

async function runAction(name, operation) {
  if (!changeId.value || (isDataChange.value && !isBatch.value)) return
  actionLoading.value = name
  error.value = ''
  try {
    setDetail(await operation())
    emit('changed', detail.value)
  } catch (err) {
    error.value = resolveErrorMessage(err, t('变更操作失败'))
  } finally {
    actionLoading.value = ''
  }
}

async function previewImpact() {
  await runAction('impact', () => api.dataAccess.previewSourceChangeImpact(changeId.value, props.projectId))
  if (!error.value) message.success(t('影响分析完成，已刷新影响范围'))
}

async function approve() {
  if (isBatch.value) {
    await runAction('approve', () => api.dataAccess.approveSourceChange(
      changeId.value,
      props.projectId,
      undefined,
      '用户在本体工作台确认数据变更批次',
    ))
    return
  }
  if (!detailChange.value.snapshot_after_id) return
  await runAction('approve', () => api.dataAccess.approveSourceChange(
    changeId.value,
    props.projectId,
    detailChange.value.snapshot_after_id,
    '用户在本体工作台确认数据来源变更提案',
  ))
}

async function apply() {
  if (!detailChange.value.snapshot_after_id) return
  await runAction('apply', () => api.dataAccess.applySourceChange(
    changeId.value,
    props.projectId,
    detailChange.value.snapshot_after_id,
  ))
}

async function reject() {
  await runAction('reject', () => api.dataAccess.rejectSourceChange(
    changeId.value,
    props.projectId,
    '用户在本体工作台拒绝数据来源变更提案',
  ))
}

async function ignore() {
  await runAction('ignore', () => api.dataAccess.handleChange(
    changeId.value,
    props.projectId,
    'ignore',
  ))
}

async function reopen() {
  await runAction('reopen', () => api.dataAccess.handleChange(
    changeId.value,
    props.projectId,
    'reopen',
  ))
}

async function openRenameBinding() {
  const reviewIds = new Set(props.renameReviewIds)
  if (!props.open || !props.change?.id || !reviewIds.size) return
  const requestId = ++renameRequestId
  renameCandidatesLoading.value = true
  renameError.value = ''
  renameCandidates.value = []
  renameCandidateId.value = null
  renameBindingReason.value = ''
  renameBindingOpen.value = true
  try {
    const response = unwrap(await api.dataAccess.getSourceChangeRenameCandidates(props.change.id, props.projectId))
    if (requestId !== renameRequestId) return
    renameCandidates.value = (Array.isArray(response?.candidates) ? response.candidates : [])
      .filter(candidate => reviewIds.has(String(candidate.id)))
    if (renameCandidates.value.length === 1) renameCandidateId.value = renameCandidates.value[0].id
  } catch (err) {
    if (requestId !== renameRequestId) return
    renameError.value = resolveErrorMessage(err, t('加载字段重命名候选失败'))
  } finally {
    if (requestId === renameRequestId) renameCandidatesLoading.value = false
  }
}

function closeRenameBinding() {
  renameRequestId += 1
  renameCandidatesLoading.value = false
  renameBindingOpen.value = false
}

async function submitRenameBinding() {
  if (!renameBindingOpen.value || !renamePair.value || !canBindExplicitRename.value || operationBusy.value) return
  const requestId = renameRequestId
  actionLoading.value = 'rename-binding'
  renameError.value = ''
  try {
    const response = await api.dataAccess.bindSourceChangeRename(
      changeId.value,
      props.projectId,
      renameCandidateId.value,
      renameBindingReason.value,
    )
    if (requestId !== renameRequestId) {
      emit('changed')
      return
    }
    setDetail(response)
    closeRenameBinding()
    emit('changed', detail.value)
  } catch (err) {
    if (requestId === renameRequestId) renameError.value = resolveErrorMessage(err, t('确认字段重命名失败'))
  } finally {
    actionLoading.value = ''
  }
}

async function createSync() {
  if (!changeId.value || (isDataChange.value && !isBatch.value)) return
  syncLoading.value = true
  error.value = ''
  try {
    const response = unwrap(await api.dataAccess.createSourceChangeSync(changeId.value, props.projectId))
    detail.value = { ...(detail.value || {}), sync: response }
    await loadDetail()
    emit('changed', detail.value)
  } catch (err) {
    error.value = resolveErrorMessage(err, t('增量同步批次创建失败'))
  } finally {
    syncLoading.value = false
  }
}

function pretty(value) {
  if (value === null || value === undefined || value === '') return '-'
  if (typeof value === 'string') return value
  try {
    return JSON.stringify(value, null, 2)
  } catch {
    return String(value)
  }
}

async function handleDrawerOpen(opened) {
  if (!opened) return
  const id = props.change?.id
  await loadDetail()
  if (id === props.change?.id && !error.value && canBindExplicitRename.value) void openRenameBinding()
}

function renameCandidateLabel(candidate) {
  const existing = candidate.old_value || candidate.new_value || {}
  return [candidate.column_name, existing.data_type || existing.type, existing.comment].filter(Boolean).join(' · ')
}

function close() {
  emit('update:open', false)
}

watch([() => props.open, () => props.change?.id, () => props.projectId], closeRenameBinding, { flush: 'sync' })

watch(() => props.change, () => {
  if (props.open) void loadDetail()
})
</script>

<template>
  <a-drawer
    :open="open"
    width="min(760px, 94vw)"
    :title="$t('数据来源变更提案')"
    @close="close"
    @after-open-change="handleDrawerOpen"
  >
    <a-alert v-if="error" type="error" show-icon :message="error" />
    <a-spin :spinning="loading">
      <div class="source-change-detail">
        <header>
          <div class="detail-title">
            <strong>{{ headline }}</strong>
            <span class="detail-subtitle">{{ sourcePath }}</span>
          </div>
          <a-tag :color="policyBlocked || (isBatch && approvalStatus === 'rejected') ? 'error' : ((isBatch && approvalStatus === 'approved') || ['applied'].includes(status) ? 'success' : 'warning')">
            {{ displayStatusLabel }}
          </a-tag>
        </header>

        <a-alert
          v-if="policyBlocked"
          type="error"
          show-icon
          :message="$t('该变更被项目策略阻断')"
          :description="blockedSummary"
        />
        <a-alert
          v-else-if="staleItems.length"
          type="warning"
          show-icon
          :message="$t('下游发布候选已过期')"
          :description="$t('有 \u007b0\u007d 个发布候选引用的数据版本已过期，需要重新生成发布输入后才能发布。', [staleItems.length])"
        />

        <section v-if="!isBatch || batchFacts.length">
          <h3>{{ isBatch ? $t('批次摘要') : $t('变更内容') }}</h3>
          <p v-if="detailChange.change_type === 'pk_changed'" class="muted">{{ $t('请核对主键字段及其顺序，并检查对象身份规则和关联。') }}</p>
          <dl v-if="isBatch" class="batch-fact-list">
            <div v-for="fact in batchFacts" :key="fact.label" class="batch-fact">
              <dt>{{ fact.label }}</dt>
              <dd>{{ fact.value }}</dd>
            </div>
          </dl>

          <div v-else-if="beforeAfterRows.length" class="before-after-table" :class="{ 'single-value': comparisonMode !== 'diff' }">
            <div class="before-after-head">
              <span>{{ $t('项目') }}</span>
              <span v-if="comparisonMode !== 'added'">{{ $t('变更前') }}</span>
              <span v-if="comparisonMode !== 'removed'">{{ $t('变更后') }}</span>
            </div>
            <div
              v-for="row in beforeAfterRows"
              :key="row.label"
              class="before-after-row"
              :class="{ 'before-after-row--changed': row.changed }"
            >
              <span class="before-after-label">{{ row.label }}</span>
              <span v-if="comparisonMode !== 'added'" class="before-after-value">{{ row.before }}</span>
              <span v-if="comparisonMode !== 'removed'" class="before-after-value">{{ row.after }}</span>
            </div>
          </div>
          <p v-else-if="!isBatch" class="muted">{{ $t('系统没有保留这次变更前后的结构快照，可以点击下方「技术信息」查看原始记录。') }}</p>
        </section>

        <a-collapse
          v-if="isBatch"
          v-model:active-key="detailCollapseKeys"
          ghost
          class="batch-detail-collapse"
        >
          <a-collapse-panel key="batch-preview" :header="$t('变更数据预览')">
            <p v-if="hasRowPreview && detailChange.origin === 'sql_dataset'" class="row-preview-note">
              {{ $t('此批次记录了数据集写入后的值，旧值未保存。') }}
            </p>
            <div v-if="hasRowPreview && !rowsError && (previewTables.length > 1 || detailChange.origin !== 'sql_dataset')" class="row-preview-toolbar">
              <a-select
                v-model:value="rowsTable"
                :options="rowTableOptions"
                show-search
                :filter-option="(input, option) => String(option?.label || '').toLowerCase().includes(String(input || '').toLowerCase())"
                :placeholder="$t('全部表')"
                class="row-preview-table-select"
              />
              <a-select v-model:value="rowsState" :options="rowStateOptions" class="row-preview-state-select" />
            </div>
            <p v-if="rowsLoading" class="row-preview-note" role="status">{{ $t('正在读取变更数据…') }}</p>
            <a-alert v-else-if="rowsError" type="warning" show-icon :message="rowsError">
              <template #action><a-button size="small" @click="loadRows">{{ $t('重试') }}</a-button></template>
            </a-alert>
            <div v-else-if="rowsData.total > 0" class="row-preview-table-wrap">
              <a-table
                size="small"
                :columns="rowColumns"
                :data-source="rowsData.items"
                row-key="row_key"
                :scroll="{ x: 'max-content' }"
                :pagination="{
                  current: rowsPage,
                  pageSize: rowsPageSize,
                  total: rowsData.total,
                  showSizeChanger: true,
                  pageSizeOptions: ['20', '50', '100'],
                  showTotal: total => $t('共 \u007b0\u007d 行', [total]),
                }"
                @change="handleRowsTableChange"
              />
            </div>
            <p v-else-if="hasRowPreview" class="row-preview-note">{{ $t('当前筛选条件下没有数据行。') }}</p>
            <div v-else class="row-preview-note">
              <p>{{ $t('此批次暂无可预览的行明细。') }}</p>
              <ul v-if="tableRowBreakdown.length" class="batch-table-counts">
                <li v-for="item in tableRowBreakdown" :key="item.table_name">
                  <span>{{ item.table_name }}</span>
                  <span>{{ $t('{0} 行', [item.row_count]) }}</span>
                </li>
              </ul>
            </div>
          </a-collapse-panel>
        </a-collapse>

        <section v-if="impactFacts.length || impactStatusKey === 'blocking'">
          <div class="impact-heading">
            <h3>{{ $t('本次变更影响') }}</h3>
            <a-button v-if="actions.analyze" type="link" size="small" :loading="actionLoading === 'impact'" :disabled="operationBusy" @click="previewImpact">
              {{ hasImpactResult ? $t('重新分析') : $t('分析影响') }}
            </a-button>
          </div>
          <p v-if="impactStatusKey === 'blocking'" class="impact-note impact-note--danger">
            {{ impactStatusDescription('blocking') }}
          </p>
          <div v-for="fact in impactFacts" :key="fact.label" class="impact-fact-row">
            <span class="impact-fact-label">{{ fact.label }}</span>
            <strong>{{ $t('{0} 个', [fact.count]) }}</strong>
            <span class="impact-fact-names">{{ fact.names.join('、') }}{{ fact.more ? $t('等 {0} 个', [fact.count]) : '' }}</span>
            <em v-if="fact.action" class="impact-fact-action">{{ fact.action }}</em>
          </div>
        </section>

        <section v-if="renameBinding">
          <h3>{{ $t('已确认的字段重命名') }}</h3>
          <div class="rename-binding-card">
            <div class="rename-binding-line">
              <code>{{ renameBinding.old_column_name || '-' }}</code>
              <span class="rename-arrow">→</span>
              <code>{{ renameBinding.new_column_name || '-' }}</code>
            </div>
            <span v-if="renameBinding.confirmation_reason" class="rename-reason">{{ renameBinding.confirmation_reason }}</span>
            <span v-if="renameBinding.bound_at" class="rename-time">{{ formatTime(renameBinding.bound_at) }}</span>
          </div>
        </section>

        <section v-if="!policyBlocked && blockedItems.length">
          <h3>{{ $t('阻断原因') }}</h3>
          <ul>
            <li v-for="(item, index) in blockedItems" :key="index">{{ blockedItemText(item) || pretty(item) }}</li>
          </ul>
        </section>

        <section v-if="staleItems.length">
          <h3>{{ $t('过期发布候选') }}</h3>
          <ul>
            <li v-for="(item, index) in staleItems" :key="item.id || item.candidate_id || index">{{ staleItemText(item) }}</li>
          </ul>
        </section>

        <a-collapse ghost class="tech-collapse">
          <a-collapse-panel key="tech" :header="$t('技术信息（供排查使用）')">
            <dl class="tech-grid">
              <div><dt>{{ $t('结构版本') }}</dt><dd>{{ detailChange.snapshot_before_id || '-' }} → {{ detailChange.snapshot_after_id || '-' }}</dd></div>
              <div><dt>{{ $t('数据版本') }}</dt><dd>{{ detailChange.data_revision_id || detailChange.revision_after_id || '-' }}</dd></div>
              <div><dt>{{ $t('策略版本') }}</dt><dd>{{ detailChange.policy_revision || decision.policy_revision || '-' }}</dd></div>
              <div><dt>{{ $t('批次编号') }}</dt><dd>{{ detailChange.batch_id || '-' }}</dd></div>
              <div><dt>{{ $t('发现时间') }}</dt><dd>{{ formatTime(detailChange.detected_at) }}</dd></div>
            </dl>
            <p v-if="!isDataChange" class="muted">{{ $t('风险等级') }}：{{ riskLevelLabel(detailChange.risk_level) }} · {{ $t('兼容性') }}：{{ compatibilityLabel(compatibilityKey) }}（{{ compatibilityDescription(compatibilityKey) }}）</p>
            <pre>{{ pretty({ change: detailChange, impact, decision }) }}</pre>
          </a-collapse-panel>
        </a-collapse>

        <a-modal
          :open="renameBindingOpen"
          :title="$t('核对字段是否改名')"
          :mask-closable="false"
          :closable="!renameSubmitting"
          :keyboard="!renameSubmitting"
          @cancel="closeRenameBinding"
        >
          <div class="rename-binding-form">
            <p>{{ $t('只有在同一列数据只是换了名字时，才使用此操作。平台可能把一次改名记录成「移除旧字段」和「新增字段」两条变更。') }}</p>
            <div class="rename-binding-current">{{ sourcePath }}</div>
            <p v-if="renameCandidatesLoading" role="status">{{ $t('正在查找可配对的字段…') }}</p>
            <a-alert v-if="renameError" type="error" show-icon :message="renameError" />
            <template v-if="!renameCandidatesLoading && renameCandidates.length">
              <a-form layout="vertical">
                <a-form-item :label="currentFieldWasAdded ? $t('选择原字段') : $t('选择改名后的字段')" required>
                  <a-select v-model:value="renameCandidateId" :disabled="renameSubmitting" :placeholder="$t('请选择字段')">
                    <a-select-option v-for="candidate in renameCandidates" :key="candidate.id" :value="candidate.id">{{ renameCandidateLabel(candidate) }}</a-select-option>
                  </a-select>
                </a-form-item>
                <template v-if="renamePair">
                  <div class="rename-binding-card rename-binding-line">
                    <span>{{ $t('原字段') }} <code>{{ renamePair.old }}</code></span>
                    <span aria-hidden="true">→</span>
                    <span>{{ $t('新字段') }} <code>{{ renamePair.next }}</code></span>
                  </div>
                  <p class="rename-effect">{{ $t('确认后，两条变更会合并为一条字段改名提案。此操作只记录改名关系，后续仍需在提案中单独应用。') }}</p>
                  <a-form-item :label="$t('确认说明')">
                    <a-textarea v-model:value="renameBindingReason" :disabled="renameSubmitting" :rows="2" :maxlength="1000" :placeholder="$t('可选，记录您确认这次重命名的依据')" />
                  </a-form-item>
                </template>
              </a-form>
            </template>
            <p v-else-if="!renameCandidatesLoading && !renameError" class="rename-empty">
              {{ currentFieldWasAdded
                ? $t('同一张表在本次变更中没有可配对的旧字段。如果确实是新增字段，关闭后按新增字段处理即可。')
                : $t('同一张表在本次变更中没有可配对的新字段。如果确实是移除字段，关闭后按移除字段处理即可。') }}
            </p>
          </div>
          <template #footer>
            <a-button :disabled="renameSubmitting" @click="closeRenameBinding">
              {{ renameCandidates.length ? $t('取消') : $t('关闭') }}
            </a-button>
            <a-button v-if="renameCandidates.length" type="primary" :loading="renameSubmitting" :disabled="!renamePair || operationBusy" @click="submitRenameBinding">
              {{ $t('确认这两个字段是同一列') }}
            </a-button>
          </template>
        </a-modal>
      </div>
    </a-spin>
    <template v-if="operationHint || actions.primary || actions.more.length" #footer>
      <div class="detail-footer">
        <p v-if="operationHint" class="operation-hint">{{ operationHint }}</p>
        <div v-if="actions.primary || actions.more.length" class="detail-footer-actions">
          <a-dropdown v-if="actions.more.length" :trigger="['click']" :disabled="operationBusy" placement="topRight">
            <a-button>{{ $t('更多操作') }} <DownOutlined /></a-button>
            <template #overlay>
              <a-menu @click="runMoreAction">
                <a-menu-item v-for="key in actions.more" :key="key">{{ moreLabels[key] }}</a-menu-item>
              </a-menu>
            </template>
          </a-dropdown>
          <a-button
            v-if="actions.primary"
            type="primary"
            :disabled="operationBusy"
            :loading="actionLoading === actions.primary || syncLoading"
            @click="runPrimaryAction"
          >{{ primaryLabel }}</a-button>
        </div>
      </div>
    </template>
  </a-drawer>
</template>

<style scoped>
.source-change-detail { min-width: 0; display: grid; gap: 18px; }
.source-change-detail > * { min-width: 0; max-width: 100%; }
.source-change-detail header { display: flex; align-items: center; justify-content: space-between; gap: 8px; flex-wrap: wrap; }
.detail-title { min-width: 0; display: grid; gap: 3px; }
.detail-title strong { color: #0f172a; line-height: 22px; overflow-wrap: anywhere; }
.detail-subtitle { color: #64748b; font-size: 12px; overflow-wrap: anywhere; }

.source-change-detail section h3 {
  margin: 0 0 8px;
  color: #334155;
  font-size: 13px;
  font-weight: 650;
}

.muted { margin: 0; color: #94a3b8; font-size: 12px; line-height: 18px; }

.row-preview-note { margin: 0; color: #475569; font-size: 13px; }
.row-preview-note p { margin: 0 0 8px; }
.source-change-detail .batch-table-counts { list-style: none; padding: 0; }
.batch-table-counts li { display: flex; justify-content: space-between; gap: 12px; padding: 4px 0; overflow-wrap: anywhere; }
.batch-table-counts li + li { border-top: 1px solid #f1f5f9; }
.batch-table-counts li span:last-child { flex-shrink: 0; }
.batch-detail-collapse { border: 1px solid #e2e8f0; border-radius: 8px; background: #fff; }
.batch-detail-collapse :deep(.ant-collapse-header) { font-size: 12px; color: #334155; font-weight: 600; }
.row-preview-toolbar { display: flex; align-items: center; flex-wrap: wrap; gap: 8px; margin-bottom: 10px; }
.row-preview-table-select { width: min(240px, 100%); }
.row-preview-state-select { width: min(130px, 100%); }
.row-preview-table-wrap { min-width: 0; max-width: 100%; overflow: hidden; }

.batch-fact-list {
  display: flex;
  flex-wrap: wrap;
  gap: 6px 18px;
  margin: 0;
  padding: 8px 12px;
  background: #f8fafc;
  border-radius: 6px;
  font-size: 13px;
}
.batch-fact { display: flex; align-items: baseline; gap: 5px; }
.batch-fact dt { color: #64748b; }
.batch-fact dd { margin: 0; color: #0f172a; font-weight: 600; }

.before-after-table {
  overflow: hidden;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
}

.before-after-head,
.before-after-row {
  display: grid;
  grid-template-columns: minmax(90px, .7fr) minmax(0, 1fr) minmax(0, 1fr);
  gap: 8px;
  align-items: start;
  padding: 7px 10px;
}

.single-value .before-after-head,
.single-value .before-after-row { grid-template-columns: minmax(90px, .7fr) minmax(0, 2fr); }

.before-after-head {
  background: #f8fafc;
  color: #64748b;
  font-size: 11px;
  font-weight: 600;
}

.before-after-row { border-top: 1px solid #f1f5f9; }
.before-after-row--changed { background: #fffdf5; }
.before-after-label { color: #475569; font-size: 12px; line-height: 18px; overflow-wrap: anywhere; }
.before-after-value { color: #334155; font-size: 12px; line-height: 18px; word-break: break-word; overflow-wrap: anywhere; }
.before-after-row--changed .before-after-value { color: #b45309; }

.impact-note {
  margin: 0 0 10px;
  padding: 8px 10px;
  border-radius: 6px;
  font-size: 12px;
  line-height: 18px;
}

.impact-note--danger { background: #fef2f2; color: #991b1b; }

.impact-fact-row {
  min-width: 0;
  display: flex;
  align-items: baseline;
  flex-wrap: wrap;
  gap: 6px 10px;
  padding: 7px 0;
  border-bottom: 1px solid #f1f5f9;
}

.impact-fact-label {
  flex-shrink: 0;
  min-width: 96px;
  color: #64748b;
  font-size: 12px;
}

.impact-fact-row strong { color: #0f172a; font-size: 12px; }
.impact-fact-names { min-width: 0; flex: 1 1 180px; color: #334155; font-size: 12px; line-height: 18px; overflow-wrap: anywhere; }
.impact-fact-action {
  flex-shrink: 0;
  padding: 1px 7px;
  border-radius: 999px;
  background: #f1f5f9;
  color: #475569;
  font-size: 11px;
  font-style: normal;
  line-height: 16px;
}

.rename-binding-card {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px 14px;
  padding: 10px 12px;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  background: #fff;
}

.rename-binding-line { display: inline-flex; align-items: center; gap: 8px; }
.rename-binding-line code {
  padding: 2px 8px;
  border-radius: 4px;
  background: #f1f5f9;
  color: #0f172a;
  font-size: 12px;
}
.rename-arrow { color: #64748b; }
.rename-reason { color: #475569; font-size: 12px; }
.rename-time { color: #94a3b8; font-size: 11px; }

.source-change-detail ul { margin: 0; padding-left: 18px; color: #475569; font-size: 12px; line-height: 20px; }

.tech-collapse { border: 1px solid #e2e8f0; border-radius: 8px; background: #fff; }
.tech-collapse :deep(.ant-collapse-header) { font-size: 12px; color: #64748b; }
.tech-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 6px 12px; margin: 0 0 10px; }
.tech-grid div { min-width: 0; display: flex; gap: 8px; }
.tech-grid dt { flex-shrink: 0; color: #94a3b8; font-size: 11px; line-height: 18px; }
.tech-grid dd { min-width: 0; margin: 0; color: #475569; font-size: 11px; line-height: 18px; overflow-wrap: anywhere; }
.source-change-detail pre { max-height: 220px; margin: 0; overflow: auto; padding: 8px; background: #f8fafc; color: #475569; font-size: 11px; white-space: pre-wrap; }

.impact-heading { display: flex; align-items: center; justify-content: space-between; margin-bottom: 8px; }
.source-change-detail .impact-heading h3 { margin: 0; }
.detail-footer { display: flex; align-items: center; gap: 8px 16px; flex-wrap: wrap; }
.operation-hint { flex: 1 1 260px; margin: 0; color: #475569; font-size: 13px; line-height: 20px; }
.detail-footer-actions { display: flex; gap: 8px; flex-wrap: wrap; margin-inline-start: auto; }

.rename-binding-form { display: grid; gap: 12px; margin-top: 14px; }
.rename-binding-form p { margin: 0; color: #475569; }
.rename-binding-current { color: #475569; font-size: 12px; overflow-wrap: anywhere; }
.rename-binding-form .rename-effect { margin: 10px 0 14px; }
.rename-empty { padding: 10px 12px; background: #f8fafc; border-radius: 8px; }

</style>
