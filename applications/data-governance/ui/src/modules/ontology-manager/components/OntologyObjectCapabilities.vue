<script setup>
import { computed, reactive, ref, watch } from 'vue'
import { CodeOutlined, DeleteOutlined, EditOutlined, EyeOutlined, NodeIndexOutlined, PlusOutlined } from '@ant-design/icons-vue'
import { Modal, message } from 'ant-design-vue'
import api from '@/api'
import FunctionCodeVersions from './FunctionCodeVersions.vue'
import OntologyCapabilityEditorModal from './OntologyCapabilityEditorModal.vue'
import OntologyCapabilityFlowModal from './OntologyCapabilityFlowModal.vue'
import { capabilityBindingSummary, capabilityPermissionSummary, summarizeCapabilityEffects, summarizeCapabilityValue } from '../domain/ontologyCapabilityDraft.js'
import { t } from '@/i18n'

const props = defineProps({
  projectId: { type: [Number, String], required: true },
  ontologyId: { type: [Number, String], required: true },
  objectKey: { type: String, required: true },
  rows: { type: Object, default: () => ({ actions: [], functions: [] }) },
  readOnly: { type: Boolean, default: false },
  navigationMode: { type: String, default: 'internal' },
  activeKind: { type: String, default: 'action' },
})
const emit = defineEmits(['changed', 'update:activeKind'])
const internalActiveKind = ref('action')
const selectedKind = computed({
  get: () => props.navigationMode === 'external' ? props.activeKind : internalActiveKind.value,
  set: value => {
    internalActiveKind.value = value
    emit('update:activeKind', value)
  },
})
const actionRows = ref([])
const functionRows = ref([])
const metricRows = ref([])
const loading = ref(false)
const editorOpen = ref(false)
const editorMode = ref('create')
const editorKind = ref('action')
const editorValue = ref({})
const detailOpen = ref(false)
const detailKind = ref('action')
const detailRow = ref(null)
const codeWorkspaceOpen = ref(false)
const codeWorkspaceFunction = ref(null)
const flowOpen = ref(false)
const flowKind = ref('action')
const flowRow = ref(null)
const metricEditorOpen = ref(false)
const metricEditorMode = ref('create')
const metricEditorValue = ref({})
const metricSaving = ref(false)
const metricDetailOpen = ref(false)
const metricDetailRow = ref(null)
const metricForm = reactive({
  name: '',
  description: '',
  expression: '',
  aggregation: 'count',
  dimensions: '',
  filters: '',
  refresh_mode: 'runtime',
  cron_expression: '',
})
const METRIC_AGGREGATIONS = [
  { value: 'count', label: t('计数（对象数量）') },
  { value: 'sum', label: t('求和') },
  { value: 'avg', label: t('平均值') },
  { value: 'min', label: t('最小值') },
  { value: 'max', label: t('最大值') },
  { value: 'custom', label: t('自定义计算（由 Function 实现）') },
]
let capabilityRequestSequence = 0
let displayedCapabilityScope = null

const activeRows = computed(() => {
  if (selectedKind.value === 'metric') return metricRows.value
  return selectedKind.value === 'action' ? actionRows.value : functionRows.value
})
const activeKey = computed(() => selectedKind.value === 'action' ? 'action_key' : selectedKind.value === 'function' ? 'function_key' : 'id')
function responseData(response) { return response?.data?.data ?? response?.data ?? response ?? {} }
function statusLabel(status) { return { draft: t('草稿'), active: t('生效'), deprecated: t('已废弃') }[String(status || '').toLowerCase()] || t('未标记') }
function statusColor(status) { return { draft: 'gold', active: 'green', deprecated: 'default' }[String(status || '').toLowerCase()] || 'blue' }
function riskLabel(risk) { return { low: t('低风险'), medium: t('中风险'), high: t('高风险'), critical: t('严重') }[String(risk || '').toLowerCase()] || t('未分级') }
function purityLabel(purity) { return { pure: t('纯计算'), context_dependent: t('依赖只读上下文'), external: t('外部计算') }[String(purity || '').toLowerCase()] || t('未标记') }
function anchorStatusLabel(row = {}) {
  const status = String(row.capability_anchor?.anchor_status || '').toLowerCase()
  if (status === 'verified') return t('发布依据已验证')
  if (status === 'anchored') return t('发布依据已关联')
  if (status === 'incomplete') return t('发布依据待补齐')
  return t('尚未建立发布依据')
}
function anchorStatusColor(row = {}) {
  const status = String(row.capability_anchor?.anchor_status || '').toLowerCase()
  return status === 'verified' ? 'green' : status === 'anchored' ? 'blue' : 'gold'
}

function capabilityRequestScope() {
  return {
    projectId: Number(props.projectId || 0),
    ontologyId: Number(props.ontologyId || 0),
    objectKey: String(props.objectKey || '').trim(),
  }
}

function capabilityRequestScopeKey(scope = capabilityRequestScope()) {
  return `${scope.projectId}:${scope.ontologyId}:${scope.objectKey}`
}

function isCapabilityRequestCurrent(scope, requestSequence) {
  return requestSequence === capabilityRequestSequence
    && capabilityRequestScopeKey(scope) === capabilityRequestScopeKey()
}

async function loadCapabilities() {
  const scope = capabilityRequestScope()
  const requestSequence = ++capabilityRequestSequence
  const snapshotActions = Array.isArray(props.rows?.actions) ? props.rows.actions : []
  const snapshotFunctions = Array.isArray(props.rows?.functions) ? props.rows.functions : []
  if (!isCapabilityRequestCurrent(scope, requestSequence)) return
  actionRows.value = [...snapshotActions]; functionRows.value = [...snapshotFunctions]
  displayedCapabilityScope = { ...scope }
  if (props.readOnly || !scope.projectId || !scope.ontologyId || !scope.objectKey) {
    loading.value = false
    return
  }
  loading.value = true
  try {
    const [actions, functions, metrics] = await Promise.all([
      api.ontology.listActions(scope.projectId, scope.ontologyId, scope.objectKey),
      api.ontology.listFunctions(scope.projectId, scope.ontologyId, scope.objectKey),
      api.analyticsSemantics.list({ project_id: scope.projectId, asset_type: 'metric' }).catch(() => ({ items: [] })),
    ])
    if (!isCapabilityRequestCurrent(scope, requestSequence)) return
    const actionData = responseData(actions); const functionData = responseData(functions)
    actionRows.value = Array.isArray(actionData?.items) ? actionData.items : (Array.isArray(actionData) ? actionData : [])
    functionRows.value = Array.isArray(functionData?.items) ? functionData.items : (Array.isArray(functionData) ? functionData : [])
    const metricPayload = metrics?.data?.data ?? metrics?.data ?? metrics ?? {}
    const metricItems = Array.isArray(metricPayload?.items) ? metricPayload.items : (Array.isArray(metricPayload) ? metricPayload : [])
    metricRows.value = metricItems.filter(item => metricBoundToObject(item, scope.objectKey))
    displayedCapabilityScope = { ...scope }
  } catch (error) {
    if (!isCapabilityRequestCurrent(scope, requestSequence)) return
    actionRows.value = snapshotActions; functionRows.value = snapshotFunctions
    metricRows.value = []
    displayedCapabilityScope = { ...scope }
    if (error?.response?.status !== 404) message.error(error?.response?.data?.detail || error?.message || t('业务能力读取失败'))
  } finally {
    if (isCapabilityRequestCurrent(scope, requestSequence)) loading.value = false
  }
}
function openCreate(kind) { if (!props.readOnly) { editorKind.value = kind; editorMode.value = 'create'; editorValue.value = {}; editorOpen.value = true } }
function openEdit(kind, row) { if (!props.readOnly) { editorKind.value = kind; editorMode.value = 'edit'; editorValue.value = row || {}; editorOpen.value = true } }
function openDetail(kind, row) { detailKind.value = kind; detailRow.value = row; detailOpen.value = true }
function openFunctionCode(row) { codeWorkspaceFunction.value = row; codeWorkspaceOpen.value = true }
function openFlow(kind, row) { flowKind.value = kind; flowRow.value = row || {}; flowOpen.value = true }
function openCodeAfterSave(row) {
  codeWorkspaceFunction.value = row || null
  codeWorkspaceOpen.value = true
}
async function handleSaved() { await loadCapabilities(); emit('changed') }

// ========== 指标卡片（问数语义 metric 资产） ==========

function splitMetricList(value = '') {
  return String(value || '')
    .split(/[,，、;；\n]/)
    .map(item => item.trim())
    .filter(Boolean)
}

function metricBoundToObject(item = {}, objectKey = '') {
  const refs = Array.isArray(item.ontology_refs || item.ontologyRefs) ? (item.ontology_refs || item.ontologyRefs) : []
  if (!refs.length) return false
  return refs.some(ref => {
    if (typeof ref === 'string') return ref === objectKey
    const target = String(ref?.target_key || ref?.entity_key || ref?.class_name || '').trim()
    return target === objectKey
  })
}

function metricAggregationLabel(asset = {}) {
  const aggregation = asset.metadata?.metric?.aggregation || asset.metadata_json?.metric?.aggregation || ''
  return METRIC_AGGREGATIONS.find(item => item.value === aggregation)?.label || t('未指定统计方式')
}

function metricFreshnessLabel(asset = {}) {
  const freshness = asset.metadata?.freshness || asset.metadata_json?.freshness || {}
  if (freshness.mode === 'scheduled') {
    return freshness.cron_expression ? t('定期更新 {0}', [freshness.cron_expression]) : t('定期更新')
  }
  return t('实时计算')
}

function metricDimensionCount(asset = {}) {
  const conditions = Array.isArray(asset.conditions) ? asset.conditions : []
  return conditions.filter(item => item?.kind === 'dimension').length
}

function resetMetricForm(asset = {}) {
  const metadata = asset.metadata || asset.metadata_json || {}
  const metric = metadata.metric || {}
  const freshness = metadata.freshness || {}
  const conditions = Array.isArray(asset.conditions) ? asset.conditions : []
  metricForm.name = asset.name || ''
  metricForm.description = asset.description || ''
  metricForm.expression = asset.expression || ''
  metricForm.aggregation = METRIC_AGGREGATIONS.some(item => item.value === metric.aggregation) ? metric.aggregation : 'count'
  metricForm.dimensions = conditions.filter(item => item?.kind === 'dimension').map(item => String(item?.value || '').trim()).filter(Boolean).join('，')
  metricForm.filters = conditions.filter(item => item?.kind === 'filter').map(item => String(item?.value || '').trim()).filter(Boolean).join('，')
  metricForm.refresh_mode = freshness.mode === 'scheduled' ? 'scheduled' : 'runtime'
  metricForm.cron_expression = freshness.cron_expression || ''
}

function openCreateMetric() {
  if (props.readOnly) return
  metricEditorMode.value = 'create'
  metricEditorValue.value = {}
  resetMetricForm({})
  metricEditorOpen.value = true
}

function openEditMetric(row) {
  if (props.readOnly) return
  metricEditorMode.value = 'edit'
  metricEditorValue.value = row || {}
  resetMetricForm(row || {})
  metricEditorOpen.value = true
}

function openMetricDetail(row) {
  metricDetailRow.value = row
  metricDetailOpen.value = true
}

function buildMetricPayload() {
  const name = metricForm.name.trim()
  if (!name) throw new Error(t('请填写指标名称'))
  if (!metricForm.expression.trim()) throw new Error(t('请填写计算口径'))
  const existing = metricEditorValue.value || {}
  const metadata = { ...(existing.metadata || existing.metadata_json || {}) }
  metadata.metric = { aggregation: metricForm.aggregation }
  if (metricForm.refresh_mode === 'scheduled') {
    const cron = metricForm.cron_expression.trim()
    metadata.freshness = { mode: 'scheduled', ...(cron ? { cron_expression: cron } : {}) }
  } else {
    metadata.freshness = { mode: 'runtime' }
  }
  const ontologyRefs = Array.isArray(existing.ontology_refs || existing.ontologyRefs) ? [...(existing.ontology_refs || existing.ontologyRefs)] : []
  const bound = ontologyRefs.some(ref => {
    if (typeof ref === 'string') return ref === props.objectKey
    return String(ref?.target_key || ref?.entity_key || '') === props.objectKey
  })
  if (!bound) ontologyRefs.push({ target_type: 'object', target_key: props.objectKey })
  return {
    project_id: Number(props.projectId || 0),
    asset_type: 'metric',
    name,
    description: metricForm.description.trim(),
    expression: metricForm.expression.trim(),
    conditions: [
      ...splitMetricList(metricForm.dimensions).map(value => ({ kind: 'dimension', value })),
      ...splitMetricList(metricForm.filters).map(value => ({ kind: 'filter', value })),
    ],
    ontology_refs: ontologyRefs,
    field_refs: existing.field_refs || existing.fieldRefs || [],
    question_refs: existing.question_refs || existing.questionRefs || [],
    evidence_refs: existing.evidence_refs || existing.evidenceRefs || [],
    confidence: Number(existing.confidence || 0),
    metadata,
  }
}

async function saveMetric() {
  let payload
  try {
    payload = buildMetricPayload()
  } catch (error) {
    message.warning(error.message)
    return
  }
  metricSaving.value = true
  try {
    if (metricEditorMode.value === 'create') {
      await api.analyticsSemantics.create(payload)
    } else {
      await api.analyticsSemantics.update(metricEditorValue.value.id, payload)
    }
    metricEditorOpen.value = false
    message.success(t('指标卡片已保存'))
    await loadCapabilities()
    emit('changed')
  } catch (error) {
    message.error(error?.response?.data?.detail || error?.response?.data?.message || error?.message || t('指标卡片保存失败'))
  } finally {
    metricSaving.value = false
  }
}

function confirmDeleteMetric(row) {
  if (props.readOnly) return
  Modal.confirm({
    title: t('删除指标卡片'),
    content: t('确定删除「{0}」吗？该指标的问数语义资产也会一并删除。', [row?.name || t('未命名指标')]),
    okType: 'danger',
    async onOk() {
      try {
        await api.analyticsSemantics.delete(row.id, props.projectId)
        message.success(t('指标卡片已删除'))
        await loadCapabilities()
        emit('changed')
      } catch (error) { message.error(error?.response?.data?.detail || error?.message || t('删除失败')); throw error }
    },
  })
}

function confirmDelete(kind, row) {
  if (props.readOnly) return
  const scope = displayedCapabilityScope && { ...displayedCapabilityScope } || capabilityRequestScope()
  const keyField = kind === 'action' ? 'action_key' : 'function_key'; const key = row?.[keyField]
  Modal.confirm({
    title: t('删除 {0}', [kind === 'action' ? 'Action' : 'Function']), content: t('将删除“{0}”的能力声明。', [row?.name_zh || key]), okType: 'danger',
    async onOk() {
      try {
        if (kind === 'action') await api.ontology.deleteAction(scope.projectId, scope.ontologyId, scope.objectKey, key)
        else await api.ontology.deleteFunction(scope.projectId, scope.ontologyId, scope.objectKey, key)
        message.success(t('已删除'))
        if (capabilityRequestScopeKey(scope) === capabilityRequestScopeKey()) await loadCapabilities()
        emit('changed')
      } catch (error) { message.error(error?.response?.data?.detail || error?.message || t('删除失败')); throw error }
    },
  })
}
watch(() => [props.projectId, props.ontologyId, props.objectKey, props.readOnly, props.rows], () => void loadCapabilities(), { deep: true, immediate: true })
</script>

<template>
  <section class="object-capabilities">
    <header class="capabilities-header">
      <a-segmented v-if="navigationMode !== 'external'" v-model:value="selectedKind" :options="[{ label: `Action ${actionRows.length}`, value: 'action' }, { label: `Function ${functionRows.length}`, value: 'function' }, { label: $t('指标 \u007b0\u007d', [metricRows.length]), value: 'metric' }]" />
      <span v-else class="capabilities-header__context">{{ selectedKind === 'metric' ? $t('指标') : selectedKind === 'action' ? 'Action' : 'Function' }}</span>
      <a-button v-if="!readOnly" type="primary" size="small" @click="selectedKind === 'metric' ? openCreateMetric() : openCreate(selectedKind)"><PlusOutlined />{{ selectedKind === 'metric' ? $t('新建指标卡片') : $t('新增') }}</a-button>
    </header>
    <p class="capability-intro">{{ selectedKind === 'metric' ? $t('集合级聚合指标：定义计算口径、维度和刷新方式，跨对象、带筛选的统计口径沉淀在这里。') : selectedKind === 'action' ? $t('会改变业务状态的操作，例如审批、提交或更新记录。') : $t('查询、计算或派生结果，例如金额、评分或汇总信息。') }}</p>
    <a-spin :spinning="loading">
      <div v-if="selectedKind !== 'metric' && activeRows.length" class="capability-list capability-list--bounded">
        <article v-for="row in activeRows" :key="row.id || row[activeKey]" class="capability-item">
          <div class="capability-item__copy">
            <div class="capability-item__title"><strong>{{ row.name_zh || row.name_en || row[activeKey] }}</strong><a-tag :color="statusColor(row.status)">{{ statusLabel(row.status) }}</a-tag></div>
            <code>{{ row[activeKey] }}</code><p v-if="row.description">{{ row.description }}</p>
            <span>{{ selectedKind === 'action' ? riskLabel(row.risk_level) : purityLabel(row.purity) }} · {{ row.execution_binding && Object.keys(row.execution_binding).length ? $t('已配置执行方式') : row.execution_mode === 'sandbox_code' ? $t('平台受限代码') : $t('执行方式待配置') }}</span>
            <a-tag size="small" :color="anchorStatusColor(row)">{{ $t('发布依据状态：\u007b0\u007d', [anchorStatusLabel(row)]) }}</a-tag>
          </div>
          <div class="capability-item__actions">
            <a-tooltip :title="$t('查看执行链路（开始 → 门禁 → 执行 → 副作用 → 审计）')"><a-button size="small" shape="circle" :aria-label="$t('查看业务能力执行链路')" @click="openFlow(selectedKind, row)"><NodeIndexOutlined /></a-button></a-tooltip>
            <a-tooltip :title="$t('查看详情')"><a-button size="small" shape="circle" :aria-label="$t('查看业务能力详情')" @click="openDetail(selectedKind, row)"><EyeOutlined /></a-button></a-tooltip>
            <a-button v-if="selectedKind === 'function'" size="small" :aria-label="$t('打开 Function 代码与版本')" @click="openFunctionCode(row)"><CodeOutlined />{{ $t('代码与版本') }}</a-button>
            <a-tooltip v-if="!readOnly" :title="$t('编辑')"><a-button size="small" shape="circle" :aria-label="$t('编辑业务能力')" @click="openEdit(selectedKind, row)"><EditOutlined /></a-button></a-tooltip>
            <a-tooltip v-if="!readOnly" :title="$t('删除')"><a-button size="small" shape="circle" danger :aria-label="$t('删除业务能力')" @click="confirmDelete(selectedKind, row)"><DeleteOutlined /></a-button></a-tooltip>
          </div>
        </article>
      </div>
      <div v-else-if="selectedKind === 'metric' && metricRows.length" class="capability-list capability-list--bounded">
        <article v-for="row in metricRows" :key="row.id" class="capability-item">
          <div class="capability-item__copy">
            <div class="capability-item__title"><strong>{{ row.name }}</strong><a-tag color="purple">{{ metricAggregationLabel(row) }}</a-tag></div>
            <p v-if="row.expression" class="metric-expression">{{ row.expression }}</p>
            <p v-if="row.description" class="metric-description">{{ row.description }}</p>
            <span>{{ metricFreshnessLabel(row) }}<template v-if="metricDimensionCount(row)"> {{ $t('· \u007b0\u007d 个维度', [metricDimensionCount(row)]) }}</template></span>
          </div>
          <div class="capability-item__actions">
            <a-tooltip :title="$t('查看详情')"><a-button size="small" shape="circle" :aria-label="$t('查看指标卡片详情')" @click="openMetricDetail(row)"><EyeOutlined /></a-button></a-tooltip>
            <a-tooltip v-if="!readOnly" :title="$t('编辑')"><a-button size="small" shape="circle" :aria-label="$t('编辑指标卡片')" @click="openEditMetric(row)"><EditOutlined /></a-button></a-tooltip>
            <a-tooltip v-if="!readOnly" :title="$t('删除')"><a-button size="small" shape="circle" danger :aria-label="$t('删除指标卡片')" @click="confirmDeleteMetric(row)"><DeleteOutlined /></a-button></a-tooltip>
          </div>
        </article>
      </div>
      <a-empty v-else :image="false" :description="selectedKind === 'metric' ? $t('当前对象还没有指标卡片') : $t('当前对象没有 \u007b0\u007d', [selectedKind === 'action' ? 'Action' : 'Function'])" />
    </a-spin>

    <a-drawer v-model:open="detailOpen" :title="$t('\u007b0\u007d 详情', [detailKind === 'action' ? 'Action' : 'Function'])" width="min(640px, 90vw)">
      <div v-if="detailRow" class="capability-detail">
        <div class="detail-heading"><strong>{{ detailRow.name_zh || detailRow.name_en }}</strong><code>{{ detailRow[detailKind === 'action' ? 'action_key' : 'function_key'] }}</code></div>
        <p v-if="detailRow.description">{{ detailRow.description }}</p>
        <div class="detail-actions">
          <a-button size="small" @click="openFlow(detailKind, detailRow)"><NodeIndexOutlined />{{ $t('查看执行链路') }}</a-button>
          <a-button v-if="detailKind === 'function'" size="small" @click="openFunctionCode(detailRow)"><CodeOutlined />{{ $t('代码与版本') }}</a-button>
        </div>
        <dl>
          <div><dt>{{ $t('状态') }}</dt><dd><a-tag :color="statusColor(detailRow.status)">{{ statusLabel(detailRow.status) }}</a-tag></dd></div>
          <div v-if="detailKind === 'action'"><dt>{{ $t('风险等级') }}</dt><dd>{{ riskLabel(detailRow.risk_level) }}</dd></div>
          <div v-else><dt>{{ $t('计算方式') }}</dt><dd>{{ purityLabel(detailRow.purity) }}</dd></div>
          <div><dt>{{ $t('输入') }}</dt><dd>{{ summarizeCapabilityValue(detailRow.input_schema) }}</dd></div>
          <div><dt>{{ detailKind === 'action' ? $t('状态效果') : $t('返回结果') }}</dt><dd>{{ detailKind === 'action' ? summarizeCapabilityEffects(detailRow.effects) : summarizeCapabilityValue(detailRow.output_schema) }}</dd></div>
          <div><dt>{{ $t('权限') }}</dt><dd>{{ capabilityPermissionSummary(detailRow.permission_policy) }}</dd></div>
          <div><dt>{{ $t('执行方式') }}</dt><dd>{{ detailRow.execution_mode === 'sandbox_code' ? $t('平台受限代码') : capabilityBindingSummary(detailRow.execution_binding) }}</dd></div>
          <div><dt>{{ $t('发布依据') }}</dt><dd>{{ $t('\u007b0\u007d · 业务问题 \u007b1\u007d 项 · 作用对象 \u007b2\u007d 项', [anchorStatusLabel(detailRow), detailRow.capability_anchor?.intent_refs?.length || 0, detailRow.capability_anchor?.semantic_refs?.length || 0]) }}</dd></div>
          <div><dt>{{ $t('验证状态') }}</dt><dd>{{ detailRow.capability_anchor?.verification?.status || $t('未验证') }}</dd></div>
          <div><dt>{{ $t('运行反馈') }}</dt><dd>{{ $t('调用 \u007b0\u007d 次 · 成功 \u007b1\u007d 次', [detailRow.runtime_feedback?.invocation_count || 0, detailRow.runtime_feedback?.success_count || 0]) }}</dd></div>
        </dl>
        <a-collapse><a-collapse-panel key="technical" :header="$t('查看完整技术契约')"><pre>{{ JSON.stringify(detailRow, null, 2) }}</pre></a-collapse-panel></a-collapse>
      </div>
    </a-drawer>

    <a-drawer v-model:open="codeWorkspaceOpen" :title="$t('Function 代码与版本')" width="min(1180px, 94vw)" destroy-on-close>
      <FunctionCodeVersions v-if="codeWorkspaceFunction" :project-id="projectId" :ontology-id="ontologyId" :object-key="objectKey" :function="codeWorkspaceFunction" :read-only="readOnly" @changed="handleSaved" @published="handleSaved" @restored="handleSaved" />
    </a-drawer>

    <a-drawer v-model:open="metricDetailOpen" :title="$t('指标卡片详情')" width="min(640px, 90vw)">
      <div v-if="metricDetailRow" class="capability-detail">
        <div class="detail-heading"><strong>{{ metricDetailRow.name }}</strong></div>
        <p v-if="metricDetailRow.description">{{ metricDetailRow.description }}</p>
        <dl>
          <div><dt>{{ $t('统计方式') }}</dt><dd>{{ metricAggregationLabel(metricDetailRow) }}</dd></div>
          <div><dt>{{ $t('刷新方式') }}</dt><dd>{{ metricFreshnessLabel(metricDetailRow) }}</dd></div>
          <div><dt>{{ $t('维度') }}</dt><dd>{{ $t('\u007b0\u007d 个', [metricDimensionCount(metricDetailRow)]) }}</dd></div>
          <div><dt>{{ $t('关联问题') }}</dt><dd>{{ $t('\u007b0\u007d 条', [(metricDetailRow.question_refs || []).length]) }}</dd></div>
        </dl>
        <div class="metric-detail-expression"><dt>{{ $t('计算口径') }}</dt><p>{{ metricDetailRow.expression || $t('未填写') }}</p></div>
        <a-collapse><a-collapse-panel key="technical" :header="$t('查看完整技术契约')"><pre>{{ JSON.stringify(metricDetailRow, null, 2) }}</pre></a-collapse-panel></a-collapse>
      </div>
    </a-drawer>

    <a-modal
      v-model:open="metricEditorOpen"
      :title="metricEditorMode === 'create' ? $t('新建指标卡片') : $t('编辑指标卡片')"
      width="min(640px, 92vw)"
      :confirm-loading="metricSaving"
      :ok-text="$t('保存')"
      :cancel-text="$t('取消')"
      @ok="saveMetric"
    >
      <a-form layout="vertical" class="metric-editor-form">
        <a-form-item :label="$t('指标名称')" required><a-input v-model:value="metricForm.name" :placeholder="$t('例如 45 岁以下教师平均在职年限')" /></a-form-item>
        <a-form-item :label="$t('计算口径')" required>
          <a-textarea v-model:value="metricForm.expression" :rows="3" :placeholder="$t('用业务语言写清怎么算：分子、分母、统计周期和适用对象范围')" />
        </a-form-item>
        <a-form-item :label="$t('业务说明')"><a-textarea v-model:value="metricForm.description" :rows="2" :placeholder="$t('这个指标回答什么问题、给谁看')" /></a-form-item>
        <div class="metric-form-grid">
          <a-form-item :label="$t('统计方式')">
            <a-select v-model:value="metricForm.aggregation" :options="METRIC_AGGREGATIONS" />
          </a-form-item>
          <a-form-item :label="$t('维度（分组统计口径）')">
            <a-input v-model:value="metricForm.dimensions" :placeholder="$t('例如 部门、月份（逗号分隔）')" />
          </a-form-item>
        </div>
        <a-form-item :label="$t('筛选条件')">
          <a-input v-model:value="metricForm.filters" :placeholder="$t('例如 一级期刊发文教师、45 岁以下（逗号分隔）')" />
        </a-form-item>
        <div class="metric-form-grid">
          <a-form-item :label="$t('刷新方式')">
            <a-radio-group v-model:value="metricForm.refresh_mode">
              <a-radio value="runtime">{{ $t('实时计算') }}</a-radio>
              <a-radio value="scheduled">{{ $t('定期更新') }}</a-radio>
            </a-radio-group>
          </a-form-item>
          <a-form-item v-if="metricForm.refresh_mode === 'scheduled'" :label="$t('更新计划（cron）')">
            <a-input v-model:value="metricForm.cron_expression" :placeholder="$t('例如 0 0 * * *（每天零点）')" />
          </a-form-item>
        </div>
        <a-alert type="info" show-icon :message="$t('指标卡片的归属')" :description="$t('保存后该指标会关联当前对象，并在“问数语义”资产目录中沉淀为 metric 类型资产，供图谱检索与问数系统复用。')" />
      </a-form>
    </a-modal>

    <OntologyCapabilityEditorModal v-model:open="editorOpen" :mode="editorMode" :kind="editorKind" :project-id="projectId" :ontology-id="ontologyId" :object-key="objectKey" :initial-value="editorValue" @saved="handleSaved" @request-code="openCodeAfterSave" />
    <OntologyCapabilityFlowModal
      v-model:open="flowOpen"
      :kind="flowKind"
      :capability="flowRow || {}"
      :object-key="objectKey"
      :object-name="rows?.name_zh || rows?.name || ''"
    />
  </section>
</template>

<style scoped>
.object-capabilities { min-width: 0; }.capabilities-header { display: flex; align-items: center; justify-content: space-between; gap: 12px; margin-bottom: 8px; }.capabilities-header__context { color: #344054; font-size: 13px; font-weight: 650; }.capability-intro { margin: 0 0 12px; color: #7a8495; font-size: 11px; }.capability-list { display: grid; gap: 8px; }.capability-item { display: grid; grid-template-columns: minmax(0, 1fr) auto; gap: 12px; padding: 12px; border: 1px solid #e6eaf0; border-radius: 6px; background: #fff; }.capability-item__copy { min-width: 0; display: grid; gap: 4px; }.capability-item__title { display: flex; align-items: center; gap: 8px; min-width: 0; }.capability-item strong { overflow: hidden; color: #1f2937; font-size: 13px; text-overflow: ellipsis; white-space: nowrap; }.capability-item code, .detail-heading code { color: #64748b; font-size: 11px; }.capability-item p { margin: 2px 0 0; color: #667085; font-size: 12px; line-height: 1.5; }.capability-item__copy > span { color: #7a8495; font-size: 11px; }.capability-item__actions { display: inline-flex; align-items: start; gap: 4px; }.capability-detail { display: grid; gap: 14px; }.detail-actions { display: flex; gap: 8px; margin-top: -6px; }.detail-heading { display: grid; gap: 4px; }.detail-heading strong { color: #1f2937; font-size: 16px; }.capability-detail > p { margin: -6px 0 0; color: #667085; line-height: 1.6; }.capability-detail dl { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 10px 18px; margin: 0; }.capability-detail dl div { display: grid; gap: 3px; }.capability-detail dt { color: #7a8495; font-size: 11px; }.capability-detail dd { margin: 0; color: #344054; font-size: 12px; }.capability-detail pre { max-height: 420px; margin: 0; overflow: auto; padding: 10px; background: #f7f8fa; font-size: 11px; line-height: 1.5; }@media (max-width: 680px) { .capability-detail dl { grid-template-columns: 1fr; }.capability-item { grid-template-columns: 1fr; }.capability-item__actions { justify-content: flex-end; } }
.capability-list--bounded { max-height: min(420px, calc(100vh - 410px)); overflow: auto; padding-right: 4px; scrollbar-gutter: stable; }
.object-capabilities { font-size: 14px; }
.object-capabilities .capability-intro,
.object-capabilities .capability-item code,
.object-capabilities .capability-item__copy > span,
.object-capabilities .capability-detail dt { font-size: 12px; }
.object-capabilities .capability-item strong,
.object-capabilities .capability-detail dd { font-size: 14px; }
.metric-expression { overflow-wrap: anywhere; color: #1f2937; }
.metric-description { color: #667085; }
.metric-detail-expression { display: grid; gap: 6px; padding: 10px 12px; border: 1px solid #e6eaf0; border-radius: 6px; background: #fafbfd; }
.metric-detail-expression dt { color: #7a8495; font-size: 11px; }
.metric-detail-expression p { margin: 0; color: #1f2937; font-size: 13px; line-height: 1.6; overflow-wrap: anywhere; }
.metric-form-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 0 16px; }
@media (max-width: 560px) { .metric-form-grid { grid-template-columns: 1fr; } }
</style>
