<script setup>
import { computed, onBeforeUnmount, reactive, ref, watch } from 'vue'
import {
  CheckCircleOutlined,
  CodeOutlined,
  DeleteOutlined,
  NodeIndexOutlined,
  PlusOutlined,
} from '@ant-design/icons-vue'
import AiSparkleIcon from '@/components/icons/AiSparkleIcon.vue'
import { message, Modal } from 'ant-design-vue'
import api from '@/api'
import OntologyCapabilitySchemaEditor from './OntologyCapabilitySchemaEditor.vue'
import OntologyCapabilityFlowModal from './OntologyCapabilityFlowModal.vue'
import {
  applyCapabilityCandidate,
  applyFunctionReleasePointers,
  capabilityBindingSummary,
  capabilityAnchorEditorFromValue,
  capabilityAnchorValueFromEditor,
  capabilityDataScopeForPurity,
  capabilityDataScopeSummary,
  capabilityPermissionSummary,
  capabilityImplementationEditorFromExecution,
  EFFECT_SOURCES,
  functionExecutionContractForPurity,
  isCapabilityAnchorReady,
  isFunctionActivationReady,
  isCompleteExecutionBinding,
  executionBindingEditorFromValue,
  executionBindingValueFromEditor,
  normalizeCapabilityEditorScope,
  normalizeEffects,
  sameCapabilityEditorScope,
} from '../domain/ontologyCapabilityDraft.js'
import { t } from '@/i18n'

const props = defineProps({
  open: { type: Boolean, default: false },
  mode: { type: String, default: 'create' },
  kind: { type: String, default: 'action' },
  projectId: { type: [Number, String], required: true },
  ontologyId: { type: [Number, String], required: true },
  objectKey: { type: String, required: true },
  initialValue: { type: Object, default: () => ({}) },
})
const emit = defineEmits(['update:open', 'saved', 'request-code'])

const saving = ref(false)
const generating = ref(false)
const aiPrompt = ref('')
const job = ref(null)
const generationError = ref('')
const candidate = ref(null)
const retryableGenerationJobId = ref('')
const appliedCandidate = ref(false)
const originalSnapshot = ref('')
const openedScope = ref(null)
const flowPreviewOpen = ref(false)
const advancedErrors = reactive({})
const advanced = reactive({})
const activeSection = ref('overview')
const anchorEditor = reactive(capabilityAnchorEditorFromValue())
const executionEditor = reactive(executionBindingEditorFromValue({}, 'action'))
const permissionEditor = reactive({ permissions: '' })
const schemaValidity = reactive({ input_schema: true, output_schema: true })
const draft = reactive(createDraft('action'))
const entityAttributes = ref([])
const attributesLoading = ref(false)
let attributeRequestSequence = 0
const recoverableGenerationJobs = new Map()
let pollTimer = null
let generationToken = 0
let generationRequestSequence = 0

const capabilityKind = computed(() => props.kind === 'function' ? 'function' : 'action')
const keyField = computed(() => capabilityKind.value === 'action' ? 'action_key' : 'function_key')
const readOnly = computed(() => props.mode === 'view')
const title = computed(() => {
  const operation = props.mode === 'view' ? t('查看') : props.mode === 'edit' ? t('编辑') : t('新增')
  return `${operation} ${capabilityKind.value === 'action' ? 'Action' : 'Function'}`
})
const hasExecutionBindingValues = computed(() => Boolean(draft.execution_binding && Object.keys(draft.execution_binding).length))
const hasExecutionBinding = computed(() => isCompleteExecutionBinding(draft.execution_binding, capabilityKind.value))
const capabilityAnchorBlocked = computed(() => draft.status === 'active' && !isCapabilityAnchorReady(toCapabilityPayload()))
const actionActivationBlocked = computed(() => capabilityKind.value === 'action' && draft.status === 'active' && (!hasExecutionBinding.value || capabilityAnchorBlocked.value))
const functionExecutionConflict = computed(() => capabilityKind.value === 'function'
  && draft.purity !== 'external'
  && hasExecutionBindingValues.value)
const implementationManagedByCode = computed(() => capabilityKind.value === 'function' && draft.purity !== 'external')
const functionActivationBlocked = computed(() => capabilityKind.value === 'function'
  && draft.status === 'active'
  && (!isFunctionActivationReady({
    ...toCapabilityPayload(),
    published_version_id: draft.published_version_id,
  }) || capabilityAnchorBlocked.value))
const actionBindingHelp = computed(() => hasExecutionBindingValues.value
  ? t('执行绑定不完整，请检查数据来源、Provider、请求方法和相对路径。')
  : t('配置完整执行方式后才能生效。'))
const executionMethodOptions = computed(() => capabilityKind.value === 'function'
  ? [{ value: 'GET', label: t('GET · 只读查询') }]
  : [
      { value: 'POST', label: t('POST · 执行业务操作') },
      { value: 'PUT', label: t('PUT · 整体更新') },
      { value: 'PATCH', label: t('PATCH · 局部更新') },
    ])
const implementationOptions = [
  { value: 'provider', label: t('业务系统接口') },
  { value: 'tool', label: t('平台工具') },
  { value: 'function_version', label: t('已发布代码版本') },
  { value: 'human_task', label: t('人工处理') },
]
const verificationOptions = [
  { value: 'pending', label: t('待验证') },
  { value: 'passed', label: t('已通过') },
  { value: 'failed', label: t('验证失败') },
]
const isDirty = computed(() => {
  if (!props.open || readOnly.value) return false
  return snapshot() !== originalSnapshot.value
})
const permissionTags = computed({
  get: () => String(permissionEditor.permissions || '')
    .split(/[\n,，、;；]+/)
    .map(value => value.trim())
    .filter(Boolean),
  set: value => {
    permissionEditor.permissions = (value || []).join('、')
    syncPermissionEditor()
  },
})
const preconditionRequired = computed({
  get: () => {
    const value = draft.preconditions?.required_inputs || draft.preconditions?.required || []
    if (Array.isArray(value)) return value
    return value ? [String(value)] : []
  },
  set: value => {
    const next = { ...(draft.preconditions || {}) }
    delete next.required
    next.required_inputs = Array.isArray(value) ? value : []
    draft.preconditions = next
    syncAdvanced('preconditions')
  },
})
const generationStage = computed(() => {
  const stage = String(job.value?.progress_stage || '').toLowerCase()
  if (stage === 'generating_contract') return t('正在生成能力配置')
  if (stage === 'completed') return t('候选草稿已生成')
  return generating.value ? t('生成任务已提交') : ''
})

const purityOptions = [
  { value: 'pure', label: t('纯计算'), description: t('只使用本次输入，不读取外部系统。') },
  { value: 'context_dependent', label: t('依赖只读上下文'), description: t('可读取平台提供的受限本体上下文。') },
  { value: 'external', label: t('外部计算'), description: t('需要调用已有数据来源或 API，需稍后配置执行方式。') },
]
const lifecycleOptions = [
  { value: 'draft', label: t('草稿') },
  { value: 'active', label: t('生效') },
  { value: 'deprecated', label: t('已废弃') },
]
const riskOptions = [
  { value: 'low', label: t('低') },
  { value: 'medium', label: t('中') },
  { value: 'high', label: t('高') },
  { value: 'critical', label: t('严重') },
]
const datasourceOptions = ref([])
const providerOptions = ref([])
const permissionOptions = ref([])
const businessQuestionOptions = ref([])

function rowsFromResponse(response) {
  let value = response
  for (let index = 0; index < 2; index += 1) {
    if (!value || typeof value !== 'object' || Array.isArray(value)
      || !Object.prototype.hasOwnProperty.call(value, 'data')) break
    value = value.data
  }
  if (Array.isArray(value)) return value
  if (!value || typeof value !== 'object') return []
  for (const key of ['sources', 'items', 'definitions', 'providers', 'permissions', 'questions', 'results', 'list', 'data']) {
    if (Array.isArray(value[key])) return value[key]
  }
  return []
}

async function loadSelectorOptions() {
  const projectId = Number(props.projectId || 0)
  try {
    const response = await api.dataAccess.listSources({ project_id: projectId, limit: 500 })
    datasourceOptions.value = rowsFromResponse(response)
      .map(item => ({
        value: String(item.id),
        label: (item.name || item.display_name || t('数据来源')) + '（#' + item.id + '）',
      }))
      .filter(item => item.value !== 'undefined')
  } catch {
    datasourceOptions.value = []
  }
  try {
    const response = await api.dataAccess.listApiProviderDefinitions(projectId)
    providerOptions.value = rowsFromResponse(response)
      .map(item => ({
        value: String(item.provider_key || item.key || item.id || ''),
        label: (item.name || item.display_name || item.provider_key || t('接口提供方')) + '（' + (item.provider_key || item.key || item.id || '') + '）',
      }))
      .filter(item => item.value)
  } catch {
    providerOptions.value = []
  }
  try {
    const response = await api.rbac.listPermissions()
    permissionOptions.value = rowsFromResponse(response)
      .map(item => ({
        value: String(item.code || item.key || ''),
        label: item.code ? (item.name || item.description ? item.code + ' · ' + (item.name || item.description) : item.code) : '',
      }))
      .filter(item => item.value)
  } catch {
    permissionOptions.value = []
  }
  try {
    const response = await api.businessQuestion.list({ project_id: projectId, limit: 200 })
    businessQuestionOptions.value = rowsFromResponse(response)
      .map(item => ({
        value: String(item.question || item.title || item.text || '').trim(),
        label: String(item.question || item.title || item.text || '').trim(),
      }))
      .filter(item => item.value)
  } catch {
    businessQuestionOptions.value = []
  }
}

function clone(value) {
  if (value === undefined) return undefined
  return JSON.parse(JSON.stringify(value))
}

function jsonText(value, fallback = '{}') {
  try { return JSON.stringify(value ?? JSON.parse(fallback), null, 2) } catch { return fallback }
}

function createDraft(kind, row = {}) {
  const action = kind === 'action'
  const purity = row.purity || 'pure'
  const derivedMode = purity === 'external' ? 'http_api' : 'sandbox_code'
  return {
    [action ? 'action_key' : 'function_key']: row[action ? 'action_key' : 'function_key'] || '',
    name_zh: row.name_zh || '',
    name_en: row.name_en || '',
    description: row.description || '',
    status: row.status || 'draft',
    input_schema: clone(row.input_schema || {}),
    permission_policy: clone(row.permission_policy || {}),
    execution_binding: clone(row.execution_binding || {}),
    capability_anchor: clone(row.capability_anchor || {}),
    capability_evidence: clone(row.capability_evidence || []),
    runtime_feedback: clone(row.runtime_feedback || {}),
    ...(action ? {
      preconditions: clone(row.preconditions || {}),
      effects: normalizeEffects(row.effects || []),
      risk_level: row.risk_level || 'medium',
      requires_confirmation: row.requires_confirmation !== false,
    } : {
      output_schema: clone(row.output_schema || {}),
      data_scope: clone(capabilityDataScopeForPurity(row.purity || 'pure')),
      expression: row.expression || '',
      purity,
      execution_mode: derivedMode,
      draft_version_id: row.draft_version_id || null,
      published_version_id: row.published_version_id || null,
    }),
  }
}

function advancedFields() {
  return capabilityKind.value === 'action'
    ? ['input_schema', 'preconditions', 'effects', 'permission_policy', 'execution_binding']
    : ['input_schema', 'output_schema', 'data_scope', 'permission_policy', 'execution_binding']
}

function refreshBusinessEditors() {
  Object.assign(anchorEditor, capabilityAnchorEditorFromValue(draft.capability_anchor, draft.capability_evidence))
  Object.assign(executionEditor, executionBindingEditorFromValue(draft.execution_binding, capabilityKind.value))
  if (implementationManagedByCode.value && !anchorEditor.implementation) anchorEditor.implementationKind = 'function_version'
  const policy = draft.permission_policy && typeof draft.permission_policy === 'object' ? draft.permission_policy : {}
  const permissions = Array.isArray(policy.required_permissions)
    ? policy.required_permissions
    : Array.isArray(policy.permissions) ? policy.permissions : []
  permissionEditor.permissions = permissions.join('、')
}

function syncAnchorEditor() {
  const value = capabilityAnchorValueFromEditor(anchorEditor)
  draft.capability_anchor = value.anchor
  draft.capability_evidence = value.evidence
  syncAdvanced('capability_anchor')
  syncAdvanced('capability_evidence')
}

function syncExecutionEditor() {
  draft.execution_binding = executionBindingValueFromEditor(executionEditor, capabilityKind.value)
  const executionImplementation = capabilityImplementationEditorFromExecution(draft.execution_binding, capabilityKind.value)
  if (Object.keys(executionImplementation).length) {
    anchorEditor.implementationKind = 'provider'
    anchorEditor.implementation = executionImplementation.provider_key
    anchorEditor.implementationRef = executionImplementation
    syncAnchorEditor()
  }
  if (capabilityKind.value === 'function') {
    draft.execution_mode = draft.purity === 'external' ? 'http_api' : 'sandbox_code'
  }
  syncAdvanced('execution_binding')
}

function syncPermissionEditor() {
  const permissions = String(permissionEditor.permissions || '')
    .split(/[\n,，、;；]+/)
    .map(value => value.trim())
    .filter(Boolean)
  draft.permission_policy = permissions.length ? { required_permissions: permissions } : {}
  syncAdvanced('permission_policy')
}

function patchExecutionEditor(field, value) {
  executionEditor[field] = value
  syncExecutionEditor()
}

function handleAnchorField(field, value) {
  anchorEditor[field] = value
  syncAnchorEditor()
}

function handleVerificationStatus(value) {
  anchorEditor.verificationStatus = value
  syncAnchorEditor()
}

const manualImplementation = ref(false)

function toggleManualImplementation() {
  manualImplementation.value = !manualImplementation.value
}

function appendSemanticAttribute(attribute) {
  if (!attribute?.value || !props.objectKey) return
  const ref = String(props.objectKey || '') + '.' + String(attribute.value)
  const parts = String(anchorEditor.semantic || '')
    .split(/[,\n，、;；]+/)
    .map(value => value.trim())
    .filter(Boolean)
  if (!parts.includes(ref)) parts.push(ref)
  anchorEditor.semantic = parts.join('、')
  syncAnchorEditor()
}

const semanticRefParts = computed(() => String(anchorEditor.semantic || '')
  .split(/[,\n，、;；]+/)
  .map(value => value.trim())
  .filter(Boolean))
const semanticAttributeRefs = computed(() => semanticRefParts.value.filter(item => item !== String(props.objectKey)))
const semanticAttributeLabels = computed(() => new Map(
  (attributeOptions.value || []).map(option => [String(option.value), String(option.label || option.value)]),
))
function semanticRefLabel(ref) {
  const suffix = String(ref || '').startsWith(`${props.objectKey}.`)
    ? String(ref).slice(String(props.objectKey).length + 1)
    : String(ref || '')
  return semanticAttributeLabels.value.get(suffix) ? `${semanticAttributeLabels.value.get(suffix)} · ${ref}` : ref
}
function removeSemanticAttribute(ref) {
  anchorEditor.semantic = [
    String(props.objectKey),
    ...semanticAttributeRefs.value.filter(item => item !== ref),
  ].filter(Boolean).join('、')
  syncAnchorEditor()
}

function autoFillEvidence() {
  const parts = []
  if (executionEditor.datasourceId) {
    const option = datasourceOptions.value.find(item => String(item.value) === String(executionEditor.datasourceId))
    parts.push(t('数据来源：{0}', [option?.label || '#' + executionEditor.datasourceId]))
  }
  if (executionEditor.providerKey) {
    const option = providerOptions.value.find(item => String(item.value) === String(executionEditor.providerKey))
    parts.push(t('接口提供方：{0}', [option?.label || executionEditor.providerKey]))
  }
  if (props.objectKey) parts.push(t('字段样本：{0} 属性来源字段', [String(props.objectKey)]))
  if (!parts.length) {
    message.warning(t('先在“执行方式”选择数据来源与接口提供方，再自动补充材料'))
    return
  }
  const existing = String(anchorEditor.evidence || '').trim()
  anchorEditor.evidence = existing ? existing + '、' + parts.join('、') : parts.join('、')
  syncAnchorEditor()
}

function markVerified() {
  handleVerificationStatus('passed')
}

function refreshAdvanced() {
  for (const field of advancedFields()) {
    advanced[field] = jsonText(draft[field], ['effects', 'capability_evidence'].includes(field) ? '[]' : '{}')
  }
  clearAdvancedErrors()
}

function syncAdvanced(field) {
  advanced[field] = jsonText(draft[field], ['effects', 'capability_evidence'].includes(field) ? '[]' : '{}')
  delete advancedErrors[field]
}

function clearAdvancedErrors() {
  Object.keys(advancedErrors).forEach(key => delete advancedErrors[key])
}

function parseAdvanced(field, { silent = false } = {}) {
  try {
    const parsed = JSON.parse(String(advanced[field] || '').trim() || (['effects', 'capability_evidence'].includes(field) ? '[]' : '{}'))
    const valid = ['effects', 'capability_evidence'].includes(field)
      ? Array.isArray(parsed)
      : Boolean(parsed && typeof parsed === 'object' && !Array.isArray(parsed))
    if (!valid) throw new Error(['effects', 'capability_evidence'].includes(field) ? t('必须是 JSON 数组') : t('必须是 JSON 对象'))
    draft[field] = field === 'effects' ? normalizeEffects(parsed) : parsed
    if (field === 'execution_binding' && capabilityKind.value === 'function') {
      if (draft.purity === 'external') {
        draft.execution_mode = 'http_api'
      } else if (Object.keys(parsed).length) {
        delete advancedErrors[field]
      }
    }
    if (capabilityKind.value === 'function' && ['input_schema', 'output_schema'].includes(field)) {
      invalidateFunctionRelease()
    }
    if (field === 'capability_anchor' || field === 'capability_evidence' || field === 'execution_binding' || field === 'permission_policy') {
      refreshBusinessEditors()
    }
    delete advancedErrors[field]
    return true
  } catch (error) {
    advancedErrors[field] = error?.message || t('JSON 格式不正确')
    if (!silent) message.error(`${advancedLabel(field)}：${advancedErrors[field]}`)
    return false
  }
}

function advancedLabel(field) {
  return {
    input_schema: t('输入结构'),
    output_schema: t('输出结构'),
    preconditions: t('前置条件'),
    effects: t('状态效果'),
    data_scope: t('数据范围'),
    permission_policy: t('权限策略'),
    execution_binding: t('执行绑定'),
    capability_anchor: t('能力锚点'),
    capability_evidence: t('能力依据'),
  }[field] || field
}

function advancedHelp(field) {
  return {
    input_schema: t('调用时需要提供的信息。空对象 {} 表示暂未声明输入限制。'),
    output_schema: t('Function 返回结果的结构。空对象 {} 表示暂未声明返回限制。'),
    preconditions: t('执行前必须满足的确定性条件。空对象 {} 表示没有额外前置条件。'),
    effects: t('Action 成功后的状态变化。空数组 [] 表示当前没有声明状态效果。'),
    data_scope: t('由“计算方式”自动确定：纯计算只使用本次输入，依赖只读上下文时可读取当前对象结构和运行环境。'),
    permission_policy: t('平台权限编码。空对象 {} 表示只执行项目成员基础门禁。'),
    execution_binding: t('受治理的数据来源/API 绑定。空对象 {} 表示执行方式待配置。'),
    capability_anchor: t('包含需求、语义、实现和验证引用的 JSON 对象。'),
    capability_evidence: t('支撑能力的业务规则、业务问题、字段、样本或 API 文档引用数组。'),
  }[field] || ''
}

function advancedExample(field) {
  const examples = {
    input_schema: { type: 'object', properties: { amount: { type: 'number', title: t('订单金额') } }, required: ['amount'] },
    output_schema: { type: 'number', title: t('含税金额') },
    preconditions: { required_inputs: ['record_id'], equals: { status: 'pending' } },
    effects: [{ path: 'status', source: 'literal', value: 'approved' }],
    data_scope: { ontology_context: ['entity_schema'] },
    permission_policy: { required_permissions: ['order.approve'] },
    execution_binding: capabilityKind.value === 'function'
      ? { datasource_id: 42, provider_key: 'orders_rest', method: 'GET', path: '/orders/{{record_id}}' }
      : { datasource_id: 42, provider_key: 'orders_rest', method: 'POST', path: '/orders/{{record_id}}/approve' },
    capability_anchor: {
      intent_refs: [{ type: 'question', ref: 'refund_status_question' }],
      semantic_refs: [{ type: 'object', ref: 'Refund' }, { type: 'attribute', ref: 'Refund.status', revision_id: 7 }],
      implementation_ref: { kind: 'provider', key: 'orders_rest' },
      verification: { status: 'pending', test_case_count: 0 },
    },
    capability_evidence: [{ type: 'document', ref: 'refund-policy.md', location: '§3' }],
  }
  return jsonText(examples[field], field === 'effects' ? '[]' : '{}')
}

function responseData(response) {
  return response?.data?.data ?? response?.data ?? response ?? {}
}

function liveGenerationRequestScope() {
  const mode = props.mode === 'edit' ? 'edit' : props.mode === 'view' ? 'view' : 'create'
  return {
    projectId: Number(props.projectId || 0),
    ontologyId: Number(props.ontologyId || 0),
    objectKey: String(props.objectKey || '').trim(),
    capabilityKind: capabilityKind.value,
    mode,
    capabilityKey: mode === 'create'
      ? ''
      : String(props.initialValue?.[keyField.value] || '').trim(),
  }
}

function generationRequestScope() {
  return normalizeCapabilityEditorScope(openedScope.value || liveGenerationRequestScope())
}

function currentEditorScope() {
  return normalizeCapabilityEditorScope(liveGenerationRequestScope())
}

function isOpenedScopeCurrent() {
  return Boolean(openedScope.value)
    && sameCapabilityEditorScope(openedScope.value, currentEditorScope())
}

function generationRequestScopeKey(scope = generationRequestScope()) {
  return `${scope.projectId}:${scope.ontologyId}:${scope.objectKey}:${scope.capabilityKind}:${scope.mode}:${scope.capabilityKey}`
}

function isGenerationScopeCurrent(scope) {
  return sameCapabilityEditorScope(scope, openedScope.value)
    && sameCapabilityEditorScope(scope, currentEditorScope())
}

function recoverableGenerationJobForScope(scope = generationRequestScope()) {
  return recoverableGenerationJobs.get(generationRequestScopeKey(scope)) || null
}

function rememberRecoverableGenerationJob(scope, requestSequence, jobPayload) {
  const jobId = String(jobPayload?.job_id || jobPayload?.id || '').trim()
  if (!jobId) return null
  const scopeKey = generationRequestScopeKey(scope)
  const previous = recoverableGenerationJobs.get(scopeKey)
  if (previous && previous.requestSequence > requestSequence) return null
  const recovery = { requestSequence, jobId, job: clone(jobPayload) }
  recoverableGenerationJobs.set(scopeKey, recovery)
  return recovery
}

function isGenerationRequestCurrent(scope, requestSequence, token) {
  if (!props.open || token !== generationToken || !isGenerationScopeCurrent(scope)) return false
  return recoverableGenerationJobForScope(scope)?.requestSequence === requestSequence
}

function exposeRecoverableGenerationJob(recovery) {
  if (!recovery?.jobId) return
  job.value = recovery.job || { job_id: recovery.jobId }
  retryableGenerationJobId.value = recovery.jobId
  generating.value = false
  generationError.value = t('生成任务已创建，可重新查询原任务进度。')
}

function toCapabilityPayload() {
  if (capabilityKind.value === 'action') {
    return {
      action_key: String(draft.action_key || '').trim(),
      name_zh: String(draft.name_zh || '').trim(),
      name_en: String(draft.name_en || '').trim() || undefined,
      description: String(draft.description || '').trim(),
      status: draft.status,
      input_schema: clone(draft.input_schema || {}),
      preconditions: clone(draft.preconditions || {}),
      effects: clone(draft.effects || []),
      permission_policy: clone(draft.permission_policy || {}),
      execution_binding: clone(draft.execution_binding || {}),
      capability_anchor: clone(draft.capability_anchor || {}),
      capability_evidence: clone(draft.capability_evidence || []),
      runtime_feedback: clone(draft.runtime_feedback || {}),
      risk_level: draft.risk_level,
      requires_confirmation: Boolean(draft.requires_confirmation),
    }
  }
  return {
    function_key: String(draft.function_key || '').trim(),
    name_zh: String(draft.name_zh || '').trim(),
    name_en: String(draft.name_en || '').trim() || undefined,
    description: String(draft.description || '').trim(),
    status: draft.status,
    input_schema: clone(draft.input_schema || {}),
    output_schema: clone(draft.output_schema || {}),
    expression: String(draft.expression || '').trim() || null,
    purity: draft.purity,
    data_scope: clone(draft.data_scope || {}),
    permission_policy: clone(draft.permission_policy || {}),
    execution_binding: clone(draft.execution_binding || {}),
    execution_mode: draft.execution_mode || 'http_api',
    capability_anchor: clone(draft.capability_anchor || {}),
    capability_evidence: clone(draft.capability_evidence || []),
    runtime_feedback: clone(draft.runtime_feedback || {}),
  }
}

function snapshot() {
  return JSON.stringify({
    draft: toCapabilityPayload(),
    advanced: Object.fromEntries(advancedFields().map(field => [field, advanced[field]])),
  })
}

function initialize() {
  stopPolling()
  openedScope.value = currentEditorScope()
  const recovery = recoverableGenerationJobForScope()
  const recoveredStatus = String(recovery?.job?.status || '').toLowerCase()
  const recoveredCandidate = recoveredStatus === 'succeeded' && recovery?.job?.result?.capability
    ? recovery.job.result
    : null
  Object.assign(draft, createDraft(capabilityKind.value, props.initialValue || {}))
  aiPrompt.value = ''
  job.value = recovery?.job || null
  candidate.value = recoveredCandidate
  retryableGenerationJobId.value = recovery?.jobId || ''
  generationError.value = recoveredCandidate
    ? ''
    : recovery?.jobId
      ? ['failed', 'error', 'cancelled'].includes(recoveredStatus)
        ? recovery.job?.error_details?.message || recovery.job?.error?.message || t('生成任务未成功，可重新查询原任务。')
        : t('检测到未完成的生成任务，可重新查询原任务。')
      : ''
  generating.value = false
  appliedCandidate.value = false
  schemaValidity.input_schema = true
  schemaValidity.output_schema = true
  refreshAdvanced()
  refreshBusinessEditors()
  activeSection.value = 'overview'
  void loadSelectorOptions()
  if (capabilityKind.value === 'action') void loadEntityAttributes()
  if (!readOnly.value && props.objectKey && !String(anchorEditor.semantic || '').trim()) {
    anchorEditor.semantic = String(props.objectKey || '').trim()
    syncAnchorEditor()
  }
  originalSnapshot.value = snapshot()
}

function clearPollingTimer() {
  if (pollTimer) {
    window.clearTimeout(pollTimer)
    pollTimer = null
  }
}

function stopPolling() {
  clearPollingTimer()
  generationToken += 1
}

async function generateDraft() {
  const instructions = String(aiPrompt.value || '').trim()
  if (!instructions) {
    message.warning(t('请先用一句话描述要实现的业务能力'))
    return
  }
  generationError.value = ''
  candidate.value = null
  job.value = null
  retryableGenerationJobId.value = ''
  generating.value = true
  stopPolling()
  const token = generationToken
  const scope = generationRequestScope()
  const requestSequence = ++generationRequestSequence
  recoverableGenerationJobs.set(generationRequestScopeKey(scope), {
    requestSequence,
    jobId: '',
    job: null,
  })
  try {
    const response = await api.ontology.generateCapabilityDraft(
      scope.projectId,
      scope.ontologyId,
      scope.objectKey,
      {
        capability_kind: scope.capabilityKind,
        instructions,
        mode: scope.mode === 'edit' ? 'edit' : 'create',
        current_draft: toCapabilityPayload(),
      },
    )
    const jobPayload = responseData(response)
    const recovery = rememberRecoverableGenerationJob(scope, requestSequence, jobPayload)
    const jobId = recovery?.jobId
    if (!jobId) throw new Error(t('能力草稿生成接口未返回任务编号'))
    if (!isGenerationRequestCurrent(scope, requestSequence, token)) {
      const currentRecovery = recoverableGenerationJobForScope(scope)
      if (props.open && isGenerationScopeCurrent(scope) && currentRecovery?.requestSequence === requestSequence) {
        exposeRecoverableGenerationJob(currentRecovery)
      }
      return
    }
    job.value = jobPayload
    retryableGenerationJobId.value = jobId
    await pollGenerationJob(jobId, scope, requestSequence, token)
  } catch (error) {
    const recovery = recoverableGenerationJobForScope(scope)
    if (recovery?.requestSequence === requestSequence && !recovery.jobId) {
      recoverableGenerationJobs.delete(generationRequestScopeKey(scope))
    }
    if (!isGenerationRequestCurrent(scope, requestSequence, token)) return
    generating.value = false
    generationError.value = error?.response?.data?.detail || error?.message || t('能力草稿生成任务创建失败')
  }
}

async function pollGenerationJob(jobId, scope, requestSequence, token) {
  clearPollingTimer()
  if (!isGenerationRequestCurrent(scope, requestSequence, token)) return
  try {
    const response = await api.ontology.getCapabilityDraftGenerationJob(
      scope.projectId,
      scope.ontologyId,
      scope.objectKey,
      jobId,
    )
    if (!isGenerationRequestCurrent(scope, requestSequence, token)) return
    job.value = responseData(response)
    rememberRecoverableGenerationJob(scope, requestSequence, job.value)
    const status = String(job.value?.status || '').toLowerCase()
    if (status === 'succeeded') {
      candidate.value = job.value?.result || null
      generating.value = false
      retryableGenerationJobId.value = ''
      generationError.value = ''
      if (!candidate.value?.capability) throw new Error(t('AI 生成任务没有返回可审核的能力配置'))
      return
    }
    if (['failed', 'error', 'cancelled'].includes(status)) {
      generating.value = false
      retryableGenerationJobId.value = String(jobId)
      generationError.value = job.value?.error_details?.message || job.value?.error?.message || t('能力草稿生成失败')
      return
    }
    pollTimer = window.setTimeout(() => void pollGenerationJob(jobId, scope, requestSequence, token), 1400)
  } catch (error) {
    if (!isGenerationRequestCurrent(scope, requestSequence, token)) return
    generating.value = false
    retryableGenerationJobId.value = String(jobId || '').trim()
    generationError.value = error?.response?.data?.detail || error?.message || t('能力草稿生成任务读取失败')
  }
}

async function retryGenerationJob() {
  const scope = generationRequestScope()
  let recovery = recoverableGenerationJobForScope(scope)
  const jobId = retryableGenerationJobId.value || recovery?.jobId
  if (!jobId) {
    message.warning(t('当前没有可重新查询的生成任务'))
    return
  }
  if (!recovery || recovery.jobId !== jobId) {
    recovery = {
      requestSequence: ++generationRequestSequence,
      jobId,
      job: job.value || { job_id: jobId },
    }
    recoverableGenerationJobs.set(generationRequestScopeKey(scope), recovery)
  }
  stopPolling()
  const token = generationToken
  retryableGenerationJobId.value = ''
  generationError.value = ''
  generating.value = true
  await pollGenerationJob(jobId, scope, recovery.requestSequence, token)
}

function applyCandidate(mode) {
  const proposed = candidate.value?.capability
  if (!proposed) return
  const current = {
    ...toCapabilityPayload(),
    draft_version_id: draft.draft_version_id,
    published_version_id: draft.published_version_id,
  }
  let next = applyCapabilityCandidate(current, proposed, {
    mode,
    capabilityKind: capabilityKind.value,
    editMode: props.mode === 'edit',
  })
  if (capabilityKind.value === 'function') {
    next = applyFunctionReleasePointers(current, next)
  }
  Object.assign(draft, createDraft(capabilityKind.value, next))
  appliedCandidate.value = true
  refreshAdvanced()
  refreshBusinessEditors()
  message.success(mode === 'blanks' ? t('已补全空白项，请继续审核') : t('候选草稿已应用，请继续审核'))
}

function setSchema(field, value) {
  draft[field] = clone(value || {})
  syncAdvanced(field)
  if (capabilityKind.value === 'function' && ['input_schema', 'output_schema'].includes(field)) {
    invalidateFunctionRelease()
  }
}

function setSchemaValidity(field, result) {
  schemaValidity[field] = result?.valid !== false
}

function invalidateFunctionRelease() {
  if (capabilityKind.value !== 'function') return
  draft.published_version_id = null
  draft.draft_version_id = null
  if (draft.status === 'active') draft.status = 'draft'
}

function handlePurityChange(value) {
  const previous = draft.purity
  draft.purity = value
  const execution = functionExecutionContractForPurity(value, draft.execution_binding)
  draft.data_scope = execution.data_scope
  draft.execution_mode = execution.execution_mode
  draft.execution_binding = execution.execution_binding
  syncAdvanced('data_scope')
  syncAdvanced('execution_binding')
  refreshBusinessEditors()
  if (value !== previous) invalidateFunctionRelease()
}

function addEffect() {
  draft.effects = [...(draft.effects || []), { path: '', source: 'literal', value: '' }]
  syncAdvanced('effects')
}

const attributeOptions = computed(() => entityAttributes.value
  .map(attribute => {
    const key = String(attribute?.attr_key || attribute?.name || attribute?.alias || '').trim()
    if (!key) return null
    const alias = String(attribute?.name_zh || attribute?.alias || '').trim()
    return { value: key, label: alias ? `${alias}（${key}）` : key, disabled: Boolean(attribute?.is_primary_key) }
  })
  .filter(Boolean))

const inputParamOptions = computed(() => {
  const properties = draft.input_schema && typeof draft.input_schema === 'object'
    ? draft.input_schema.properties
    : {}
  return Object.keys(properties || {}).map(key => {
    const property = properties[key] || {}
    const title = String(property.title || '').trim()
    return { value: key, label: title ? `${title}（${key}）` : key }
  })
})

async function loadEntityAttributes() {
  const scope = currentEditorScope()
  if (!scope.projectId || !scope.ontologyId || !scope.objectKey) {
    entityAttributes.value = []
    return
  }
  const requestSequence = ++attributeRequestSequence
  attributesLoading.value = true
  try {
    const response = await api.ontology.getClass(scope.projectId, scope.ontologyId, scope.objectKey)
    if (!props.open || requestSequence !== attributeRequestSequence || !isOpenedScopeCurrent()) return
    const detail = responseData(response)
    entityAttributes.value = Array.isArray(detail?.attributes) ? detail.attributes : []
  } catch (error) {
    if (!props.open || requestSequence !== attributeRequestSequence || !isOpenedScopeCurrent()) return
    entityAttributes.value = []
    console.warn(t('加载对象属性失败，状态效果将允许手动输入字段路径'), error)
  } finally {
    if (requestSequence === attributeRequestSequence) attributesLoading.value = false
  }
}

function patchEffect(index, field, value) {
  const next = (draft.effects || []).map(item => ({ ...(item || {}) }))
  next[index] = { ...next[index], [field]: value }
  if (field === 'source') {
    const source = String(value || 'literal').trim().toLowerCase()
    if (source === 'current_user' || source === 'now') delete next[index].value
    else if (!next[index].value) next[index].value = ''
  }
  draft.effects = next
  syncAdvanced('effects')
}

function removeEffect(index) {
  const next = [...(draft.effects || [])]
  next.splice(index, 1)
  draft.effects = next
  syncAdvanced('effects')
}

async function save(options = {}) {
  if (readOnly.value) return requestClose()
  if (!isOpenedScopeCurrent()) {
    message.warning(t('当前对象已切换，旧表单不会保存，请重新打开业务能力编辑器'))
    emit('update:open', false)
    return
  }
  // Normalize the business-facing controls before running the existing
  // contract and activation gates.
  syncAnchorEditor()
  syncExecutionEditor()
  syncPermissionEditor()
  if (!advancedFields().every(field => parseAdvanced(field, { silent: true }))) {
    message.error(t('技术细节中存在格式错误，请修正后再保存'))
    return
  }
  if (!schemaValidity.input_schema || (capabilityKind.value === 'function' && !schemaValidity.output_schema)) {
    message.warning(t('参数标识存在空值或重复，请修正后再保存'))
    return
  }
  const payload = toCapabilityPayload()
  if (!payload[keyField.value] || !payload.name_zh) {
    message.warning(t('请填写技术标识和中文名称'))
    return
  }
  if (capabilityAnchorBlocked.value) {
    message.warning(t('发布依据尚未完成，Action/Function 只能保存为草稿'))
    return
  }
  if (actionActivationBlocked.value) {
    message.warning(t('{0} Action 只能保存为草稿', [actionBindingHelp.value]))
    return
  }
  if (functionExecutionConflict.value) {
    message.warning(t('本地 Function 不能同时保留外部执行绑定，请选择外部计算或清空执行绑定'))
    return
  }
  if (functionActivationBlocked.value) {
    message.warning(draft.purity === 'external'
      ? t('外部 Function 需要完整的只读执行绑定后才能生效')
      : t('本地 Function 需要先发布代码版本后才能生效'))
    return
  }
  saving.value = true
  try {
    const scope = openedScope.value
    if (!sameCapabilityEditorScope(scope, currentEditorScope())) return
    const projectId = scope.projectId
    const ontologyId = scope.ontologyId
    const originalKey = scope.capabilityKey
    const response = capabilityKind.value === 'action'
      ? props.mode === 'edit'
        ? await api.ontology.updateAction(projectId, ontologyId, scope.objectKey, originalKey, payload)
        : await api.ontology.createAction(projectId, ontologyId, scope.objectKey, payload)
      : props.mode === 'edit'
        ? await api.ontology.updateFunction(projectId, ontologyId, scope.objectKey, originalKey, payload)
        : await api.ontology.createFunction(projectId, ontologyId, scope.objectKey, payload)
    if (!sameCapabilityEditorScope(scope, currentEditorScope())) return
    const saved = responseData(response)
    recoverableGenerationJobs.delete(generationRequestScopeKey(scope))
    originalSnapshot.value = snapshot()
    message.success(t('{0} 已保存', [capabilityKind.value === 'action' ? 'Action' : 'Function']))
    emit('saved', saved)
    if (options?.openCodeAfter && capabilityKind.value === 'function') {
      emit('request-code', saved)
    }
    emit('update:open', false)
  } catch (error) {
    message.error(error?.response?.data?.detail || error?.message || t('业务能力保存失败'))
  } finally {
    saving.value = false
  }
}

function requestClose() {
  if (!isDirty.value) {
    emit('update:open', false)
    return
  }
  Modal.confirm({
    title: t('放弃未保存的修改？'),
    content: t('已应用的 AI 候选和当前表单修改不会保存。'),
    okText: t('放弃修改'),
    okType: 'danger',
    cancelText: t('继续编辑'),
    onOk: () => emit('update:open', false),
  })
}

watch(() => props.open, open => {
  if (open) initialize()
  else stopPolling()
})
watch(() => generationRequestScopeKey(currentEditorScope()), () => {
  if (!props.open || isOpenedScopeCurrent()) return
  stopPolling()
  message.info(t('当前对象已切换，已关闭旧业务能力表单'))
  emit('update:open', false)
})
watch(() => props.initialValue, () => {
  if (props.open && isOpenedScopeCurrent()) initialize()
}, { deep: true })
onBeforeUnmount(stopPolling)
</script>

<template>
  <a-modal
    :open="open"
    :title="title"
    width="min(940px, 94vw)"
    :mask-closable="false"
    :keyboard="false"
    :footer="null"
    destroy-on-close
    @cancel="requestClose"
  >
    <a-form layout="vertical" class="capability-editor" @submit.prevent="save">
      <section v-if="!readOnly" class="ai-draft-panel">
        <div class="ai-draft-panel__heading">
          <span class="ai-icon"><AiSparkleIcon /></span>
          <div><strong>{{ $t('告诉 AI 你想实现什么') }}</strong><span>{{ $t('AI 会先生成候选草稿，不会直接覆盖表单或保存。') }}</span></div>
        </div>
        <a-textarea
          v-model:value="aiPrompt"
          :rows="3"
          :disabled="generating"
          :placeholder="capabilityKind === 'function' ? $t('例如：根据订单金额和税率计算含税金额，结果保留两位小数。') : $t('例如：审批一张待处理订单，审批成功后把状态改为已通过。')"
        />
        <div class="ai-draft-panel__actions">
          <span>{{ $t('外部 API、数据来源和权限不会由 AI 猜测，缺失时会标记为待配置。') }}</span>
          <a-button type="primary" :loading="generating" @click="generateDraft"><AiSparkleIcon />{{ candidate ? $t('重新生成') : $t('生成草稿') }}</a-button>
        </div>
      </section>

      <a-alert v-if="generating" type="info" show-icon :message="generationStage" :description="$t('生成完成后会显示候选摘要，由你决定是否应用。')" />
      <a-alert v-if="generationError" type="error" show-icon :message="generationError">
        <template v-if="retryableGenerationJobId" #action><a-button size="small" @click="retryGenerationJob">{{ $t('重新查询任务') }}</a-button></template>
      </a-alert>

      <section v-if="candidate" class="candidate-review">
        <header><div><CheckCircleOutlined /><strong>{{ $t('AI 候选草稿') }}</strong></div><span>{{ $t('尚未应用到表单') }}</span></header>
        <div class="candidate-summary">
          <div><span>{{ $t('用途') }}</span><strong>{{ candidate.summary?.purpose || candidate.capability?.description || $t('待审核') }}</strong></div>
          <div><span>{{ $t('输入') }}</span><strong>{{ candidate.summary?.inputs?.join('、') || $t('未声明') }}</strong></div>
          <div><span>{{ $t('结果或效果') }}</span><strong>{{ candidate.summary?.outputs_or_effects?.join('、') || $t('未声明') }}</strong></div>
          <div><span>{{ $t('执行方式') }}</span><strong>{{ candidate.summary?.execution || capabilityBindingSummary(candidate.capability?.execution_binding) }}</strong></div>
        </div>
        <a-alert v-for="warning in candidate.warnings || []" :key="`${warning.code}-${warning.field}`" type="warning" show-icon :message="warning.message" />
        <div class="candidate-review__actions">
          <a-button @click="applyCandidate('blanks')">{{ $t('仅补全空白项') }}</a-button>
          <a-button type="primary" ghost @click="applyCandidate('all')">{{ $t('应用全部') }}</a-button>
        </div>
      </section>

      <a-alert v-if="appliedCandidate" type="success" show-icon :message="$t('AI 候选已应用到当前表单，请审核后保存。')" />

      <a-tabs v-model:active-key="activeSection" class="capability-editor-tabs" size="small">
        <a-tab-pane key="overview" :tab="$t('概览')">
          <div class="section-stack">
            <section class="form-section form-section--first">
              <header><strong>{{ $t('基本信息') }}</strong><span>{{ $t('先说明这项能力做什么，再配置执行细节。') }}</span></header>
              <div class="form-grid">
                <a-form-item :label="$t('中文名称')" required><a-input v-model:value="draft.name_zh" :disabled="readOnly" :placeholder="$t('例如：审批订单')" /></a-form-item>
                <a-form-item :label="$t('生命周期')">
                  <a-select v-model:value="draft.status" :disabled="readOnly" :options="lifecycleOptions.map(item => ({
                    ...item,
                    disabled: item.value === 'active' && (
                      capabilityKind === 'action'
                        ? !hasExecutionBinding || !isCapabilityAnchorReady(toCapabilityPayload())
                        : !isFunctionActivationReady({ ...toCapabilityPayload(), published_version_id: draft.published_version_id }) || !isCapabilityAnchorReady(toCapabilityPayload())
                    ),
                  }))" />
                  <span class="field-help">{{ $t('草稿可随时保存；满足执行、依据和验证条件后才可生效。') }}</span>
                </a-form-item>
                <a-form-item :label="$t('技术标识')" required>
                  <a-input v-model:value="draft[keyField]" :disabled="readOnly || mode === 'edit'" :placeholder="capabilityKind === 'action' ? $t('例如 approve_order') : $t('例如 calculate_order_total')" />
                  <span class="field-help">{{ $t('只用于系统稳定引用，发布后不要修改。') }}</span>
                </a-form-item>
                <a-form-item :label="$t('英文名称')"><a-input v-model:value="draft.name_en" :disabled="readOnly" :placeholder="$t('可选，例如 Approve Order')" /></a-form-item>
              </div>
              <a-form-item :label="$t('业务说明')"><a-textarea v-model:value="draft.description" :disabled="readOnly" :rows="2" :placeholder="$t('说明谁在什么情况下使用，以及产生什么结果')" /></a-form-item>
            </section>

            <OntologyCapabilitySchemaEditor
              :model-value="draft.input_schema"
              :label="$t('执行时需要提供的信息')"
              :disabled="readOnly"
              @update:model-value="value => setSchema('input_schema', value)"
              @validity-change="value => setSchemaValidity('input_schema', value)"
            />

            <OntologyCapabilitySchemaEditor
              v-if="capabilityKind === 'function'"
              :model-value="draft.output_schema"
              :label="$t('Function 返回结果')"
              allow-single-value
              :disabled="readOnly"
              @update:model-value="value => setSchema('output_schema', value)"
              @validity-change="value => setSchemaValidity('output_schema', value)"
            />
          </div>
        </a-tab-pane>

        <a-tab-pane key="behavior" :tab="$t('行为')">
          <div class="section-stack">
            <template v-if="capabilityKind === 'action'">
              <section class="form-section form-section--first">
                <header><strong>{{ $t('风险与确认') }}</strong><span>{{ $t('Action 会改变业务状态，默认执行前需要用户确认。') }}</span></header>
                <div class="form-grid">
                  <a-form-item :label="$t('风险等级')"><a-select v-model:value="draft.risk_level" :disabled="readOnly" :options="riskOptions" /></a-form-item>
                  <a-form-item :label="$t('执行前确认')"><a-switch v-model:checked="draft.requires_confirmation" :disabled="readOnly" /><span class="inline-help">{{ draft.requires_confirmation ? $t('需要确认') : $t('无需二次确认') }}</span></a-form-item>
                </div>
              </section>
              <section class="form-section">
                <header><strong>{{ $t('执行前必须满足') }}</strong><span>{{ $t('勾选或输入执行时必须提供的参数（会从“执行时需要提供的信息”自动列出）。') }}</span></header>
                <a-select v-model:value="preconditionRequired" mode="tags" :disabled="readOnly" :options="inputParamOptions" :max-tag-count="5" :placeholder="$t('选择或输入参数标识，例如 record_id')" />
                <p v-if="Object.keys(draft.preconditions || {}).some(key => !['required_inputs', 'required'].includes(key))" class="section-note">{{ $t('还有更复杂的条件，可在“技术细节”中展开查看。') }}</p>
              </section>
              <section class="form-section">
                <header><strong>{{ $t('执行成功后会发生') }}</strong><a-button v-if="!readOnly" size="small" @click="addEffect"><PlusOutlined />{{ $t('添加状态变化') }}</a-button></header>
                <p class="section-note">{{ $t('每条变化都要指向当前对象的真实属性，并说明变化后的值从哪里来。') }}</p>
                <div v-if="draft.effects?.length" class="effect-list">
                  <div v-for="(effect, index) in draft.effects" :key="index" class="effect-row effect-row--structured">
                    <div class="effect-cell effect-cell--target"><label>{{ $t('目标属性') }}</label><a-select :value="effect.path" :disabled="readOnly" mode="combobox" :options="attributeOptions" :loading="attributesLoading" :placeholder="$t('选择对象属性')" show-search option-filter-prop="label" @change="value => patchEffect(index, 'path', value)" /></div>
                    <div class="effect-cell effect-cell--source"><label>{{ $t('值来源') }}</label><a-select :value="effect.source || 'literal'" :disabled="readOnly" :options="EFFECT_SOURCES.map(item => ({ value: item.value, label: item.label }))" @change="value => patchEffect(index, 'source', value)" /></div>
                    <div class="effect-cell effect-cell--value">
                      <label>{{ (effect.source || 'literal') === 'literal' ? $t('变化后的值') : $t('引用路径') }}</label>
                      <a-input v-if="(effect.source || 'literal') === 'literal'" :value="String(effect.value ?? '')" :disabled="readOnly" :placeholder="$t('例如：approved')" @change="event => patchEffect(index, 'value', event.target.value)" />
                      <a-select v-else-if="(effect.source || 'literal') === 'input'" :value="String(effect.value ?? '')" :disabled="readOnly" mode="combobox" :options="inputParamOptions" :placeholder="$t('选择输入参数')" show-search option-filter-prop="label" @change="value => patchEffect(index, 'value', value)" />
                      <a-select v-else-if="(effect.source || 'literal') === 'object_field'" :value="String(effect.value ?? '')" :disabled="readOnly" mode="combobox" :options="attributeOptions" :placeholder="$t('选择对象属性')" show-search option-filter-prop="label" @change="value => patchEffect(index, 'value', value)" />
                      <a-input v-else :value="EFFECT_SOURCES.find(item => item.value === (effect.source || 'literal'))?.hint || ''" disabled />
                    </div>
                    <a-tooltip :title="$t('删除状态变化')"><a-button v-if="!readOnly" shape="circle" size="small" danger :aria-label="$t('删除状态变化')" @click="removeEffect(index)"><DeleteOutlined /></a-button></a-tooltip>
                  </div>
                </div>
                <a-empty v-else :image="false" :description="$t('暂无状态变化')" />
              </section>
            </template>
            <template v-else>
              <section class="form-section form-section--first">
                <header><strong>{{ $t('计算方式') }}</strong><span>{{ $t('先确定 Function 可以读取什么，再决定代码或接口。') }}</span></header>
                <a-radio-group :value="draft.purity" :disabled="readOnly" class="purity-options" @change="event => handlePurityChange(event.target.value)">
                  <a-radio v-for="item in purityOptions" :key="item.value" :value="item.value"><strong>{{ item.label }}</strong><span>{{ item.description }}</span></a-radio>
                </a-radio-group>
                <a-form-item :label="$t('简单表达式（可选）')"><a-input v-model:value="draft.expression" :disabled="readOnly" :placeholder="$t('例如：amount * (1 + tax_rate)')" /></a-form-item>
              </section>
              <a-alert type="info" show-icon :message="$t('代码在保存后单独生成')" :description="$t('保存后回到能力列表，点击该 Function 的「代码与版本」按钮：AI 按输入/输出契约生成 Python 代码 → 手动审核 → 校验 → 发布代码版本；再回到编辑页保存，系统会自动关联版本。能力候选不会携带或保存源码。')" />
            </template>
          </div>
        </a-tab-pane>

        <a-tab-pane key="execution" :tab="$t('执行与依据')">
          <div class="section-stack">
            <section class="form-section form-section--first execution-section">
              <header><strong>{{ $t('执行方式') }}</strong><span>{{ $t('这里回答“由谁执行、调用哪个系统”。不需要手写完整 JSON。') }}</span></header>
              <a-alert v-if="capabilityKind === 'function' && draft.purity !== 'external'" type="info" show-icon :message="$t('平台代码执行')" :description="$t('纯计算和只读上下文 Function 在受限运行环境中执行，不连接外部业务系统。')" />
              <template v-else>
                <div class="execution-form-grid">
                  <a-form-item :label="$t('数据来源')" required>
                    <a-select :value="String(executionEditor.datasourceId || '')" :disabled="readOnly" :options="datasourceOptions" show-search :filter-option="(input, option) => String(option?.label || '').toLowerCase().includes(String(input || '').toLowerCase())" :placeholder="$t('选择要调用的业务数据来源')" @change="value => patchExecutionEditor('datasourceId', value)" />
                    <span class="field-help">{{ $t('从项目已接入的数据来源中选择；凭据由平台托管，不需要在这里填。') }}</span>
                  </a-form-item>
                  <a-form-item :label="$t('接口提供方')" required>
                    <a-select :value="executionEditor.providerKey" :disabled="readOnly" mode="combobox" :options="providerOptions" show-search :filter-option="(input, option) => String(option?.label || '').toLowerCase().includes(String(input || '').toLowerCase())" :placeholder="$t('选择已登记的接口提供方')" @change="value => patchExecutionEditor('providerKey', value)" />
                    <span class="field-help">{{ $t('通常从下拉选择；没有匹配项时先在数据接入中登记接口提供方，也可以直接输入标识。') }}</span>
                  </a-form-item>
                  <a-form-item :label="$t('请求方式')" required><a-select :value="executionEditor.method" :disabled="readOnly" :options="executionMethodOptions" @change="value => patchExecutionEditor('method', value)" /></a-form-item>
                  <a-form-item :label="$t('接口路径')" required><a-input :value="executionEditor.path" :disabled="readOnly" :placeholder="$t('例如：/orders/\u007b\u007brecord_id\u007d\u007d/approve')" @change="event => patchExecutionEditor('path', event.target.value)" /><span class="field-help">{{ $t('只填写相对路径，不要包含域名、凭据或查询字符串。') }}</span></a-form-item>
                </div>
                <a-alert v-if="hasExecutionBindingValues && !hasExecutionBinding" type="warning" show-icon :message="$t('执行方式还不完整')" :description="$t('请补齐数据来源、接口提供方、请求方式和接口路径；保存草稿不受影响，生效前必须完整。')" />
              </template>
            </section>

            <section class="form-section">
              <header><strong>{{ $t('使用权限') }}</strong><span>{{ $t('选择哪些权限的人可以使用这项能力；留空表示沿用项目成员基础门禁。') }}</span></header>
              <a-select
                v-model:value="permissionTags"
                :disabled="readOnly"
                mode="tags"
                :options="permissionOptions"
                :token-separators="[',', '，', '、', ';', '；', '\n']"
                :max-tag-count="4"
                show-search
                :filter-option="(input, option) => String(option?.label || '').toLowerCase().includes(String(input || '').toLowerCase())"
                :placeholder="$t('搜索并选择权限，例如 order.read、order.approve')"
              />
              <span class="field-help">{{ $t('权限来自平台权限库，可搜索选择；确实没有匹配时也可以直接输入权限编码。') }}</span>
            </section>

            <!-- 后端契约仍使用 capability_anchor，页面统一显示为发布依据。 -->
            <section class="form-section capability-anchor-section">
              <header><strong>{{ $t('实现与验证') }}</strong><span>{{ $t('对象与实现由系统自动维护；你只需要确认验证。业务问题与业务材料可留到发布前再补。') }}</span></header>
              <a-alert type="info" show-icon :message="$t('生效与发布口径')" :description="$t('生效只要求：作用对象（自动）、实现方式（自动）、验证通过（人工确认）。发布到服务目录时才要求业务问题与业务材料，可稍后补齐。')" />
              <div class="anchor-summary-grid">
                <div><span>{{ $t('业务问题') }}</span><strong :class="{ optional: !anchorEditor.intent }">{{ anchorEditor.intent ? $t('已填写') : $t('可选（发布前补齐）') }}</strong></div>
                <div><span>{{ $t('作用对象') }}</span><strong>{{ anchorEditor.semantic ? $t('已自动填写') : $t('待填写') }}</strong></div>
                <div><span>{{ $t('实现方式') }}</span><strong>{{ anchorEditor.implementation ? $t('已自动关联') : $t('待关联') }}</strong></div>
                <div><span>{{ $t('验证结果') }}</span><strong :class="{ warning: anchorEditor.verificationStatus !== 'passed' }">{{ verificationOptions.find(item => item.value === anchorEditor.verificationStatus)?.label || $t('待验证') }}</strong></div>
              </div>
              <div class="anchor-form-grid">
                <a-form-item :label="$t('作用对象（本体语义依据，自动）')">
                  <div class="semantic-target-card">
                    <div class="semantic-target-card__object">
                      <span>{{ $t('主对象') }}</span>
                      <a-tag color="blue">{{ objectKey }}</a-tag>
                      <span class="field-help">{{ $t('由系统按当前对象自动绑定，不需要手填。') }}</span>
                    </div>
                    <div class="semantic-target-card__attributes">
                      <div class="semantic-target-card__attributes-head">
                        <span>{{ $t('关联属性依据') }}</span>
                        <span class="field-help">{{ $t('只挑选这项能力真正读写的属性；留空也可保存。') }}</span>
                      </div>
                      <div v-if="semanticAttributeRefs.length" class="semantic-tags">
                        <a-tag
                          v-for="ref in semanticAttributeRefs"
                          :key="ref"
                          :closable="!readOnly"
                          @close="removeSemanticAttribute(ref)"
                        >
                          {{ semanticRefLabel(ref) }}
                        </a-tag>
                      </div>
                      <span v-else class="semantic-tags__empty">{{ $t('尚未关联属性依据') }}</span>
                      <a-select
                        v-if="!readOnly"
                        :value="undefined"
                        mode="combobox"
                        class="semantic-attribute-select"
                        :options="attributeOptions"
                        show-search
                        :filter-option="(input, option) => String(option?.label || '').toLowerCase().includes(String(input || '').toLowerCase())"
                        :placeholder="$t('搜索并添加关联属性，例如 total')"
                        @change="value => { if (value) appendSemanticAttribute({ value }) }"
                      />
                    </div>
                  </div>
                </a-form-item>
                <a-form-item :label="$t('实现方式（自动维护）')">
                  <div class="implementation-auto">
                    <CheckCircleOutlined v-if="anchorEditor.implementation" class="implementation-auto__ok" />
                    <span v-if="anchorEditor.implementation">{{ $t('已由系统自动关联：') }}<code>{{ anchorEditor.implementation }}</code></span>
                    <span v-else-if="implementationManagedByCode">{{ $t('代码版本发布后由系统自动关联版本与校验摘要。') }}</span>
                    <span v-else>{{ $t('在“执行方式”配置接口后自动关联；没有外部接口时可手动指定。') }}</span>
                    <a-button v-if="!readOnly && !anchorEditor.implementation && !implementationManagedByCode" type="link" size="small" @click="toggleManualImplementation">{{ manualImplementation ? $t('收起手动指定') : $t('手动指定') }}</a-button>
                  </div>
                  <div v-if="manualImplementation && !readOnly" class="anchor-implementation-fields">
                    <a-form-item :label="$t('实现类型')"><a-select :value="anchorEditor.implementationKind" :options="implementationOptions" @change="value => handleAnchorField('implementationKind', value)" /></a-form-item>
                    <a-form-item :label="$t('实现标识')"><a-input :value="anchorEditor.implementation" :placeholder="$t('例如：orders_rest 或 approve_order')" @change="event => handleAnchorField('implementation', event.target.value)" /></a-form-item>
                  </div>
                </a-form-item>
                <a-form-item :label="$t('业务问题（可选，发布前补齐即可）')">
                  <a-select :value="anchorEditor.intent || undefined" :disabled="readOnly" mode="combobox" :options="businessQuestionOptions" show-search :filter-option="(input, option) => String(option?.label || '').toLowerCase().includes(String(input || '').toLowerCase())" :placeholder="$t('从业务问题库选择，或直接输入需求描述')" @change="value => handleAnchorField('intent', value)" />
                  <span class="field-help">{{ $t('说明这个能力解决什么业务需求；发布到服务目录时会展示给消费方。') }}</span>
                </a-form-item>
                <a-form-item :label="$t('业务材料（可选，发布前补齐即可）')">
                  <a-textarea :value="anchorEditor.evidence" :disabled="readOnly" :rows="2" :placeholder="$t('例如：订单制度、接口文档、字段样本')" @change="event => handleAnchorField('evidence', event.target.value)" />
                  <div class="evidence-actions">
                    <a-button v-if="!readOnly" size="small" @click="autoFillEvidence">{{ $t('自动补充材料') }}</a-button>
                  </div>
                  <span class="field-help">{{ $t('点击“自动补充材料”会带出数据来源、接口提供方与字段样本线索，再按需修改。') }}</span>
                </a-form-item>
                <div class="anchor-implementation-fields">
                  <a-form-item :label="$t('验证状态')">
                    <a-select :value="anchorEditor.verificationStatus" :disabled="readOnly" :options="verificationOptions" @change="handleVerificationStatus" />
                    <span class="field-help">{{ $t('建议先保存，在“能力试运行”实际调用一次，再标记为已通过。') }}</span>
                  </a-form-item>
                  <a-form-item :label="$t('已验证测试用例数')"><a-input-number :value="anchorEditor.testCaseCount" :disabled="readOnly" :min="0" :precision="0" style="width: 100%" @change="value => handleAnchorField('testCaseCount', value)" /></a-form-item>
                </div>
                <a-button v-if="!readOnly && anchorEditor.verificationStatus !== 'passed'" type="link" size="small" class="mark-verified" @click="markVerified">{{ $t('我已实际验证，标记为已通过') }}</a-button>
              </div>
            </section>
          </div>
        </a-tab-pane>

        <a-tab-pane key="technical" :tab="$t('技术细节')">
          <div class="section-stack">
            <a-alert type="info" show-icon :message="$t('一般无需修改这里')" :description="$t('上面的业务表单已经覆盖常用配置。空对象表示没有额外配置；只有嵌套条件、复杂参数映射或特殊运行策略才需要展开技术契约。')" />
            <a-collapse class="advanced-collapse">
              <!-- “高级配置”仅作为内部兼容称呼，用户入口显示为技术契约。 -->
              <a-collapse-panel key="advanced" :header="$t('技术契约（可选）')">
                <a-collapse class="advanced-field-list" accordion>
                  <a-collapse-panel v-for="field in advancedFields()" :key="field" :header="advancedLabel(field)">
                    <div class="advanced-field">
                      <span class="advanced-field__help">{{ advancedHelp(field) }}</span>
                      <a-textarea v-model:value="advanced[field]" :readonly="readOnly || field === 'data_scope'" :rows="field === 'execution_binding' ? 7 : 5" spellcheck="false" @blur="parseAdvanced(field)" />
                      <span v-if="advancedErrors[field]" class="json-error">{{ advancedErrors[field] }}</span>
                      <span v-else-if="['permission_policy', 'execution_binding'].includes(field)" class="field-help">{{ $t('此处与“执行与依据”中的业务表单同步，适合处理额外的技术字段。') }}</span>
                      <details><summary>{{ $t('查看有效示例') }}</summary><pre>{{ advancedExample(field) }}</pre></details>
                    </div>
                  </a-collapse-panel>
                </a-collapse>
              </a-collapse-panel>
            </a-collapse>
          </div>
        </a-tab-pane>
      </a-tabs>

      <section class="governance-summary">
        <div><span>{{ $t('谁可以使用') }}</span><strong>{{ capabilityPermissionSummary(draft.permission_policy) }}</strong></div>
        <div><span>{{ $t('如何执行') }}</span><strong :class="{ warning: !hasExecutionBinding && !(capabilityKind === 'function' && draft.execution_mode === 'sandbox_code') }">{{ capabilityKind === 'function' && draft.execution_mode === 'sandbox_code' ? (draft.published_version_id ? $t('平台受限代码（已关联版本）') : $t('平台受限代码（待生成）')) : capabilityBindingSummary(draft.execution_binding) }}</strong></div>
        <div v-if="capabilityKind === 'function'"><span>{{ $t('可读取的数据范围') }}</span><strong>{{ capabilityDataScopeSummary(draft.data_scope, draft.purity) }}</strong></div>
      </section>

      <a-alert v-if="capabilityAnchorBlocked" type="warning" show-icon :message="$t('尚不能生效')" :description="$t('生效需要作用对象、实现方式与验证通过；业务问题与业务材料不影响生效，可在发布前补齐。')" />
      <a-alert v-else-if="actionActivationBlocked" type="warning" show-icon :message="$t('执行方式尚未完整配置')" :description="$t('\u007b0\u007d 请改为草稿保存，或在技术细节中补全已有数据来源/API 绑定。', [actionBindingHelp])" />
      <a-alert v-if="functionExecutionConflict" type="warning" show-icon :message="$t('执行方式与计算方式冲突')" :description="$t('纯计算/只读上下文 Function 由平台代码执行，不能同时保留外部 API 绑定。')" />
      <a-alert v-else-if="functionActivationBlocked" type="warning" show-icon :message="$t('Function 尚不能生效')" :description="draft.purity === 'external' ? $t('请补全只读数据来源/API 绑定。') : $t('请先在“代码与版本”中发布与当前契约一致的代码版本。')" />

      <footer class="editor-footer">
        <a-button class="footer-flow-preview" @click="flowPreviewOpen = true"><NodeIndexOutlined />{{ $t('预览执行链路') }}</a-button>
        <a-button @click="requestClose">{{ readOnly ? $t('关闭') : $t('取消') }}</a-button>
        <a-button
          v-if="!readOnly && capabilityKind === 'function' && draft.purity !== 'external'"
          :loading="saving"
          @click="save({ openCodeAfter: true })"
        >
          <CodeOutlined />{{ $t('保存并去生成代码') }} </a-button>
        <a-button v-if="!readOnly" type="primary" :loading="saving" @click="save()">{{ $t('保存') }}</a-button>
      </footer>
    </a-form>
  </a-modal>

  <OntologyCapabilityFlowModal
    v-model:open="flowPreviewOpen"
    :kind="capabilityKind"
    :capability="toCapabilityPayload()"
    :object-key="objectKey"
  />
</template>

<style scoped>
.capability-editor { max-height: 74vh; overflow-y: auto; display: grid; gap: 12px; padding-right: 6px; }
.capability-editor-tabs { min-height: 0; }
.capability-editor-tabs :deep(.ant-tabs-nav) { margin-bottom: 0; }
.capability-editor-tabs :deep(.ant-tabs-tab) { padding: 8px 12px; font-size: 12px; }
.capability-editor-tabs :deep(.ant-tabs-content-holder) { min-height: 0; }
.section-stack { display: grid; gap: 10px; min-height: 0; }
.form-section--first { padding-top: 10px; border-top: 0; }
.ai-draft-panel { display: grid; gap: 10px; padding: 13px; border: 1px solid #c8c5f2; border-radius: 7px; background: #f8f7ff; }
.ai-draft-panel__heading { display: flex; align-items: flex-start; gap: 9px; }
.ai-icon { display: grid; width: 26px; height: 26px; flex: 0 0 26px; place-items: center; border-radius: 6px; background: #5145cd; color: #fff; }
.ai-draft-panel__heading > div { display: grid; gap: 2px; }
.ai-draft-panel__heading strong { color: #312e81; font-size: 13px; }
.ai-draft-panel__heading span, .ai-draft-panel__actions > span { color: #667085; font-size: 11px; line-height: 16px; }
.ai-draft-panel__actions { display: flex; align-items: center; justify-content: space-between; gap: 12px; }
.candidate-review { display: grid; gap: 10px; padding: 12px; border: 1px solid #b8c7e8; border-radius: 7px; background: #f8faff; }
.candidate-review > header, .form-section > header { display: flex; align-items: center; justify-content: space-between; gap: 10px; }
.candidate-review > header > div { display: inline-flex; align-items: center; gap: 6px; color: #315fc6; }
.candidate-review > header span, .form-section > header span { color: #7a8495; font-size: 11px; }
.candidate-summary { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 8px 14px; }
.candidate-summary div { min-width: 0; display: grid; gap: 2px; }
.candidate-summary span, .governance-summary span { color: #7a8495; font-size: 10px; }
.candidate-summary strong, .governance-summary strong { min-width: 0; color: #344054; font-size: 11px; line-height: 16px; overflow-wrap: anywhere; }
.candidate-review__actions { display: flex; justify-content: flex-end; gap: 8px; }
.form-section { display: grid; gap: 10px; padding: 12px 0; border-top: 1px solid #e5e7eb; }
.form-section > header strong { color: #1f2937; font-size: 13px; }
.form-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 0 14px; }
.form-section :deep(.ant-form-item), .capability-editor > :deep(.ant-form-item) { margin-bottom: 0; }
.field-help { display: block; margin-top: 4px; color: #7a8495; font-size: 10px; line-height: 15px; }
.field-help.warning, .warning { color: #b54708 !important; }
.inline-help { margin-left: 8px; color: #667085; font-size: 11px; }
.section-note { margin: 0; color: #667085; font-size: 11px; }
.effect-list { display: grid; gap: 7px; }
.effect-row { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1fr) 32px; gap: 8px; align-items: center; }
.effect-row--structured { grid-template-columns: minmax(0, 1.15fr) minmax(0, 0.85fr) minmax(0, 1fr) 32px; align-items: end; padding: 8px; border: 1px solid #e6eaf0; border-radius: 6px; background: #fafbfd; }
.effect-cell { display: grid; gap: 4px; min-width: 0; }
.effect-cell label { color: #7a8495; font-size: 11px; }
.purity-options { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 8px; }
.purity-options :deep(.ant-radio-wrapper) { min-width: 0; align-items: flex-start; margin: 0; padding: 9px; border: 1px solid #e1e6ee; border-radius: 6px; }
.purity-options :deep(.ant-radio-wrapper > span:last-child) { min-width: 0; display: grid; gap: 2px; padding-inline-start: 7px; }
.purity-options strong { color: #344054; font-size: 11px; }
.purity-options span { color: #7a8495; font-size: 10px; line-height: 15px; }
.advanced-field pre { max-height: 220px; margin: 0; overflow: auto; padding: 9px; border-radius: 4px; background: #f6f7f9; color: #344054; font-family: ui-monospace, SFMono-Regular, Consolas, monospace; font-size: 10px; line-height: 16px; white-space: pre-wrap; }
.governance-summary { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 10px; padding: 11px 12px; border-top: 1px solid #e5e7eb; border-bottom: 1px solid #e5e7eb; background: #fafbfc; }
.execution-form-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 0 14px; }
.execution-section :deep(.ant-alert) { margin-bottom: 2px; }
.anchor-form-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 0 14px; }
.anchor-form-grid :deep(.ant-form-item) { margin-bottom: 10px; }
.anchor-implementation-fields { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 0 10px; }
.semantic-chips { display: flex; flex-wrap: wrap; gap: 4px; margin-top: 6px; }
.semantic-chip { cursor: pointer; margin: 0; }
.semantic-chip--disabled { cursor: not-allowed; opacity: .55; }
.semantic-target-card { display: grid; gap: 10px; width: 100%; padding: 10px 12px; border: 1px solid #dbe5f4; border-radius: 7px; background: #f8fbff; }
.semantic-target-card__object { display: flex; align-items: center; flex-wrap: wrap; gap: 8px; }
.semantic-target-card__object > span:first-child, .semantic-target-card__attributes-head > span:first-child { color: #344054; font-size: 12px; font-weight: 650; }
.semantic-target-card__attributes { display: grid; gap: 7px; }
.semantic-target-card__attributes-head { display: flex; align-items: baseline; justify-content: space-between; gap: 10px; flex-wrap: wrap; }
.semantic-tags { display: flex; flex-wrap: wrap; gap: 5px; }
.semantic-tags .ant-tag { margin: 0; }
.semantic-tags__empty { color: #98a2b3; font-size: 11px; }
.semantic-attribute-select { width: 100%; }
.implementation-auto { display: flex; align-items: center; flex-wrap: wrap; gap: 6px; padding: 8px 10px; border: 1px dashed #d4dbe6; border-radius: 5px; background: #f8fafc; color: #667085; font-size: 12px; }
.implementation-auto code { color: #344054; font-size: 12px; }
.implementation-auto__ok { color: #16704a; }
.evidence-actions { margin: 4px 0 0; }
.mark-verified { justify-self: start; padding-left: 0; }
.anchor-summary-grid .optional { color: #98a2b3; }
.capability-anchor-section { gap: 10px; }
.anchor-summary-grid { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 8px; }
.anchor-summary-grid > div { min-width: 0; display: grid; gap: 2px; padding: 8px 9px; border: 1px solid #e1e6ee; border-radius: 5px; background: #fafbfd; }
.anchor-summary-grid span { color: #7a8495; font-size: 11px; }
.anchor-summary-grid strong { color: #344054; font-size: 12px; }
.anchor-details-collapse { border-radius: 6px; }
.anchor-field-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 10px 14px; }
.anchor-field { display: grid; gap: 5px; min-width: 0; }
.anchor-field label { color: #344054; font-size: 12px; font-weight: 600; }
.anchor-field span { color: #7a8495; font-size: 10px; line-height: 15px; }
.governance-summary div { min-width: 0; display: grid; gap: 3px; }
.advanced-collapse { border-radius: 6px; }
.advanced-field-list { margin-top: 10px; }
.advanced-field-list :deep(.ant-collapse-header) { color: #344054; font-size: 12px; }
.advanced-field { display: grid; gap: 6px; padding: 2px 0 4px; }
.advanced-field__help { color: #7a8495; font-size: 10px; line-height: 15px; }
.advanced-field :deep(textarea) { font-family: ui-monospace, SFMono-Regular, Consolas, monospace; font-size: 11px; line-height: 16px; }
.advanced-field details summary { color: #315fc6; cursor: pointer; font-size: 10px; }
.json-error { color: #d92d20; font-size: 11px; }
.editor-footer { position: sticky; bottom: 0; display: flex; align-items: center; justify-content: flex-end; gap: 8px; padding: 12px 0 2px; border-top: 1px solid #e5e7eb; background: #fff; }
.footer-flow-preview { margin-right: auto; }
@media (max-width: 720px) { .form-grid, .candidate-summary, .governance-summary, .anchor-form-grid, .execution-form-grid { grid-template-columns: 1fr; }.anchor-implementation-fields { grid-template-columns: 1fr; }.anchor-summary-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }.purity-options { grid-template-columns: 1fr; }.ai-draft-panel__actions { align-items: stretch; flex-direction: column; }.ai-draft-panel__actions .ant-btn { align-self: flex-end; } }
</style>
