<script setup>
import { computed, inject, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { message as antMessage, Modal as antModal } from 'ant-design-vue'
import WorkbenchKnowledgeQuestionList from '@/views/project-workbench/WorkbenchKnowledgeQuestionList.vue'
import BusinessQuestionEvidenceChain from '@/views/project-workbench/BusinessQuestionEvidenceChain.vue'
import { keyedQuestionImportRows, matchQuestionImportReadback, questionImportSnapshot, questionSaveReceiptOutcome, runQuestionImport } from '../../adapters/question-import.mjs'
import {
  VALIDATION_BATCH_LIMIT,
  VALIDATION_POLL_FIRST_DELAY_MS,
  VALIDATION_POLL_INTERVAL_MS,
  VALIDATION_TIMEOUT_MS,
  businessValidationContext,
  captureValidationBaseline,
  evaluateValidationCompletion,
  latestValidationRecords,
  sameBusinessValidationContext,
  validationItems,
  validationQuestionId,
  validationRecordId,
  validationSummaryFromRecords,
} from '../../adapters/question-validation.mjs'

const props = defineProps({ context: { type: Object, required: true } })
const bridge = inject('gewu.modeling.ops.v1', null)
const connected = computed(() => Boolean(bridge && typeof bridge.readBusinessQuestions === 'function' && typeof bridge.saveBusinessQuestion === 'function'))
const busy = computed(() => Boolean(props.context?.busy?.value))
const requestValidation = computed(() => typeof props.context?.requestQuestionValidation === 'function' ? props.context.requestQuestionValidation : null)
const requestExtraction = computed(() => typeof props.context?.requestQuestionExtraction === 'function' ? props.context.requestQuestionExtraction : null)
const validationContext = computed(() => businessValidationContext(props.context?.nativeModelContext, props.context?.nativeOntologyModel))
const ontologyId = computed(() => Number(props.context?.nativeModelContext?.value?.ontologyId || 0))
const projectId = computed(() => Number(props.context?.nativeModelContext?.value?.projectId || 0))
const contextKey = computed(() => {
  const context = validationContext.value
  return context
    ? `p${context.projectId}:o${context.ontologyId}:v${context.businessVersion}`
    : `p${projectId.value}:o${ontologyId.value}:unready`
})
const items = ref([])
const loading = ref(false)
const saving = ref(false)
const importing = ref(false)
const askingValidation = ref(false)
const pendingValidationRefresh = ref(false)
const validationOutcome = ref('idle')
const validationProgress = ref({ completed: 0, total: 0 })
const validationReviewMessage = ref('')
const validationTargetIds = ref([])
const validationById = ref({})
const validationSummary = ref('')
const activeQuestionId = ref('')
const selectedKey = ref('')
const selectedIds = ref([])
const detailOpen = ref(false)
const batchOpen = ref(false)
const editorOpen = ref(false)
const importOpen = ref(false)
const importText = ref('')
const importOutcomes = ref({})
const importBatchId = ref('')
const importStates = reactive(new Map())
const verifyingImportKeys = reactive(new Map())
let loadSequence = 0
let validationSequence = 0
let validationRunToken = 0
let validationPollTimer = null
let contextGeneration = 0
let importRunToken = 0
let saveQuestionToken = 0

const editor = reactive({
  question_id: '',
  title: '',
  question_text: '',
  question_set_name: '',
  question_type: 'analysis',
  complexity_level: 'professional',
  scenario_type: '运营',
  priority: 'medium',
  expected_entities: '',
  expected_relations: '',
  expected_attributes: '',
  notes: '',
})

const validationLabels = {
  answerable: '可回答',
  partially_answerable: '部分可回答',
  partial: '部分可回答',
  not_answerable: '不可回答',
  unanswerable: '不可回答',
  ambiguous: '口径不清',
  not_validated: '未验证',
  unverified: '未验证',
  pending: '未验证',
}

function text(value) {
  return String(value ?? '').trim()
}

function listValue(value) {
  if (Array.isArray(value)) return value.map(text).filter(Boolean)
  return text(value).split(/[，,;；\n]+/).map(text).filter(Boolean)
}

function safePayload(payload) {
  // dgRequest unwraps BaseResponse already; keep the fallback for transport variants.
  return payload?.data && typeof payload.data === 'object' ? payload.data : payload
}

function validationState(row = {}) {
  const id = text(row.question_id)
  const state = text(validationById.value[id]?.validation_status)
    || text(row.validation_status)
    || text(row.validationStatus)
    || 'not_validated'
  return ['not_validated', 'unverified', 'pending', 'processing', 'running', 'failed', 'error'].includes(state.toLowerCase())
    ? 'not_validated' : state.toLowerCase()
}

function validationLabel(row = {}) {
  const state = validationState(row)
  return validationLabels[state] || validationLabels[row.status_label] || text(row.status_label) || '未验证'
}

function validationSummaryText(summary = {}) {
  return `本次校验已完成并回读确认：共 ${Number(summary.total ?? 0)} 条，可回答 ${Number(summary.answerable ?? 0)}，部分可回答 ${Number(summary.partially_answerable ?? 0)}，不可回答 ${Number(summary.not_answerable ?? 0)}，口径不清 ${Number(summary.ambiguous ?? 0)}`
}

const pendingProgressText = computed(() => {
  const { completed, total } = validationProgress.value
  if (total > 0) return `已回读确认 ${completed}/${total} 条；仍有 ${Math.max(0, total - completed)} 条待核对，当前不能判定校验完成。`
  return '已提交校验请求，正在等待格物助手处理并保存结果；当前不视为校验完成。'
})
const validationNotice = computed(() => {
  if (validationOutcome.value === 'complete') return validationSummary.value || '本次校验已完成并回读确认。'
  if (validationOutcome.value === 'review') return validationReviewMessage.value || '待核对：无法证明本次校验全部完成，请刷新结果核对，不要重复提交。'
  if (pendingValidationRefresh.value) return pendingProgressText.value
  return '校验由格物助手读取当前本体后保存结果。'
})
const validationAlertType = computed(() => validationOutcome.value === 'complete' ? 'success' : validationOutcome.value === 'review' ? 'warning' : 'info')
const activeValidationInAttempt = computed(() => !validationTargetIds.value.length
  || validationTargetIds.value.includes(text(activeQuestionId.value)))
const detailValidationAlertType = computed(() => activeValidationInAttempt.value ? validationAlertType.value : 'info')
const detailValidationAlertTitle = computed(() => activeValidationInAttempt.value ? validationAlertTitle.value : '校验由格物助手处理')
const detailValidationNotice = computed(() => activeValidationInAttempt.value ? validationNotice.value : '校验由格物助手读取当前本体后保存结果。')
const validationAlertTitle = computed(() => {
  if (validationOutcome.value === 'complete') return '本次校验已完成'
  if (validationOutcome.value === 'review') return '待核对'
  if (pendingValidationRefresh.value) return '校验请求已提交，尚未确认全部完成'
  return '校验由格物助手处理'
})

const displayQuestions = computed(() => items.value.map(row => {
  const validation = validationById.value[text(row.question_id)] || {}
  const state = validationState(row)
  return {
    ...row,
    validation_status: validation.validation_status || row.validation_status || row.validationStatus || 'not_validated',
    status_label: validation.status_label || row.status_label || validationLabels[state] || '未验证',
  }
}))

const activeQuestion = computed(() => items.value.find(row => text(row.question_id) === text(activeQuestionId.value)) || null)
const activeValidation = computed(() => validationById.value[text(activeQuestionId.value)] || {})
const activeEvidence = computed(() => evidenceChainFor(activeValidation.value, activeQuestion.value))
const activeRequirements = computed(() => {
  if (Object.keys(activeValidation.value || {}).length) return []
  const question = activeQuestion.value || {}
  const values = value => Array.isArray(value) ? value.map(text).filter(Boolean) : listValue(value)
  return [
    { key: 'objects', label: '待验证对象', values: values(question.expected_entities ?? question.expectedEntities) },
    { key: 'relationships', label: '待验证关系', values: values(question.expected_relations ?? question.expectedRelations) },
    { key: 'attributes', label: '待验证字段', values: values(question.expected_attributes ?? question.expectedAttributes) },
  ].filter(group => group.values.length)
})
function evidenceChainFor(validation = {}, question = {}) {
  const evidencePath = Array.isArray(validation.evidence_path)
    ? validation.evidence_path
    : Array.isArray(question?.evidence_path) ? question.evidence_path : []
  const modelGraph = props.context?.nativeOntologyModel?.value?.graph
    || props.context?.nativeOntologyModel?.value?.model_json
    || {}
  const relationshipRows = Array.isArray(modelGraph.relationships) ? modelGraph.relationships : []
  const relationMap = {}
  for (const relation of relationshipRows) {
    const key = relation?.relationship_key || relation?.relation_key || relation?.edge_name || ''
    if (key) relationMap[key] = relation
  }
  const objects = evidencePath.filter(item => item?.type === 'object' || (item?.entity && !item?.attribute && !item?.relation))
  const attributes = evidencePath.filter(item => item?.type === 'attribute' || item?.attribute)
  const relations = evidencePath.filter(item => item?.type === 'relationship' || item?.relation)
  const nodes = []
  const edges = []
  const seen = new Set()
  for (const item of objects) {
    const id = item.entity || item.key || item.title || ''
    if (!id || seen.has(id)) continue
    seen.add(id)
    nodes.push({ id, kind: 'object', label: item.title || item.entity || id, entity: item.entity, status: item.status === 'missing' ? 'missing' : 'supported' })
  }
  for (const item of attributes) {
    const id = [item.entity, item.attribute].filter(Boolean).join('.') || item.title || ''
    if (!id || seen.has(id)) continue
    seen.add(id)
    nodes.push({ id, kind: 'attribute', label: item.title || item.attribute || id, entity: item.entity, attribute: item.attribute, status: item.status === 'missing' ? 'missing' : 'supported' })
    if (item.entity) edges.push({ from: item.entity, to: id, label: item.title || '统计字段', kind: 'attribute' })
  }
  for (const item of relations) {
    const relation = relationMap[item.relation] || {}
    const from = item.from_class || relation.from_class || relation.source_class || relation.from_entity || ''
    const to = item.to_class || relation.to_class || relation.target_class || relation.to_entity || ''
    if (from && to) edges.push({ from, to, label: item.title || item.relation || '', relation: item.relation, kind: 'relationship', status: item.status === 'missing' ? 'missing' : 'supported' })
  }
  return {
    nodes,
    edges,
    summary: { objectCount: objects.length, attributeCount: attributes.length, relationCount: relations.length },
  }
}

function isCurrentContext(expectedKey, expectedGeneration) {
  return expectedKey === contextKey.value && expectedGeneration === contextGeneration
}

function isAttemptCurrent(attempt) {
  return Boolean(attempt && attempt.token === validationRunToken
    && sameBusinessValidationContext(attempt.context, validationContext.value)
    && attempt.generation === contextGeneration)
}

function clearValidationPoll() {
  if (validationPollTimer !== null) clearTimeout(validationPollTimer)
  validationPollTimer = null
}

function resetValidationForContext() {
  clearValidationPoll()
  validationRunToken += 1
  validationSequence += 1
  validationById.value = {}
  validationSummary.value = ''
  validationOutcome.value = 'idle'
  validationProgress.value = { completed: 0, total: 0 }
  validationReviewMessage.value = ''
  validationTargetIds.value = []
  pendingValidationRefresh.value = false
  askingValidation.value = false
}

function reconcileImportContext() {
  importRunToken += 1
  verifyingImportKeys.clear()
  importing.value = false
  importOpen.value = false
  importText.value = ''
  importOutcomes.value = {}
  importBatchId.value = ''
}

async function refreshValidations({ context = validationContext.value } = {}) {
  const bound = context
  const sequence = ++validationSequence
  if (!connected.value || typeof bridge.readQuestionValidations !== 'function' || !bound) {
    return { ok: false, reason: 'unavailable' }
  }
  try {
    const payload = safePayload(await bridge.readQuestionValidations({ ontology_version_id: bound.ontologyId }))
    if (sequence !== validationSequence || !sameBusinessValidationContext(bound, validationContext.value)) {
      return { ok: false, stale: true }
    }
    const rawItems = validationItems(payload)
    if (!rawItems) throw new Error('验证结果回读格式不完整')
    for (const item of rawItems) {
      if (!item || typeof item !== 'object' || !validationQuestionId(item) || !validationRecordId(item)) {
        throw new Error('验证结果包含不可识别记录')
      }
    }
    validationById.value = latestValidationRecords(payload)
    return { ok: true, payload, records: validationById.value }
  } catch (error) {
    return { ok: false, error }
  }
}

async function load() {
  if (!connected.value) return
  const sequence = ++loadSequence
  const boundKey = contextKey.value
  const boundGeneration = contextGeneration
  loading.value = true
  try {
    // Read every page through the owner bridge. The bridge follows the server's
    // authoritative total and deduplicates repeated rows; do not cap this list
    // at the old 200-row preview.
    const payload = safePayload(await bridge.readBusinessQuestions())
    if (sequence !== loadSequence || !isCurrentContext(boundKey, boundGeneration)) return
    const seen = new Set()
    items.value = (Array.isArray(payload?.items) ? payload.items : []).filter(row => {
      const id = text(row?.question_id ?? row?.questionId ?? row?.id)
      if (!id) return true
      if (seen.has(id)) return false
      seen.add(id)
      return true
    })
    const ids = new Set(items.value.map(row => text(row.question_id)).filter(Boolean))
    selectedIds.value = selectedIds.value.filter(id => ids.has(id))
    if (activeQuestionId.value && !ids.has(activeQuestionId.value)) {
      activeQuestionId.value = ''
      selectedKey.value = ''
    }
    if (validationContext.value) await refreshValidations({ context: validationContext.value })
  } catch (error) {
    if (sequence === loadSequence && isCurrentContext(boundKey, boundGeneration)) {
      antMessage.error('业务问题读取失败：' + (error?.message || '请刷新后重试'))
    }
  } finally {
    if (sequence === loadSequence) loading.value = false
  }
}
function openCreate() {
  Object.assign(editor, {
    question_id: '', title: '', question_text: '', question_set_name: '', question_type: 'analysis',
    complexity_level: 'professional', scenario_type: '运营', priority: 'medium',
    expected_entities: '', expected_relations: '', expected_attributes: '', notes: '',
  })
  editorOpen.value = true
}

function openEdit(row = {}) {
  Object.assign(editor, {
    question_id: text(row.question_id ?? row.questionId),
    title: text(row.title),
    question_text: text(row.question_text ?? row.questionText ?? row.question ?? row.text),
    question_set_name: text(row.question_set_name),
    question_type: text(row.question_type) || 'analysis',
    complexity_level: text(row.complexity_level) || 'professional',
    scenario_type: text(row.scenario_type) || '运营',
    priority: text(row.priority) || 'medium',
    expected_entities: listValue(row.expected_entities).join('，'),
    expected_relations: listValue(row.expected_relations).join('，'),
    expected_attributes: listValue(row.expected_attributes).join('，'),
    notes: text(row.notes),
  })
  editorOpen.value = true
}

function getImportState(key = contextKey.value) {
  let state = importStates.get(key)
  if (!state) {
    state = reactive({
      text: '',
      outcomes: {},
      batchId: `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 8)}`,
      lastRunToken: 0,
    })
    importStates.set(key, state)
  }
  return state
}

function openImport() {
  const state = getImportState(contextKey.value)
  importText.value = state.text
  importOutcomes.value = { ...state.outcomes }
  importBatchId.value = state.batchId
  importOpen.value = true
}

function newImportBatchId() {
  return `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 8)}`
}

const keyedImportEntries = computed(() => keyedQuestionImportRows(requirementCardItems(importText.value)))
const unknownImportEntries = computed(() => Object.entries(importOutcomes.value || {})
  .filter(([, outcome]) => outcome?.state === 'unknown')
  .map(([key, outcome]) => ({ key, outcome, current: keyedImportEntries.value.find(entry => entry.key === key) || null })))
const importUnknownCount = computed(() => unknownImportEntries.value.length)
const importSavedCount = computed(() => keyedImportEntries.value.filter(entry => importOutcomes.value[entry.key]?.state === 'saved').length)
const importFailedCount = computed(() => Object.values(importOutcomes.value || {}).filter(outcome => outcome?.state === 'failed').length)

function importOutcomeText(key) {
  const outcome = importOutcomes.value[key]
  if (!outcome) return '尚未保存'
  if (outcome.state === 'saved') return '已保存（再次重试将跳过）'
  if (outcome.state === 'failed') return '明确失败（可重试）'
  if (outcome.state === 'unknown') return outcome.conflict ? '结果冲突，待核对' : '结果未知，待核对'
  return '状态待核对'
}

function importEntryLabel(entry) {
  if (entry?.row) return text(entry.row.title) || text(entry.row.question_text).slice(0, 80) || entry.key
  return entry?.outcome?.label || entry?.key || '未知问题'
}

function importOutcomeContextMatches(outcome, bound = validationContext.value) {
  return Boolean(outcome?.snapshot && outcome?.context && bound && sameBusinessValidationContext(outcome.context, bound))
}

function sameImportSnapshot(entry, outcome) {
  if (!entry?.row || !outcome?.snapshot) return false
  return JSON.stringify(questionImportSnapshot(entry.row)) === JSON.stringify(outcome.snapshot)
}

function isSafeFailedImport(entry, outcomes = importOutcomes.value) {
  const outcome = outcomes?.[entry?.key]
  return outcome?.state === 'failed' && importOutcomeContextMatches(outcome) && sameImportSnapshot(entry, outcome)
}

function startNewImportBatch() {
  if (importing.value) {
    antMessage.warning('当前批次正在提交或核对，请等待本次结果完成后再开始新批次。')
    return
  }
  const state = getImportState(contextKey.value)
  if (Object.values(state.outcomes || {}).some(outcome => outcome?.state === 'unknown')) {
    antMessage.warning('当前批次仍有结果未知或冲突的行；请逐条通过可信回读确认已写入，或本人明确确认未保存后再开始新批次。未知项不会被自动重试。')
    return
  }
  const boundKey = contextKey.value
  const boundGeneration = contextGeneration
  const boundBatchId = state.batchId
  antModal.confirm({
    title: '开始新批次',
    content: '仅清空当前上下文的需求卡文本与行级保存结果；已写入业务问题的数据不会被删除。确定开始新批次吗？',
    okText: '开始新批次',
    cancelText: '取消',
    onOk() {
      if (!isCurrentContext(boundKey, boundGeneration) || !importOpen.value || importing.value
          || state.batchId !== boundBatchId || getImportState(boundKey) !== state
          || Object.values(state.outcomes || {}).some(outcome => outcome?.state === 'unknown')) return false
      state.text = ''
      state.outcomes = {}
      state.batchId = newImportBatchId()
      importText.value = ''
      importOutcomes.value = {}
      importBatchId.value = state.batchId
      return true
    },
  })
}
function editorPayload() {
  const payload = {
    title: text(editor.title),
    question_text: text(editor.question_text),
    question_type: text(editor.question_type) || 'analysis',
    complexity_level: text(editor.complexity_level) || 'professional',
    scenario_type: text(editor.scenario_type) || '运营',
    priority: text(editor.priority) || 'medium',
  }
  if (editor.question_id) payload.question_id = editor.question_id
  if (!editor.question_id && text(editor.question_set_name)) payload.question_set_name = text(editor.question_set_name)
  if (text(editor.notes)) payload.notes = text(editor.notes)
  for (const key of ['expected_entities', 'expected_relations', 'expected_attributes']) {
    const values = listValue(editor[key])
    if (values.length) payload[key] = values
  }
  return payload
}

async function saveQuestion() {
  if (saving.value || !connected.value) return
  const payload = editorPayload()
  if (!payload.title || !payload.question_text) {
    antMessage.warning('请填写业务问题标题和问题正文')
    return
  }
  const boundContextKey = contextKey.value
  const boundGeneration = contextGeneration
  const boundProjectId = validationContext.value?.projectId || projectId.value
  const token = ++saveQuestionToken
  saving.value = true
  try {
    const receipt = await bridge.saveBusinessQuestion(payload)
    if (token !== saveQuestionToken || !isCurrentContext(boundContextKey, boundGeneration)) return
    const verification = questionSaveReceiptOutcome(payload, receipt, { projectId: boundProjectId })
    if (verification.state !== 'saved') {
      antMessage.warning('保存结果待核对：' + verification.message)
      return
    }
    editorOpen.value = false
    antMessage.success(editor.question_id ? '业务问题已更新' : '业务问题已保存')
    await load()
  } catch (error) {
    if (token === saveQuestionToken && isCurrentContext(boundContextKey, boundGeneration)) {
      antMessage.error('保存业务问题失败：' + (error?.message || '请稍后重试'))
    }
  } finally {
    if (token === saveQuestionToken) saving.value = false
  }
}

function normalizedCardItem(raw = {}) {
  const question = text(raw.question_text ?? raw.questionText ?? raw.question ?? raw.text)
  const rawTitle = text(raw.title ?? raw.name ?? raw.question_title)
  if (!question && !rawTitle) return null
  const item = { title: rawTitle || question.slice(0, 80), question_text: question || rawTitle }
  const questionId = text(raw.question_id ?? raw.questionId)
  if (questionId) item.question_id = questionId
  for (const key of ['question_set_id', 'question_set_ref', 'question_set_name', 'scenario_type', 'question_type', 'complexity_level', 'priority', 'notes']) {
    if (text(raw[key])) item[key] = text(raw[key])
  }
  for (const key of ['expected_entities', 'expected_relations', 'expected_attributes', 'expected_datasources']) {
    const values = listValue(raw[key])
    if (values.length) item[key] = values
  }
  return item
}

function requirementCardItems(source) {
  const raw = text(source)
  if (!raw) return []
  try {
    const parsed = JSON.parse(raw)
    const rows = Array.isArray(parsed) ? parsed
      : Array.isArray(parsed?.questions) ? parsed.questions
        : parsed && typeof parsed === 'object' ? [parsed] : []
    return rows.map(normalizedCardItem).filter(Boolean)
  } catch {
    return raw.split(/\r?\n/).map(line => text(line.replace(/^(?:[-*+]|\d+[.)、])\s*/, ''))).filter(Boolean)
      .map(line => {
        const parts = line.split(/\s*[|\t]\s*/).map(text).filter(Boolean)
        if (!parts.length) return null
        const item = { title: parts[0].slice(0, 255), question_text: parts[1] || parts[0] }
        if (parts[2]) item.scenario_type = parts[2]
        if (parts[3]) item.priority = parts[3]
        return item
      }).filter(Boolean)
  }
}

function acknowledgeUnknownImport(key) {
  const state = getImportState(contextKey.value)
  const outcome = state.outcomes?.[key]
  if (outcome?.state !== 'unknown') return
  const boundKey = contextKey.value
  const boundGeneration = contextGeneration
  const boundBatchId = state.batchId
  antModal.confirm({
    title: '本人确认未保存后允许重试',
    content: `请先刷新业务问题清单并人工核对「${importEntryLabel({ outcome })}」。只有你明确确认该行未写入后，才会解除未知并允许本次重试；平台不会自动重试未知项。`,
    okText: '本人确认未保存',
    cancelText: '取消',
    onOk() {
      if (!isCurrentContext(boundKey, boundGeneration) || !importOpen.value
          || state.batchId !== boundBatchId || state.outcomes?.[key] !== outcome) return false
      state.outcomes = {
        ...state.outcomes,
        [key]: { ...outcome, state: 'failed', message: '本人已明确核对未保存，允许重试', verifiedBy: 'user-unsaved', verifiedAt: new Date().toISOString() },
      }
      importOutcomes.value = { ...state.outcomes }
      return true
    },
  })
}

async function verifyUnknownImportSaved(key) {
  if (verifyingImportKeys.has(key)) return
  const state = getImportState(contextKey.value)
  const outcome = state.outcomes?.[key]
  if (outcome?.state !== 'unknown') return
  const boundContext = validationContext.value ? { ...validationContext.value } : null
  if (!boundContext || !importOutcomeContextMatches(outcome, boundContext)) {
    antMessage.warning('该未知项缺少同上下文、同业务版本的原提交快照，不能自动证明已写入；请保持待核对，并人工核对当前清单。')
    return
  }
  if (typeof bridge?.readBusinessQuestions !== 'function') {
    antMessage.warning('当前入口没有可信回读能力，无法确认已写入；请保持待核对，不要重复提交。')
    return
  }
  const boundKey = contextKey.value
  const boundGeneration = contextGeneration
  const boundBatchId = state.batchId
  const verifyToken = Symbol(key)
  verifyingImportKeys.set(key, verifyToken)
  let payload
  try {
    payload = safePayload(await bridge.readBusinessQuestions())
  } catch (error) {
    if (isCurrentContext(boundKey, boundGeneration)) {
      antMessage.warning('无法完成可信回读核对（可能无权限或读取失败）：' + (error?.message || '请稍后重试') + '；该行保持待核对，不会自动重试。')
    }
    return
  } finally {
    if (verifyingImportKeys.get(key) === verifyToken) verifyingImportKeys.delete(key)
  }
  if (!isCurrentContext(boundKey, boundGeneration) || !importOpen.value
      || state.batchId !== boundBatchId || state.outcomes?.[key] !== outcome) return
  if (!payload || !Array.isArray(payload.items)) {
    antMessage.warning('可信回读格式不完整，不能确认已写入；该行保持待核对，不会自动重试。')
    return
  }
  const match = matchQuestionImportReadback(outcome.snapshot, payload.items, boundContext)
  if (match.state === 'ambiguous') {
    antMessage.warning('可信回读出现多条或字段不完整的匹配，存在歧义；该行保持待核对，不会自动标记已保存或重发。')
    return
  }
  if (match.state !== 'verified') {
    antMessage.warning('可信回读未找到与原提交快照和项目上下文一致的唯一问题编号，不能确认已写入；如核对未保存，请走“本人确认未保存”核对。')
    return
  }
  const outcomes = state.outcomes || {}
  const knownSavedIds = new Set(Object.entries(outcomes)
    .filter(([otherKey, other]) => otherKey !== key && other?.state === 'saved' && other?.questionId)
    .map(([, other]) => other.questionId))
  if (knownSavedIds.has(match.questionId)) {
    antMessage.warning(`可信回读问题编号 ${match.questionId} 已被本批次另一行占用，存在歧义；该行保持待核对。`)
    return
  }
  const sameSnapshotOther = Object.entries(outcomes).some(([otherKey, other]) => otherKey !== key
    && other?.state === 'unknown' && other?.snapshot
    && JSON.stringify(other.snapshot) === JSON.stringify(outcome.snapshot))
  if (sameSnapshotOther) {
    antMessage.warning('本批次还有另一条未知行具有相同的原提交快照，无法确认该真实问题编号归属；存在歧义，请保持待核对。')
    return
  }
  antModal.confirm({
    title: '按可信回读确认已保存',
    content: `当前仍在原项目、本体与业务版本上下文，可信回读找到真实问题编号 ${match.questionId}，且原提交快照字段一致。确认该行已写入？确认后仅标记已保存，不会重发、改写或自动处理其他行。`,
    okText: '确认已保存',
    cancelText: '取消',
    onOk() {
      if (!isCurrentContext(boundKey, boundGeneration) || !importOpen.value
          || state.batchId !== boundBatchId || state.outcomes?.[key] !== outcome) return false
      if (state.outcomes?.[key]?.state !== 'unknown') return false
      const alreadyTaken = Object.entries(state.outcomes || {}).some(([otherKey, other]) => otherKey !== key
        && other?.state === 'saved' && other?.questionId === match.questionId)
      if (alreadyTaken) {
        antMessage.warning(`可信回读问题编号 ${match.questionId} 已被本批次另一行确认，存在歧义；该行保持待核对。`)
        return false
      }
      state.outcomes = {
        ...state.outcomes,
        [key]: { ...outcome, state: 'saved', questionId: match.questionId, verifiedBy: 'user-readback', verifiedAt: new Date().toISOString() },
      }
      importOutcomes.value = { ...state.outcomes }
      antMessage.success(`已按可信回读确认业务问题 ${match.questionId} 已保存；本行不会重发`)
      return true
    },
  })
}

async function runImportEntries(keyedRows, { scopeNote = '' } = {}) {
  if (importing.value || !connected.value || !Array.isArray(keyedRows) || !keyedRows.length) return
  const boundContext = validationContext.value ? { ...validationContext.value } : null
  if (!boundContext) {
    antMessage.warning('当前本体或业务版本尚未核实，不能提交导入保存')
    return
  }
  const boundKey = contextKey.value
  const boundGeneration = contextGeneration
  const state = getImportState(boundKey)
  const boundBatchId = state.batchId
  const runToken = ++importRunToken
  state.lastRunToken = runToken
  importing.value = true
  const canContinue = () => runToken === importRunToken && isCurrentContext(boundKey, boundGeneration) && state.batchId === boundBatchId
  try {
    const result = await runQuestionImport(keyedRows, state.outcomes, row => bridge.saveBusinessQuestion(row), {
      canContinue,
      contextSnapshot: boundContext,
    })
    if (!canContinue() || state.lastRunToken !== runToken) return
    state.outcomes = result.outcomes
    importOutcomes.value = { ...state.outcomes }
    const allUnknown = Object.values(state.outcomes || {}).filter(outcome => outcome?.state === 'unknown').length
    const currentFailed = keyedImportEntries.value.filter(entry => state.outcomes?.[entry.key]?.state === 'failed').length
    if (allUnknown) {
      const failedNote = currentFailed ? `另有 ${currentFailed} 条明确失败行可安全重试；` : ''
      antMessage.warning(`本次已保存 ${result.savedThisAttempt} 条；当前批次仍有 ${allUnknown} 条保存结果未知或冲突，不能判定为失败或成功。请逐条做“可信回读核对已写入”或“本人确认未保存”；未知项不会自动重试。` + failedNote + scopeNote)
      return
    }
    if (currentFailed) {
      const totalSaved = keyedImportEntries.value.filter(entry => state.outcomes?.[entry.key]?.state === 'saved').length
      antMessage.error(`本次已保存 ${result.savedThisAttempt} 条（累计 ${totalSaved} 条），另有 ${currentFailed} 条保存失败。再次点击将跳过已成功项，只重试明确失败项。`)
      return
    }
    importOpen.value = false
    antMessage.success(result.savedThisAttempt
      ? `已保存 ${result.savedThisAttempt} 条需求卡业务问题`
      : '已保存项全部跳过；本次没有重复保存')
  } catch (error) {
    if (canContinue()) {
      antMessage.error('批量保存未完成，当前结果不能判定为成功。请刷新业务问题清单核对；已成功项不会重复保存，未知项不会自动重试：' + (error?.message || '请稍后重试'))
    }
  } finally {
    if (runToken === importRunToken) importing.value = false
    if (canContinue()) await load()
  }
}

async function retryFailedImport(key) {
  if (importing.value || !connected.value) return
  const state = getImportState(contextKey.value)
  const entry = keyedImportEntries.value.find(item => item.key === key)
  const outcome = state.outcomes?.[key]
  if (!entry || outcome?.state !== 'failed') {
    antMessage.info('该行已不在当前文本或已不是明确失败状态，未提交重试。')
    return
  }
  if (!importOutcomeContextMatches(outcome) || !sameImportSnapshot(entry, outcome)) {
    antMessage.warning('该明确失败行的内容或上下文已经变化，当前不能安全重试改写变体；请先核对原批次或解除未知项。')
    return
  }
  await runImportEntries([entry], { scopeNote: '本次仅重试该内容未变的明确失败行；未知项和新行未提交。' })
}

async function saveRequirementCard() {
  if (importing.value || !connected.value) return
  const rows = requirementCardItems(importText.value)
  if (!rows.length) {
    antMessage.warning('没有识别到可保存的业务问题，请粘贴 JSON 数组或每行「标题 | 问题正文」')
    return
  }
  if (!validationContext.value) {
    antMessage.warning('当前本体或业务版本尚未核实，不能提交导入保存')
    return
  }
  const state = getImportState(contextKey.value)
  state.text = importText.value
  const keyedRows = keyedQuestionImportRows(rows)
  const unresolved = Object.entries(state.outcomes || {}).filter(([, outcome]) => outcome?.state === 'unknown')
  if (unresolved.length) {
    const safeFailed = keyedRows.filter(entry => isSafeFailedImport(entry, state.outcomes))
    if (!safeFailed.length) {
      antMessage.warning(`当前批次还有 ${unresolved.length} 条保存结果未知或冲突；没有内容未变的明确失败行可安全重试。不会提交新行或未知行的改写变体，请先逐条可信回读核对已写入或本人确认未保存。`)
      return
    }
    await runImportEntries(safeFailed, { scopeNote: `未知项未解除，本次只重试了 ${safeFailed.length} 条内容未变的明确失败行；新行或改写变体未提交。` })
    return
  }
  await runImportEntries(keyedRows)
}

function scheduleValidationResultPoll(attempt) {
  const poll = async () => {
    if (!isAttemptCurrent(attempt)) return
    const readback = await refreshValidations({ context: attempt.context })
    if (!isAttemptCurrent(attempt)) return
    if (!readback.ok) {
      if (Date.now() >= attempt.deadline) {
        validationOutcome.value = 'review'
        validationReviewMessage.value = '待核对：校验结果暂时无法回读，不能证明本次校验完成；请刷新结果核对，不要重复提交。'
        pendingValidationRefresh.value = false
        antMessage.warning(validationReviewMessage.value)
        return
      }
      validationPollTimer = setTimeout(poll, VALIDATION_POLL_INTERVAL_MS)
      return
    }
    const progress = evaluateValidationCompletion({
      payload: readback.payload,
      context: attempt.context,
      expectedIds: attempt.expectedIds,
      baseline: attempt.baseline,
      submittedAtMs: attempt.submittedAtMs,
    })
    if (!isAttemptCurrent(attempt)) return
    validationProgress.value = { completed: progress.completedIds.length, total: attempt.expectedIds.length }
    if (progress.complete) {
      pendingValidationRefresh.value = false
      validationOutcome.value = 'complete'
      validationReviewMessage.value = ''
      validationById.value = { ...validationById.value, ...progress.completedRecords }
      validationSummary.value = validationSummaryText(validationSummaryFromRecords(progress.completedRecords))
      antMessage.success(`本次业务问题校验已完成并回读确认 ${attempt.expectedIds.length} 条结果`)
      return
    }
    if (progress.partial) {
      validationOutcome.value = 'pending'
      validationProgress.value = { completed: progress.completedIds.length, total: attempt.expectedIds.length }
    }
    if (Date.now() >= attempt.deadline) {
      pendingValidationRefresh.value = false
      validationOutcome.value = 'review'
      validationReviewMessage.value = progress.partial
        ? `待核对：只确认 ${progress.completedIds.length}/${attempt.expectedIds.length} 条本轮新结果，其余未完成或不可判定；请刷新结果核对，不要重复提交。`
        : '待核对：等待时间内没有收到可证明本轮完成的新验证记录，不能视为校验完成；请刷新结果核对，不要重复提交。'
      antMessage.warning(validationReviewMessage.value)
      return
    }
    validationPollTimer = setTimeout(poll, VALIDATION_POLL_INTERVAL_MS)
  }
  clearValidationPoll()
  validationPollTimer = setTimeout(poll, VALIDATION_POLL_FIRST_DELAY_MS)
}

async function validateSelected(questionIds = selectedIds.value) {
  const expectedIds = [...new Set((Array.isArray(questionIds) ? questionIds : []).map(text).filter(Boolean))]
  if (!expectedIds.length) { antMessage.warning('请先选择要校验的业务问题'); return }
  if (expectedIds.length > VALIDATION_BATCH_LIMIT) {
    antMessage.warning(`单次最多校验 ${VALIDATION_BATCH_LIMIT} 条业务问题，请减少选择；不会自动裁剪。`)
    return
  }
  const bound = validationContext.value
  if (!bound) { antMessage.warning('当前本体或业务版本尚未核实，不能发起校验'); return }
  if (pendingValidationRefresh.value) { antMessage.info('已提交的校验仍在等待保存结果，请勿重复提交'); return }
  if (!requestValidation.value) { antMessage.warning('当前入口尚未连接格物助手，无法发起本体校验'); return }
  if (busy.value) { antMessage.warning('当前会话正在处理，请完成后再发起校验'); return }
  const token = ++validationRunToken
  const generation = contextGeneration
  const attemptContext = { ...bound }
  const attemptBase = { token, generation, context: attemptContext, expectedIds }
  askingValidation.value = true
  pendingValidationRefresh.value = false
  validationOutcome.value = 'idle'
  validationTargetIds.value = [...expectedIds]
  validationProgress.value = { completed: 0, total: expectedIds.length }
  validationReviewMessage.value = ''
  validationSummary.value = ''
  try {
    const baselineRead = await refreshValidations({ context: attemptContext })
    if (!isAttemptCurrent({ ...attemptBase, token })) return
    if (!baselineRead.ok || baselineRead.stale) {
      antMessage.warning('无法读取提交前验证基线，未发送校验请求，不能判定本轮校验完成')
      return
    }
    const baseline = captureValidationBaseline(baselineRead.payload, attemptContext, expectedIds)
    if (!baseline) {
      antMessage.warning('提交前验证基线不完整，未发送校验请求，不能判定本轮校验完成')
      return
    }
    const rows = items.value.filter(row => expectedIds.includes(text(row.question_id)))
    const submittedAtMs = Date.now()
    const started = await requestValidation.value(expectedIds, rows)
    if (!isAttemptCurrent({ ...attemptBase, token })) return
    const submitted = started !== false && started != null && !(typeof started === 'object' && started.submitted === false)
    if (!submitted) {
      const detail = started && typeof started === 'object' ? text(started.message) : ''
      antMessage.warning(`校验请求尚未提交：${detail || '请先完成当前对话、回答待确认问题或检查连接后重试'}`)
      return
    }
    const runId = typeof started === 'string' ? started : text(started?.runId ?? started?.id ?? '')
    const attempt = { ...attemptBase, baseline, submittedAtMs, runId: runId || null, deadline: Date.now() + VALIDATION_TIMEOUT_MS }
    pendingValidationRefresh.value = true
    validationOutcome.value = 'pending'
    antMessage.info('已提交业务问题校验，正在等待格物助手处理并保存结果')
    scheduleValidationResultPoll(attempt)
  } catch (error) {
    if (isAttemptCurrent({ ...attemptBase, token })) {
      validationOutcome.value = 'review'
      validationReviewMessage.value = '待核对：校验请求失败，不能视为校验完成；请核对当前问题清单，不要重复提交。'
      antMessage.error('发起业务问题校验失败：' + (error?.message || '请稍后重试'))
    }
  } finally {
    if (token === validationRunToken) askingValidation.value = false
  }
}

async function extractQuestions() {
  if (!requestExtraction.value) { antMessage.warning('当前入口尚未连接格物助手，无法提取业务问题'); return }
  const boundKey = contextKey.value
  const boundGeneration = contextGeneration
  try {
    const started = await requestExtraction.value()
    if (!isCurrentContext(boundKey, boundGeneration)) return
    if (started === false || started == null || (typeof started === 'object' && started.submitted === false)) {
      const detail = started && typeof started === 'object' ? text(started.message) : ''
      antMessage.warning(`提取请求尚未提交：${detail || '请先完成当前对话或回答待确认问题后重试'}`)
      return
    }
    antMessage.info('已提交业务问题提取，请等待格物助手处理并保存结果；完成后打开清单核对')
  } catch (error) {
    if (isCurrentContext(boundKey, boundGeneration)) {
      antMessage.error('发起业务问题提取失败：' + (error?.message || '请稍后重试'))
    }
  }
}

function deleteQuestion(node = {}) {
  const questionId = text(node?.questionId ?? node?.payload?.question_id ?? node?.key)
  const row = node?.payload || items.value.find(item => text(item.question_id) === questionId) || {}
  if (!questionId || typeof bridge?.deleteBusinessQuestion !== 'function') {
    antMessage.warning('当前入口未连接业务问题删除能力，未删除任何记录')
    return
  }
  const boundKey = contextKey.value
  const boundGeneration = contextGeneration
  antModal.confirm({
    title: '删除业务问题',
    content: `确定删除“${text(row.title) || text(row.question_text) || questionId}”吗？相关验证结果和本体引用也会一并清理。`,
    okText: '删除',
    okType: 'danger',
    cancelText: '取消',
    async onOk() {
      if (!isCurrentContext(boundKey, boundGeneration)) {
        antMessage.info('上下文已切换，未执行删除')
        return
      }
      try {
        const result = await bridge.deleteBusinessQuestion(questionId)
        if (!isCurrentContext(boundKey, boundGeneration)) {
          antMessage.info('上下文已切换，删除回执未作用于当前清单')
          return
        }
        if (!result || result.deleted !== true || text(result.question_id) !== questionId) {
          antMessage.warning('删除回执无法核实，请刷新清单核对，不要重复提交')
          return
        }
        if (activeQuestionId.value === questionId) {
          activeQuestionId.value = ''
          selectedKey.value = ''
          detailOpen.value = false
        }
        selectedIds.value = selectedIds.value.filter(id => id !== questionId)
        antMessage.success('业务问题已删除')
        await load()
      } catch (error) {
        if (isCurrentContext(boundKey, boundGeneration)) {
          antMessage.error('删除业务问题失败：' + (error?.message || '请稍后重试'))
        }
        throw error
      }
    },
  })
}
function handleQuestionAction(action, node = {}) {
  if (action === 'extract') { void extractQuestions(); return }
  if (action === 'import') { openImport(); return }
  if (action === 'create') { openCreate(); return }
  if (action === 'edit') { openEdit(node?.payload || {}); return }
  if (action === 'delete') deleteQuestion(node)
}

function selectQuestion(node = {}) {
  const id = text(node?.questionId ?? node?.payload?.question_id)
  activeQuestionId.value = id
  selectedKey.value = text(node?.key)
  detailOpen.value = Boolean(id)
}

// WorkbenchKnowledgeQuestionList exposes single-row selection only. Keep that
// original component untouched and provide the equivalent native Ant Design
// batch entry here; selections are bound to ontologyId + real business version.
function toggleBatchSelection(id, checked) {
  const key = text(id)
  if (!key) return
  selectedIds.value = checked
    ? [...new Set([...selectedIds.value, key])]
    : selectedIds.value.filter(value => value !== key)
}

function clearBatchSelection() {
  selectedIds.value = []
}

function selectAllForBatch() {
  selectedIds.value = [...new Set(items.value.map(row => text(row.question_id)).filter(Boolean))]
}

function openBatchValidation() {
  detailOpen.value = false
  batchOpen.value = true
}

function title(row = {}) {
  return text(row.title) || text(row.question_text) || '未命名业务问题'
}

watch(contextKey, (next, previous) => {
  if (next === previous) return
  contextGeneration += 1
  loadSequence += 1
  resetValidationForContext()
  reconcileImportContext()
  activeQuestionId.value = ''
  selectedKey.value = ''
  selectedIds.value = []
  detailOpen.value = false
  batchOpen.value = false
  editorOpen.value = false
  saving.value = false
  saveQuestionToken += 1
  items.value = []
  if (next) void load()
})
watch(importText, value => {
  if (!importOpen.value) return
  const state = importStates.get(contextKey.value)
  if (state) state.text = value
})
onMounted(load)
onBeforeUnmount(() => {
  clearValidationPoll()
  validationRunToken += 1
  importRunToken += 1
  contextGeneration += 1
})
</script>

<template>
  <WorkbenchKnowledgeQuestionList
    :questions="displayQuestions"
    :selected-key="selectedKey"
    @select-node="selectQuestion"
    @question-action="handleQuestionAction"
  />

  <a-modal
    v-model:open="detailOpen"
    :title="activeQuestion?.title || activeQuestion?.question_text || '业务问题依据'"
    width="760px"
  >
    <a-alert
      :type="detailValidationAlertType"
      show-icon
      :message="detailValidationAlertTitle"
      :description="detailValidationNotice"
    />
    <p>{{ activeQuestion?.question_text }}</p>
    <BusinessQuestionEvidenceChain
      :key="activeEvidence.nodes.map(node => node.id).join('|') || 'empty'"
      :nodes="activeEvidence.nodes"
      :edges="activeEvidence.edges"
      :summary="activeEvidence.summary"
      :requirements="activeRequirements"
      empty-text="本次验证没有保存可核对的对象、关系、字段或规则依据。"
    />
    <template #footer>
      <a-checkbox
        :checked="selectedIds.includes(activeQuestionId)"
        :disabled="!activeQuestionId || askingValidation"
        @change="event => toggleBatchSelection(activeQuestionId, event.target.checked)"
      >
        选入批量校验
      </a-checkbox>
      <a-button :disabled="!activeQuestionId || busy || !requestValidation" @click="openBatchValidation">
        批量校验（{{ selectedIds.length }}）
      </a-button>
      <a-button @click="detailOpen = false">关闭</a-button>
      <a-button type="primary" :loading="askingValidation" :disabled="!activeQuestionId || !requestValidation || busy" @click="validateSelected([activeQuestionId])">
        校验此问题
      </a-button>
    </template>
  </a-modal>

  <a-modal
    v-model:open="batchOpen"
    title="批量校验业务问题"
    width="760px"
  >
    <a-alert
      :type="validationAlertType"
      show-icon
      :message="validationAlertTitle"
      :description="validationNotice"
    />
    <a-alert
      v-if="selectedIds.length > VALIDATION_BATCH_LIMIT"
      type="warning"
      show-icon
      :message="`单次最多校验 ${VALIDATION_BATCH_LIMIT} 条，当前已选 ${selectedIds.length} 条；系统不会静默裁剪，请减少选择。`"
    />
    <p>当前已选 {{ selectedIds.length }} / {{ items.length }} 条。勾选与校验绑定当前本体与业务版本；切换本体后旧选择不会混入。</p>
    <a-space>
      <a-button size="small" :disabled="askingValidation" @click="selectAllForBatch">选择全部</a-button>
      <a-button size="small" :disabled="askingValidation" @click="clearBatchSelection">清空选择</a-button>
    </a-space>
    <div v-for="row in items" :key="row.question_id">
      <a-checkbox
        :checked="selectedIds.includes(text(row.question_id))"
        :disabled="askingValidation"
        @change="event => toggleBatchSelection(text(row.question_id), event.target.checked)"
      >
        {{ title(row) }} · {{ validationLabel(row) }}
      </a-checkbox>
    </div>
    <template #footer>
      <a-button @click="batchOpen = false">关闭</a-button>
      <a-button
        type="primary"
        :loading="askingValidation"
        :disabled="!selectedIds.length || selectedIds.length > VALIDATION_BATCH_LIMIT || busy || !requestValidation"
        @click="validateSelected(selectedIds)"
      >
        校验已选（{{ selectedIds.length }}）
      </a-button>
    </template>
  </a-modal>
  <a-modal
    v-model:open="editorOpen"
    :title="editor.question_id ? '编辑业务问题' : '新增业务问题'"
    width="720px"
    ok-text="保存"
    cancel-text="取消"
    :confirm-loading="saving"
    @ok="saveQuestion"
    @cancel="editorOpen = false"
  >
    <a-form layout="vertical">
      <a-form-item label="标题" required>
        <a-input v-model:value="editor.title" :maxlength="255" placeholder="例如：近半年工单责任方分布" />
      </a-form-item>
      <a-form-item label="问题正文" required>
        <a-textarea v-model:value="editor.question_text" :rows="4" placeholder="写清楚要回答的业务问题、时间范围和口径" />
      </a-form-item>
      <a-form-item label="所属问题集">
        <a-input v-model:value="editor.question_set_name" :disabled="Boolean(editor.question_id)" placeholder="创建时可选，例如：核心验收问题" />
      </a-form-item>
      <a-form-item label="场景">
        <a-input v-model:value="editor.scenario_type" placeholder="例如：运营" />
      </a-form-item>
      <a-form-item label="问题类型">
        <a-select v-model:value="editor.question_type">
          <a-select-option value="analysis">分析型</a-select-option>
          <a-select-option value="metric">指标型</a-select-option>
          <a-select-option value="lookup">查询型</a-select-option>
          <a-select-option value="validation">校验型</a-select-option>
        </a-select>
      </a-form-item>
      <a-form-item label="优先级">
        <a-select v-model:value="editor.priority">
          <a-select-option value="core">核心</a-select-option>
          <a-select-option value="high">高</a-select-option>
          <a-select-option value="medium">中</a-select-option>
          <a-select-option value="low">低</a-select-option>
        </a-select>
      </a-form-item>
      <a-form-item label="复杂度">
        <a-select v-model:value="editor.complexity_level">
          <a-select-option value="simple">简单</a-select-option>
          <a-select-option value="professional">专业</a-select-option>
          <a-select-option value="complex">复杂</a-select-option>
        </a-select>
      </a-form-item>
      <a-form-item label="期望实体">
        <a-textarea v-model:value="editor.expected_entities" :rows="2" placeholder="多个用逗号或换行分隔" />
      </a-form-item>
      <a-form-item label="期望关系">
        <a-textarea v-model:value="editor.expected_relations" :rows="2" placeholder="多个用逗号或换行分隔" />
      </a-form-item>
      <a-form-item label="期望属性">
        <a-textarea v-model:value="editor.expected_attributes" :rows="2" placeholder="多个用逗号或换行分隔" />
      </a-form-item>
      <a-form-item label="备注">
        <a-textarea v-model:value="editor.notes" :rows="3" placeholder="访谈或需求卡依据摘要" />
      </a-form-item>
    </a-form>
  </a-modal>

  <a-modal
    v-model:open="importOpen"
    title="从需求卡导入业务问题"
    width="720px"
    ok-text="批量保存"
    cancel-text="取消"
    :confirm-loading="importing"
    @ok="saveRequirementCard"
    @cancel="importOpen = false"
  >
    <a-alert
      v-if="importUnknownCount"
      type="warning"
      show-icon
      :message="`当前上下文批次还有 ${importUnknownCount} 条结果待核对（未知或冲突）。请逐条做“可信回读核对已写入”或“本人确认未保存”；未知项未解除前不会提交新行或改写变体，也不会自动重试。`"
    />
    <p>当前上下文批次：{{ importBatchId }}。关闭后重开、修改或调序都会保留行级结果；内容未变的明确失败行可在未知项存在时安全重试；只有“开始新批次”才清空本上下文结果，且未知项未核实前不可开始新批次。</p>
    <a-button size="small" :disabled="importing" @click="startNewImportBatch">开始新批次</a-button>
    <p>已保存 {{ importSavedCount }} 条；明确失败 {{ importFailedCount }} 条；计数按行键保留，已成功项不会重复提交。</p>
    <a-textarea v-model:value="importText" :rows="10" placeholder='[{"title":"工单责任方分布","question_text":"近半年各责任方的工单数量如何？","scenario_type":"运营","priority":"high"}]' />
    <div v-for="entry in keyedImportEntries" :key="entry.key">
      <span>{{ importEntryLabel(entry) }}：{{ importOutcomeText(entry.key) }}</span>
      <a-button
        v-if="importOutcomes[entry.key]?.state === 'unknown'"
        size="small"
        :loading="verifyingImportKeys.has(entry.key)"
        :disabled="verifyingImportKeys.has(entry.key)"
        @click="verifyUnknownImportSaved(entry.key)"
      >
        可信回读核对已写入
      </a-button>
      <a-button
        v-if="importOutcomes[entry.key]?.state === 'unknown'"
        size="small"
        :disabled="importing || verifyingImportKeys.has(entry.key)"
        @click="acknowledgeUnknownImport(entry.key)"
      >
        本人确认未保存，允许重试
      </a-button>
      <a-button
        v-if="isSafeFailedImport(entry)"
        size="small"
        :disabled="importing"
        @click="retryFailedImport(entry.key)"
      >
        重试此明确失败行
      </a-button>
    </div>
    <div v-for="entry in unknownImportEntries.filter(item => !item.current)" :key="`orphan-${entry.key}`">
      <span>{{ importEntryLabel(entry) }}：结果未知，行已不在当前文本中但仍需核实</span>
      <a-button
        size="small"
        :loading="verifyingImportKeys.has(entry.key)"
        :disabled="verifyingImportKeys.has(entry.key)"
        @click="verifyUnknownImportSaved(entry.key)"
      >
        可信回读核对已写入
      </a-button>
      <a-button
        size="small"
        :disabled="importing || verifyingImportKeys.has(entry.key)"
        @click="acknowledgeUnknownImport(entry.key)"
      >
        本人确认未保存，允许重试
      </a-button>
    </div>
  </a-modal>
</template>