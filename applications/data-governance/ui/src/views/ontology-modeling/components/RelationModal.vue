<!-- 共享响应式表单由宿主持有。 -->
<!-- eslint-disable vue/no-mutating-props -->
<script setup>
import WorkbenchSegmentedTabs from '@/views/project-workbench/components/WorkbenchSegmentedTabs.vue'
import { computed, ref, watch, nextTick, onScopeDispose } from 'vue'
import { t } from '@/i18n'
import { Modal, message } from 'ant-design-vue'
import api from '@/api'
import { normalizeRelationCardinality } from '@/modules/ontology-manager/domain/ontologyStructureFilters.js'
import { relationshipDraftPatch, relationshipBindingView, relationshipEditSignature, relationshipEvidenceReset, retainRelationshipOptions, relationshipMappingReference } from '../relationshipEditorState.js'
import { createRelationshipDefinition, isObjectRelationship, relationshipAttributeOptions, relationshipDefinitionIssues } from '@/views/ontology-modeling/objectRelationshipDefinition.js'
import { junctionMappingForTable, relationshipMappingTable, relationshipMappingIssues } from '../relationshipBindingHelper.js'
import { recommendRelationshipConnection, repairRelationshipConnection } from '../recommendRelationshipConnection.js'
import { buildSourceTableOptions, fieldOptionsOf, sourceTableByKey } from './objectIdentityShared.js'

import {
  relationshipDependencies,
  relationshipDependencyLabel,
  relationshipSourceSetupAdvice,
  relationshipSourceSetupNeeded,
  relationshipSourceSetupSummary,
  relationshipDataSetupPending,
  relationshipDataSetupSummary,
  relationshipModelOnlyAdvice,
  relationshipValidationSummary,
  validateObjectRelationship,
  isActiveRelationshipValidation,
  pollRelationshipValidation,
  relationshipValidationJobView,
} from '../relationshipValidation.js'

const props = defineProps({
  inlinePreview: { type: Boolean, default: true },
  open: Boolean, isEditing: Boolean, persisted: Boolean, formData: { type: Object, default: () => ({}) },
  relationshipKey: { type: String, default: '' },
  draftPending: Boolean,
  classes: { type: Array, default: () => [] }, sourceSchemaTables: { type: Array, default: () => [] },
  mappingDefinitions: { type: Array, default: () => [] },
  loading: Boolean,
  projectId: { type: Number, default: 0 }, ontologyId: { type: Number, default: 0 },
  navRelations: { type: Array, default: () => [] }, navActiveRelationKey: { type: String, default: '' },
})
const emit = defineEmits(['cancel', 'ok', 'select-relation', 'create-relation', 'ready', 'open-modeling-scope', 'validation-settled'])
const showRelationNav = computed(() => props.navRelations.length > 0)
const navSearch = ref('')
const navFilteredRelations = computed(() => {
  const keyword = navSearch.value.trim().toLowerCase()
  return props.navRelations.filter(item => !keyword || [item.label, item.key, item.from, item.to].some(value => String(value || '').toLowerCase().includes(keyword)))
})
function handleNavRelationClick(item) {
  if (String(item.key) !== String(props.navActiveRelationKey)) emit('select-relation', { key: String(item.key) })
}
const objectMode = computed(() => isObjectRelationship(props.formData.relationship_definition))
const definition = computed(() => props.formData.relationship_definition || {})
const conditions = computed(() => definition.value.match?.conditions || [])
const sourceAttributes = computed(() => relationshipAttributeOptions(props.classes, props.formData.from_class))
const targetAttributes = computed(() => relationshipAttributeOptions(props.classes, props.formData.to_class))
const definitionIssues = computed(() => relationshipDefinitionIssues(definition.value, sourceAttributes.value, targetAttributes.value))
const relationshipMapping = computed(() => props.formData.relationship_mapping || {})
const mappingActive = computed(() => relationshipMapping.value.kind === 'junction')
const availableSourceTableOptions = computed(() => buildSourceTableOptions(props.sourceSchemaTables))
const selectedMappingTable = computed(() => relationshipMappingTable(relationshipMapping.value, props.sourceSchemaTables))
const mappingReference = computed(() => relationshipMappingReference(relationshipMapping.value))
const missingMappingTableKey = '__unavailable_relationship_mapping__'
const sourceTableOptions = computed(() => mappingActive.value && !selectedMappingTable.value
  ? [...availableSourceTableOptions.value, { value: missingMappingTableKey, label: `${mappingReference.value}（当前来源不可用）`, disabled: true }]
  : availableSourceTableOptions.value)
const selectedMappingTableKey = computed(() => availableSourceTableOptions.value.find(option => option.table === selectedMappingTable.value)?.value
  || (mappingActive.value ? missingMappingTableKey : undefined))
const relationFieldOptions = computed(() => retainRelationshipOptions(fieldOptionsOf(selectedMappingTable.value),
  ['source', 'target'].flatMap(side => (relationshipMapping.value[`${side}_conditions`] || []).map(row => row.relationship_field))))
function mappingAttributeOptions(side) {
  return retainRelationshipOptions(side === 'source' ? sourceAttributes.value : targetAttributes.value,
    (relationshipMapping.value[`${side}_conditions`] || []).map(row => row.object_attribute))
}
const mappingIssues = computed(() => objectMode.value ? relationshipMappingIssues(relationshipMapping.value, props.sourceSchemaTables, sourceAttributes.value, targetAttributes.value) : [])
const initialMapping = ref(null)
const mappingSignature = computed(() => JSON.stringify(mappingActive.value
  ? [props.formData.from_class, props.formData.to_class, relationshipMapping.value] : relationshipMapping.value))
const mappingChanged = computed(() => initialMapping.value !== null && mappingSignature.value !== initialMapping.value)
const bindingMode = ref('attributes')
const bindingModeOptions = computed(() => [
  { key: 'attributes', label: t('业务属性') },
  { key: 'junction', label: t('中间关联表') },
])
function changeBindingMode(value) {
  bindingMode.value = relationshipBindingView(bindingMode.value, value)
}
function selectMappingTable(key) {
  if (!key) { clearMapping(); return }
  settingsChanged.value = true
  props.formData.relationship_mapping = junctionMappingForTable(sourceTableByKey(availableSourceTableOptions.value, key))
}
function addMappingCondition(side) {
  settingsChanged.value = true
  const key = `${side}_conditions`
  const rows = Array.isArray(relationshipMapping.value[key]) ? relationshipMapping.value[key] : []
  props.formData.relationship_mapping[key] = [...rows, { relationship_field: '', object_attribute: '' }]
}
function removeMappingCondition(side, index) {
  settingsChanged.value = true
  props.formData.relationship_mapping[`${side}_conditions`].splice(index, 1)
}
function clearMapping() {
  Modal.confirm({
    title: t('仅清除关联表映射'),
    content: t('只清除关联表及两侧字段绑定，保留业务属性匹配和生成意图。计划生成仍需有效绑定与实例验证。此修改在点击保存后生效。'),
    okText: t('清除映射'), cancelText: t('取消'),
    onOk: () => { settingsChanged.value = true; props.formData.relationship_mapping = {} },
  })
}
function keepAsDraft() {
  Modal.confirm({
    title: t('保留关系，稍后配置'),
    content: t('保留关系语义、两端对象和业务属性匹配，仅清除物理关联表映射，并将生成意图设为“稍后配置”。不会删除关系，也不会立即提交；点击保存后才生效。'),
    okText: t('设为待配置草稿'), cancelText: t('继续编辑'),
    onOk: () => { Object.assign(props.formData, relationshipDraftPatch(props.formData)); checkHint.value = t('已在当前表单设为待配置草稿，点击保存后生效。') },
  })
}
function openModelingScope() {
  emit('open-modeling-scope', { dependencies: dependencies.value, relationship_mapping: relationshipMapping.value })
}
const relationDescription = computed({
  get: () => String(props.formData.description || props.formData.decision_reason || ''),
  set: value => { props.formData.description = value; props.formData.decision_reason = value },
})
const canSave = computed(() => Boolean(props.formData.edge_name?.trim() && props.formData.edge_alias?.trim()
  && [props.formData.from_class, props.formData.to_class].every(key => key && props.classes.some(item => String(item.class_name || item.entity_key) === String(key)))
  && props.formData.semantic_strength !== 'weak'
  && !definitionIssues.value.length && (!mappingIssues.value.length || !mappingChanged.value)))
const canAnalyze = computed(() => Boolean(props.formData.from_class && props.formData.to_class))
const modeOptions = computed(() => [
  { key: 'deferred', label: t('稍后配置') },
  { key: 'materialize', label: t('按数据生成') },
  { key: 'semantic_only', label: t('只写语义') },
])
const statusTone = computed(() => ({ validated: 'success', blocked: 'error', stale: 'warning' }[props.formData.materialization_status] || 'default'))
const visibleBinding = computed(() => definition.value.realization === 'materialize'
  || definitionIssues.value.length > 0 || mappingIssues.value.length > 0
  || conditions.value.length > 0 || mappingActive.value)
function endpointLabel(key, fallback) {
  const item = props.classes.find(item => (item.class_name || item.entity_key) === key)
  return item?.class_alias || item?.name_zh || key || t(fallback)
}
const fromLabel = computed(() => endpointLabel(props.formData.from_class, '源对象'))
const toLabel = computed(() => endpointLabel(props.formData.to_class, '目标对象'))
const cardinality = computed({
  get: () => normalizeRelationCardinality(props.formData.cardinality) || undefined,
  set: value => { props.formData.cardinality = value || null },
})
const cardinalityHint = computed(() => ({
  one_to_one: t('两端各自最多连接一个对端对象。'),
  one_to_many: t('每个「{0}」最多连接一个「{1}」。', [toLabel.value, fromLabel.value]),
  many_to_one: t('每个「{0}」最多连接一个「{1}」。', [fromLabel.value, toLabel.value]),
  many_to_many: t('两端都允许连接多个对端对象。'),
})[cardinality.value] || t('可先保存业务关系，确定对应数量后再补充。'))
const validationJob = ref(null)
const auditJob = ref(null)
const auditing = ref(false)
const auditError = ref('')
let auditGeneration = 0
async function sourceAudit(action = 'start') {
  if (!canReadValidation.value) return
  const generation = ++auditGeneration
  const isCurrent = () => generation === auditGeneration && canReadValidation.value
  auditing.value = true
  auditError.value = ''
  try {
    await pollRelationshipValidation({ api: api.ontology, projectId: props.projectId, ontologyId: props.ontologyId,
      relationshipKey: props.relationshipKey, checkScope: 'source_audit', action, isCurrent,
      onJob: job => { auditJob.value = job },
    })
  } catch (error) {
    if (isCurrent()) auditError.value = error?.message || '来源核查暂时不可用'
  } finally {
    if (isCurrent()) auditing.value = false
  }
}
const validationReading = ref(false)
const validationError = ref('')
const settingsChanged = ref(false)
const validationDraft = computed(() => settingsChanged.value || props.draftPending)
const validationEnabled = computed(() => objectMode.value
  ? definition.value.realization === 'materialize'
  : props.formData.materialization_mode === 'source_backed')
const canReadValidation = computed(() => Boolean(props.open && props.persisted && props.projectId && props.ontologyId && props.relationshipKey && validationEnabled.value && !validationDraft.value))
const validationJobView = computed(() => relationshipValidationJobView(validationJob.value))
const validationInProgress = computed(() => validationReading.value || isActiveRelationshipValidation(validationJob.value))
const validationLabels = {
  queued: '等待检查', running: '正在检查', completed: '检查已完成', failed: '检查失败',
  stale: '检查结果已过期', partial: '检查完成，尚未确认实例', blocked: '连接需要处理',
}
const validationJobLabel = computed(() => validationError.value ? t('无法读取检查状态')
  : validationLabels[validationJobView.value.state] ? t(validationLabels[validationJobView.value.state]) : '')
const validationJobTone = computed(() => ({ queued: 'processing', running: 'processing', completed: 'success', failed: 'error', blocked: 'error', partial: 'warning', stale: 'warning' })[validationJobView.value.state] || 'default')
const shortValidationStatus = computed(() => {
  if (validationDraft.value) return t('连接设置已修改')
  if (validationJobLabel.value) return validationJobLabel.value
  const status = props.formData.materialization_status
  if (dataSetupPending.value) return sourceSetupNeeded.value ? t('缺少来源字段') : t('连接设置需处理')
  if (status === 'stale') return t('暂无可用检查结果')
  if (props.formData.validation_result?.instances_verified === true || status === 'validated') return t('受控样本中已观察到连接实例')
  if (status === 'blocked') return t('连接需要处理')
  return t('连接尚未确认')
})
const statusLabel = computed(() => {
  if (!props.isEditing) return ''
  if (!objectMode.value) return t('沿用原连接')
  if (definition.value.realization === 'deferred') return ''
  if (definition.value.realization === 'semantic_only') return t('只记录关系含义，不生成关系数据')
  if (mappingIssues.value.length || definitionIssues.value.length || connectionRepair.value) return t('连接条件需要处理')
  return shortValidationStatus.value
})
const aiGenerating = ref(false)
const aiNameFeedback = ref('')
let namingRequest = 0
const scopeExcluded = computed(() => dependencies.value.some(item => item.code === 'scope_excluded'))
const modalWidth = computed(() => `min(${showRelationNav.value ? 1240 : 1000}px, calc(100vw - 32px))`)
const checkHint = ref('')
const recommendedDefinition = computed(() => recommendRelationshipConnection(props.formData, props.classes, props.mappingDefinitions))
async function convertToObjectMode(useRecommendation = false) {
  const recommendation = recommendedDefinition.value
  if (useRecommendation && !recommendation) return
  props.formData.relationship_definition = useRecommendation ? recommendation : createRelationshipDefinition()
  settingsChanged.value = true
  Object.assign(props.formData, relationshipEvidenceReset(props.formData))
  bindingMode.value = 'attributes'
  const generation = openGeneration
  await nextTick()
  if (props.open && generation === openGeneration) checkHint.value = useRecommendation ? t('已按原连接填入条件。核对后可保存并验证。') : ''
}
const connectionRepair = computed(() => repairRelationshipConnection(props.formData, props.classes, props.mappingDefinitions))
const legacySameRow = computed(() => !objectMode.value && props.formData.relationship_rule?.edge_generation_strategy === 'same_table_split')
async function applyConnectionRepair() {
  const repair = connectionRepair.value
  if (!repair || props.loading) return
  const generation = openGeneration
  props.formData.relationship_definition = repair.definition
  settingsChanged.value = true
  Object.assign(props.formData, relationshipEvidenceReset(props.formData), { materialization_status: 'pending' })
  bindingMode.value = 'attributes'
  await nextTick()
  if (!props.open || generation !== openGeneration) return
  checkHint.value = repair.kind === 'same_table_split'
    ? t('已恢复同一来源行生成两端对象的连接。请保存并验证连接。')
    : t('已按原连接填入条件。核对后可保存并验证。')
}
function changeRealization(value) {
  settingsChanged.value = value === 'materialize'
  props.formData.relationship_definition = { ...definition.value, realization: value }
  props.formData.materialization_status = value === 'semantic_only' ? 'not_required' : 'pending'
  checkHint.value = ''
}
function addCondition() {
  settingsChanged.value = true
  props.formData.relationship_definition.match = { kind: 'attribute_match', conditions: [...conditions.value, { source_attribute: '', target_attribute: '', operator: 'eq' }] }
}
function removeCondition(index) {
  settingsChanged.value = true
  const next = conditions.value.filter((_, i) => i !== index)
  props.formData.relationship_definition.match = next.length ? { kind: 'attribute_match', conditions: next } : {}
}
function handleCancel() { emit('cancel') }
function handleOk() {
  if (canSave.value && !props.loading) emit('ok')
}
async function regenerateName() {
  if (!canAnalyze.value || !props.projectId || aiGenerating.value) return
  const request = ++namingRequest
  const form = props.formData
  const { from_class, to_class, edge_name, edge_alias } = form
  const description = relationDescription.value
  const findClass = key => props.classes.find(item => (item.class_name || item.entity_key) === key)
  const from = findClass(from_class)
  const to = findClass(to_class)
  const isCurrent = () => request === namingRequest && props.open && form === props.formData
    && from_class === form.from_class && to_class === form.to_class
  aiGenerating.value = true
  aiNameFeedback.value = ''
  try {
    const result = await api.aiQuickTasks.suggestOntologyRelationshipName({
      project_id: props.projectId,
      ontology_id: props.ontologyId || undefined,
      from_class,
      to_class,
      from_alias: fromLabel.value,
      to_alias: toLabel.value,
      context: {
        from_description: from?.description || '',
        to_description: to?.description || '',
        business_semantics: description.trim(),
      },
    })
    if (!isCurrent()) return
    const suggestion = result?.data?.data ?? result?.data ?? result
    if (!suggestion?.edge_name && !suggestion?.edge_alias) {
      aiNameFeedback.value = suggestion?.description?.trim() || t('AI 没给出可用的关系名，请直接填写或重试。')
      return
    }
    if (suggestion.edge_name && form.edge_name === edge_name) form.edge_name = suggestion.edge_name
    if (suggestion.edge_alias && form.edge_alias === edge_alias) form.edge_alias = suggestion.edge_alias
    if (suggestion.description && !description.trim() && relationDescription.value === description) {
      relationDescription.value = suggestion.description
    }
  } catch (error) {
    if (isCurrent()) message.error(error?.message || t('关系名称生成失败，可点击 AI 按钮重试，或直接手动填写'))
  } finally {
    if (request === namingRequest) aiGenerating.value = false
  }
}
const dependencies = computed(() => relationshipDependencies(props.formData))
const sourceSetupNeeded = computed(() => relationshipSourceSetupNeeded(props.formData))
const dataSetupPending = computed(() => relationshipDataSetupPending(props.formData))
const dependencyMessages = computed(() => [...new Set(dependencies.value.map(item => {
  const sourceSide = ['source', 'source_row'].includes(item.side)
  const targetSide = ['target', 'target_row'].includes(item.side)
  const objectName = sourceSide ? fromLabel.value : targetSide ? toLabel.value : ''
  const attributes = sourceSide ? sourceAttributes.value : targetSide ? targetAttributes.value : []
  const attributeName = attributes.find(option => option.value === item.attribute)?.label
  return relationshipDependencyLabel(item, { objectName, attributeName })
}))])
const validationHint = computed(() => props.formData.validation_result ? t(relationshipValidationSummary(props.formData.validation_result)) : '')
let validationGeneration = 0
onScopeDispose(() => { validationGeneration++; auditGeneration++ })
function formatValidationTime(value) {
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString('zh-CN', { hour12: false })
}
async function loadValidation(action = 'read') {
  if (!canReadValidation.value) return
  const generation = ++validationGeneration
  const isCurrent = () => canReadValidation.value && validationGeneration === generation
  validationReading.value = true
  validationError.value = ''
  let sawActiveJob = false
  try {
    const job = await pollRelationshipValidation({
      api: api.ontology, projectId: props.projectId, ontologyId: props.ontologyId, relationshipKey: props.relationshipKey,
      action, isCurrent, onJob: current => {
        validationJob.value = current
        sawActiveJob ||= isActiveRelationshipValidation(current)
      },
    })
    if (job && isCurrent() && (sawActiveJob || action !== 'read')) emit('validation-settled', job)
  } catch (error) {
    if (!isCurrent()) return
    const detail = error?.response?.data?.detail
    validationError.value = typeof detail === 'string' ? detail : t('暂时无法读取检查状态，请刷新状态。')
  } finally {
    if (isCurrent()) validationReading.value = false
  }
}
watch([canReadValidation, () => props.projectId, () => props.ontologyId, () => props.relationshipKey], ([enabled]) => {
  validationGeneration++
  validationJob.value = null
  validationReading.value = false
  validationError.value = ''
  auditGeneration++
  auditJob.value = null
  auditError.value = ''
  auditing.value = false
  if (enabled) { void loadValidation(); void sourceAudit('read') }
}, { immediate: true })
async function checkDefinition() {
  const result = await validateObjectRelationship({ form: props.formData, classes: props.classes })
  checkHint.value = t(relationshipValidationSummary(result))
}
watch([() => props.open, () => props.navActiveRelationKey, () => props.formData.from_class, () => props.formData.to_class], () => {
  namingRequest++
  aiGenerating.value = false
  aiNameFeedback.value = ''
}, { flush: 'sync' })
let editorReady = false
let loadedSignature = ''
let openGeneration = 0
watch([() => props.open, () => props.navActiveRelationKey], async ([open]) => {
  const generation = ++openGeneration
  editorReady = false
  if (!open) return
  checkHint.value = ''
  bindingMode.value = 'attributes'
  initialMapping.value = null
  await nextTick()
  if (!props.open || generation !== openGeneration) return
  initialMapping.value = mappingSignature.value
  loadedSignature = relationshipEditSignature(props.formData)
  settingsChanged.value = false
  editorReady = true
  emit('ready')
}, { immediate: true, flush: 'sync' })
watch(() => relationshipEditSignature(props.formData), signature => {
  if (!props.open || !editorReady || signature === loadedSignature) return
  loadedSignature = signature
  checkHint.value = ''
  Object.assign(props.formData, relationshipEvidenceReset(props.formData))
  settingsChanged.value = true
})
const inlinePreviewHint = ref('')
const sampleResult = ref(null)
const readingSample = ref(false)
let sampleGeneration = 0
async function previewSample() {
  const generation = ++sampleGeneration
  readingSample.value = true
  sampleResult.value = null
  try {
    const response = await api.ontology.previewRelationshipEdit(props.projectId, props.ontologyId, {
      from_class: props.formData.from_class, to_class: props.formData.to_class, relationship_key: props.navActiveRelationKey || null,
      relationship_definition: definition.value, relationship_mapping: relationshipMapping.value,
      include_sample: true, cardinality: props.formData.cardinality,
    })
    if (generation === sampleGeneration) sampleResult.value = (response?.data || response)?.sample
  } catch {
    if (generation === sampleGeneration) sampleResult.value = { message: t('未取得样本证据，不影响保存业务定义。') }
  } finally { if (generation === sampleGeneration) readingSample.value = false }
}
watch(() => [props.open, props.projectId, props.ontologyId, props.navActiveRelationKey, props.formData.cardinality, relationshipEditSignature(props.formData)], (_, __, cleanup) => {
  sampleGeneration++
  readingSample.value = false
  sampleResult.value = null
  inlinePreviewHint.value = ''
  if (!props.inlinePreview || !props.open || !props.projectId || !props.ontologyId || !objectMode.value || !props.formData.from_class || !props.formData.to_class) return
  let active = true
  const timer = setTimeout(async () => {
    inlinePreviewHint.value = t('正在核对当前连接设置…')
    try {
      const response = await api.ontology.previewRelationshipEdit(props.projectId, props.ontologyId, {
        from_class: props.formData.from_class, to_class: props.formData.to_class, relationship_key: props.navActiveRelationKey || null,
        relationship_definition: definition.value, relationship_mapping: relationshipMapping.value,
      })
      if (active) inlinePreviewHint.value = (response?.data || response)?.message || t('连接预览未完成')
    } catch (e) { if (active) inlinePreviewHint.value = typeof e?.response?.data?.detail === 'string' ? e.response.data.detail : t('连接预览未完成，未验证来源实例。') }
  }, 300)
  cleanup(() => { active = false; clearTimeout(timer) })
}, { immediate: true })
defineExpose({ canSave })
</script>
<!-- eslint-disable vue/no-mutating-props -->
<template>
  <a-modal
    :open="open"
    :title="isEditing ? $t('编辑关系') : $t('创建关系')"
    :width="modalWidth"
    :mask-closable="false"
    :ok-text="isEditing ? $t('保存') : $t('创建')"
    :cancel-text="$t('取消')"
    :confirm-loading="loading"
    :ok-button-props="{ disabled: !canSave }"
    @cancel="handleCancel"
    @ok="handleOk"
  >
    <div class="relation-edit-shell" :class="{ 'has-nav': showRelationNav }">
      <!-- 左栏：关系清单（用户 2026-10-14：「编辑关系弹框应该也支持切换关系、新增关系？」）——
           与属性弹框的「对象 / 属性」栏同一套交互与外观：搜一条、点一条、改完接着下一条。 -->
      <aside v-if="showRelationNav" class="relation-nav">
        <a-input
          v-model:value="navSearch"
          class="relation-nav-search"
          size="small"
          allow-clear
          :placeholder="$t('搜索关系')"
        />
        <div class="relation-nav-list">
          <!-- 正在新增：把它当成"列表里的一条"高亮出来（与属性弹框同一口径） -->
          <button
            v-if="!isEditing"
            type="button"
            class="relation-nav-item is-on"
            :title="$t('正在新增关系（还没保存）')"
          >
            <span class="relation-nav-name">{{ $t('新关系（未保存）') }}</span>
            <em class="relation-nav-tag">{{ $t('新建') }}</em>
          </button>
          <button
            v-for="item in navFilteredRelations"
            :key="item.key"
            type="button"
            class="relation-nav-item"
            :class="{ 'is-on': isEditing && String(item.key) === navActiveRelationKey }"
            :title="[item.label, item.from || item.to ? `${item.from || '?'} → ${item.to || '?'}` : '', item.type, item.semanticOnly ? $t('纯语义：不产生关系数据、不同步目标系统') : ''].filter(Boolean).join(' · ')"
            @click="handleNavRelationClick(item)"
          >
            <span class="relation-nav-text">
              <span class="relation-nav-name">{{ item.label }}</span>
              <!-- 关系名会重名（项目 395 里 6 条都叫「属于」）⇒ 第二行给两端对象，否则栏里分不清 -->
              <em v-if="item.from || item.to" class="relation-nav-path">{{ item.from || '?' }} → {{ item.to || '?' }}</em>
            </span>
            <!-- 用户 2026-10-14：「在左侧列表显示一下哪些关系是纯语义的」——
                 纯语义＝只写语义、不产生关系数据、不同步目标系统，扫一眼就能分辨哪些是"只挂在模型里"的。 -->
            <em v-if="item.semanticOnly" class="relation-nav-semantic">{{ $t('纯语义') }}</em>
          </button>
          <div v-if="!navFilteredRelations.length" class="relation-nav-empty">{{ $t('没有匹配的关系') }}</div>
        </div>
        <!-- 入口常驻：已经在新增时点了不重复触发（宿主会先问"丢掉未保存的这条吗"） -->
        <a-button
          size="small"
          class="relation-nav-add"
          :disabled="!isEditing"
          @click="isEditing && $emit('create-relation')"
        >
          {{ $t('＋ 新增关系') }}
        </a-button>
      </aside>

      <div class="relation-edit-main">
    <a-form layout="vertical" class="relation-form" :model="formData">
      <div class="relation-form-columns">
        <section class="relation-form-section semantic-section">
        <!-- 用户 2026-10-10：这一段只留字段本身——标题下的说明句与右上角的 AI 评估按钮都去掉
             （说明句是装饰；AI 评估在右侧 AI 工作台随时可做，不需要弹框里再放一个入口）。 -->
        <div class="section-heading">
          <div>
            <h3>{{ $t('语义定义') }}</h3>
          </div>
        </div>
        <div class="form-grid two-columns">
          <a-form-item :label="$t('源对象')" required>
            <a-select v-model:value="formData.from_class" :placeholder="$t('请选择源对象')">
              <a-select-option v-for="item in classes" :key="item.class_name" :value="item.class_name">{{ item.class_alias || item.class_name }}</a-select-option>
            </a-select>
          </a-form-item>
          <a-form-item :label="$t('目标对象')" required>
            <a-select v-model:value="formData.to_class" :placeholder="$t('请选择目标对象')">
              <a-select-option v-for="item in classes" :key="item.class_name" :value="item.class_name">{{ item.class_alias || item.class_name }}</a-select-option>
            </a-select>
          </a-form-item>
        </div>
        <div class="form-grid two-columns">
          <a-form-item
            :label="$t('英文名称')"
            name="edge_name"
            required
            :rules="[
              { required: true, message: $t('请输入英文关系名') },
              { pattern: /^[a-z][A-Za-z0-9]*$/, message: $t('英文关系名需为小写开头的英文动词，如 contains') },
            ]"
          >
            <div class="name-input-row">
              <a-input v-model:value="formData.edge_name" :placeholder="$t('如: contains')" />
              <a-tooltip :title="$t('根据两个本体对象推荐关系名称')">
                <a-button class="ai-name-btn" :disabled="!canAnalyze || !projectId" :loading="aiGenerating" :aria-label="$t('生成关系名称')" @click="regenerateName">AI</a-button>
              </a-tooltip>
            </div>
            <div v-if="aiGenerating" class="ai-loading-text">{{ $t('正在生成关系名称...') }}</div>
            <div v-else-if="aiNameFeedback" class="ai-name-feedback">{{ aiNameFeedback }}</div>
          </a-form-item>
          <a-form-item
            :label="$t('关系名称')"
            name="edge_alias"
            required
            :rules="[
              { required: true, message: $t('请输入中文关系名') },
              { pattern: /[\u3400-\u9fff]/, message: $t('中文关系名需包含中文动词，如：负责、包含') },
              { pattern: /^(?!.*(?:关联|相关|关系)).*$/, message: $t('请使用具体动词，避免“关联/相关/关系”等泛化表达') },
            ]"
          >
            <a-input v-model:value="formData.edge_alias" :placeholder="$t('如: 负责、包含')" />
          </a-form-item>
        </div>
        <p v-if="formData.from_class && formData.edge_alias && formData.to_class" class="form-hint" aria-live="polite">
          {{ fromLabel }} → {{ formData.edge_alias }} → {{ toLabel }}。{{ cardinalityHint }}
        </p>
        <div class="form-grid two-columns">
          <!-- 用户 2026-10-10：方向下拉去掉——「反向」等价于把源/目标对象对调，「双向」在库里 0 条在用；
               direction 字段原值照旧随表单回写（新建默认 forward），所以历史数据不会被改写。 -->
          <a-form-item :label="$t('对应数量')">
            <a-select v-model:value="cardinality" allow-clear :placeholder="$t('尚未声明')"><a-select-option value="one_to_one">{{ $t('一对一') }}</a-select-option><a-select-option value="one_to_many">{{ $t('一对多') }}</a-select-option><a-select-option value="many_to_one">{{ $t('多对一') }}</a-select-option><a-select-option value="many_to_many">{{ $t('多对多') }}</a-select-option></a-select>
          </a-form-item>
          <a-form-item :label="$t('语义强度')">
            <a-select v-model:value="formData.semantic_strength"><a-select-option value="strong">{{ $t('强') }}</a-select-option><a-select-option value="medium">{{ $t('中') }}</a-select-option><a-select-option value="weak">{{ $t('弱') }}</a-select-option></a-select>
          </a-form-item>
        </div>
        <a-alert v-if="formData.semantic_strength === 'weak'" type="warning" show-icon :message="$t('弱语义关系不能直接保存为正式本体关系')" :description="$t('请补充业务依据并调整为强/中关系，或将其留在候选评估中。')" />
        <a-form-item :label="$t('关系描述')">
          <a-textarea v-model:value="relationDescription" :rows="3" />
        </a-form-item>
        </section>

        <section class="relation-form-section object-match-section">
          <div class="section-heading">
            <h3>{{ $t('关系数据') }}</h3>
            <a-tag v-if="validationJobLabel && !validationDraft" :color="validationError ? 'warning' : validationJobTone">{{ validationJobLabel }}</a-tag>
            <a-tag v-else-if="statusLabel" :color="statusTone">{{ statusLabel }}</a-tag>
            <a-tag v-else-if="settingsChanged" color="warning">{{ $t('连接设置已修改') }}</a-tag>
            <a-tag v-else-if="formData.materialization_status === 'stale'" color="warning">{{ $t('目前没有可用的检查结果') }}</a-tag>
          </div>
          <template v-if="!objectMode">
            <p v-if="legacySameRow" class="form-hint">{{ $t('按同一来源行生成两端对象。可直接验证这条连接。') }}</p>
            <p v-else class="form-hint">{{ $t('正在使用已保存的来源规则。编辑关系信息不会替换规则。') }}</p>
            <div class="recommendation-actions">
              <a-button v-if="recommendedDefinition" size="small" type="primary" @click="convertToObjectMode(true)">{{ $t('推荐并切换') }}</a-button>
              <a-button size="small" @click="convertToObjectMode(false)">{{ $t('手动配置新连接') }}</a-button>
            </div>
            <p v-if="!recommendedDefinition" class="form-hint">{{ $t('当前规则无法唯一对应到对象属性，请核对后手动配置。') }}</p>
          </template>
          <template v-else>
          <div class="relationship-control">
            <span class="relationship-control-label">{{ $t('生成方式') }}</span>
            <div class="relationship-tabs" role="group" :aria-label="$t('关系数据来源')">
              <WorkbenchSegmentedTabs :options="modeOptions" :model-value="definition.realization" size="sm" @update:model-value="changeRealization" />
            </div>
          </div>

          <p class="form-hint">
            {{ $t(definition.realization === 'materialize'
              ? '填写业务属性之间的匹配条件。保存时，平台会根据对象标识、字段映射和已确认的来源信息生成连接。'
              : definition.realization === 'deferred'
                ? '先保留业务关系，来源数据准备好后可再生成关系数据。'
                : '只记录两个对象之间的业务含义。') }}
          </p>

          <template v-if="visibleBinding">
          <div v-if="isEditing && mappingActive" class="relationship-control binding-heading">
            <span class="relationship-control-label">{{ $t('已保存的连接设置') }}</span>
            <div class="relationship-tabs" role="group" :aria-label="$t('连接方式')">
              <WorkbenchSegmentedTabs :options="bindingModeOptions" :model-value="bindingMode" size="sm" @update:model-value="changeBindingMode" />
            </div>
          </div>
          <p v-if="mappingActive && bindingMode === 'attributes'" class="form-hint">{{ $t('已配置关联表，生成数据时使用关联表连接。') }}</p>
          <template v-if="bindingMode === 'attributes'">
          <div class="section-heading">
            <h4>{{ fromLabel }} <span class="pair-arrow">↔</span> {{ toLabel }}</h4>
            <a-button size="small" :disabled="!sourceAttributes.length || !targetAttributes.length" @click="addCondition">{{ $t('新增条件') }}</a-button>
          </div>
          <p v-if="!conditions.length && !mappingActive" class="form-hint">{{ $t('可以先保存业务关系。如果缺少生成关系数据的依据，平台会提示需要补充的信息。') }}</p>
          <div v-for="(condition, index) in conditions" :key="index" class="attribute-match-row">
            <a-select v-model:value="condition.source_attribute" :options="sourceAttributes" :placeholder="$t('源对象业务属性')" />
            <span>=</span>
            <a-select v-model:value="condition.target_attribute" :options="targetAttributes" :placeholder="$t('目标对象业务属性')" />
            <a-button type="text" @click="removeCondition(index)">{{ $t('删除') }}</a-button>
          </div>
          <div v-if="connectionRepair" class="recommendation-actions">
            <a-button type="primary" size="small" :disabled="loading" @click="applyConnectionRepair">{{ $t('自动修正连接') }}</a-button>
            <span v-if="connectionRepair.kind === 'same_table_split'" class="form-hint">{{ $t('原连接按同一来源行生成两端对象，可直接恢复。') }}</span>
          </div>
          <a-alert v-else-if="definitionIssues.length" type="warning" show-icon :message="$t('无法从原规则恢复这些条件，请补齐两端属性，或删除无效条件后重新配置。')" />
          </template>
          <template v-else-if="isEditing && mappingActive">
            <p class="connection-path">{{ fromLabel }} <span class="pair-arrow">↔</span> {{ $t('关联表') }} <span class="pair-arrow">↔</span> {{ toLabel }}</p>
            <a-form-item :label="$t('关联表')">
              <a-select :value="selectedMappingTableKey" :options="sourceTableOptions" allow-clear :placeholder="$t('可稍后选择数据来源中的关联表')" @change="selectMappingTable" />
            </a-form-item>
            <div v-if="mappingReference" class="binding-actions">
              <a-tooltip :title="mappingReference"><small>{{ selectedMappingTable ? $t('已选关联表') : $t('原关联表不可用') }}</small></a-tooltip>
              <a-button size="small" type="link" @click="clearMapping">{{ $t('清除关联表') }}</a-button>
            </div>
            <template v-if="mappingActive">
              <div v-for="side in ['source', 'target']" :key="side" style="margin-top: 12px">
                <div class="section-heading"><h3>{{ side === 'source' ? $t('关联表 → 源对象') : $t('关联表 → 目标对象') }}</h3><a-button size="small" @click="addMappingCondition(side)">{{ $t('新增条件') }}</a-button></div>
                <div v-for="(condition, index) in relationshipMapping[`${side}_conditions`]" :key="index" class="attribute-match-row">
                  <a-select v-model:value="condition.relationship_field" :options="relationFieldOptions" :placeholder="$t('关联表字段')" />
                  <span>=</span>
                  <a-select v-model:value="condition.object_attribute" :options="mappingAttributeOptions(side)" :placeholder="$t('对象业务属性')" />
                  <a-button type="text" @click="removeMappingCondition(side, index)">{{ $t('删除') }}</a-button>
                </div>
              </div>
            </template>
            <a-alert v-if="mappingIssues.length" type="warning" show-icon :message="!selectedMappingTable ? $t('原关联表不可用，请重新选择。') : $t('请补齐两边的连接字段。')" />
          </template>
          </template>
          <a-button v-if="mappingIssues.length" class="draft-action" size="small" @click="keepAsDraft">{{ $t('清除失效绑定，稍后配置') }}</a-button>
          </template>
          <section v-if="objectMode && projectId && ontologyId && definition.realization === 'materialize'" class="form-hint">
            <a-button size="small" :loading="readingSample" @click="previewSample">{{ $t('查看连接样本证据') }}</a-button>
            <p v-if="sampleResult" role="status">{{ sampleResult.message }} <span v-if="sampleResult.observed_at">{{ $t('采样时间：') }}{{ sampleResult.observed_at }}</span></p>
          </section>
          <p v-if="inlinePreviewHint" class="form-hint" role="status">{{ inlinePreviewHint }}</p>
          <div v-if="validationEnabled || checkHint" class="validation-panel">
            <div class="section-heading">
              <a-button v-if="canReadValidation && !settingsChanged" size="small" :loading="auditing" @click="sourceAudit(auditJob?.status === 'completed' || auditJob?.status === 'failed' ? 'retry' : 'start')">{{ $t(auditJob?.status === 'completed' ? '重新核查全量来源' : '核查全量来源基数') }}</a-button>
              <a-button v-if="canReadValidation && validationError" size="small" @click="loadValidation()">{{ $t('刷新检查状态') }}</a-button>
               <a-button v-else-if="canReadValidation && !validationInProgress && validationJobView.canRetry" size="small" @click="loadValidation('retry')">{{ $t('重试检查') }}</a-button>
               <a-button v-else-if="canReadValidation && !validationInProgress && !validationJob" size="small" @click="loadValidation('start')">{{ $t('检查已保存的连接') }}</a-button>
              <a-button v-if="!persisted" size="small" :loading="loading" :disabled="!canSave" @click="checkDefinition">{{ $t('检查连接条件') }}</a-button>
            </div>
            <p v-if="auditJob?.result?.source_audit" class="form-hint">
              {{ $t('来源核查已读 {0} 行，观察到 {1} 条不同连接。', [auditJob.result.source_audit.driver_rows_read ?? 0, auditJob.result.source_audit.distinct_edges ?? 0]) }}
              <span v-if="auditJob.result.source_audit.unmatched_row_count">{{ $t('未匹配端点 {0} 次。', [auditJob.result.source_audit.unmatched_row_count]) }}</span>
              <span v-if="auditJob.result.source_audit.blank_key_row_count">{{ $t('空连接键 {0} 次。', [auditJob.result.source_audit.blank_key_row_count]) }}</span>
              <span v-if="auditJob.result.source_audit.absent_endpoint_count">{{ $t('业务端点尚未产生 {0} 次。', [auditJob.result.source_audit.absent_endpoint_count]) }}</span>
              <span v-for="item in auditJob.result.source_audit.conflicts" :key="item.side">{{ $t('{0}个{1}关联了多个对端。', [item.conflict_count, item.side === 'to' ? '终点' : '起点']) }}</span>
              <template v-for="item in auditJob.result.source_audit.conflicts" :key="'examples-' + item.side">
                <span v-for="example in item.examples" :key="example.object_id" class="audit-example">{{ example.object_label || example.object_id }} → {{ (example.peer_labels || example.peer_ids).join('、') }}</span>
              </template>
              {{ auditJob.cardinality_assessment?.message || auditJob.result.source_audit.reason }}
            </p>
            <p v-else-if="auditError || auditJob?.status === 'failed' || auditJob?.status === 'stale'" class="form-hint">{{ auditError || $t('上次来源核查未完成，可重新运行。') }}</p>
            <p v-if="validationReading && !validationJob" class="form-hint">{{ $t('正在读取检查状态…') }}</p>
            <div v-if="canReadValidation" aria-live="polite">
               <p v-if="validationError" class="form-hint">{{ validationError }}</p>
               <p v-else-if="validationJob?.status === 'queued'" class="form-hint">{{ $t('已排队，系统会在后台检查这条关系。') }}</p>
               <p v-else-if="validationJob?.status === 'running'" class="form-hint">{{ $t('正在后台检查，可以继续编辑并保存。') }}</p>
               <p v-else-if="validationJob?.result && validationJob.status === 'completed'" class="form-hint">{{ $t(relationshipValidationSummary(validationJob.result)) }}</p>
               <p v-else-if="!validationReading && !validationJob && !dataSetupPending" class="form-hint">{{ validationHint || $t('暂无后台检查记录。') }}</p>
               <p v-if="validationJob?.cardinality_assessment?.message" class="form-hint">{{ $t(validationJob.cardinality_assessment.message) }}</p>
               <template v-for="conflict in validationJob?.cardinality_assessment?.conflicts || []" :key="conflict.side">
                 <p v-for="example in conflict.examples" :key="example.object_id" class="form-hint">{{ example.object_label || example.object_id }} → {{ (example.peer_labels || example.peer_ids).join('、') }}</p>
               </template>
               <ul v-if="validationJobView.reasons.length" class="dependency-summary">
                 <li v-for="reason in validationJobView.reasons" :key="reason">{{ $t(reason) }}</li>
               </ul>
               <p v-if="validationJobView.observedAt" class="form-hint">{{ $t(validationJob?.result?.validation_evidence?.validated_at ? '证据时间：{0}' : '检查完成时间：{0}', [formatValidationTime(validationJobView.observedAt)]) }}</p>
               <p v-if="validationJobView.sampledRows !== null || validationJobView.sampleLimit !== null || validationJobView.observedEdges !== null" class="form-hint">
                 <span v-if="validationJobView.sampledRows !== null">{{ $t('实际检查了 {0} 行样本。', [validationJobView.sampledRows]) }} </span>
                 <span v-else-if="validationJobView.sampleLimit !== null">{{ $t('采样上限 {0} 行。', [validationJobView.sampleLimit]) }} </span>
                 <span v-if="validationJobView.observedEdges !== null">{{ $t('样本中观察到 {0} 条连接。', [validationJobView.observedEdges]) }} </span>
                 {{ $t('样本结果仅代表本次读取范围。') }}
               </p>
             </div>
            <p v-if="validationDraft && validationEnabled" class="form-hint">{{ $t('连接设置已修改，应用到本体后系统会自动检查。') }}</p>
            <p v-else-if="dataSetupPending" class="form-hint">{{ $t(sourceSetupNeeded ? relationshipSourceSetupSummary : relationshipDataSetupSummary) }}</p>
            <p v-else-if="props.formData.materialization_status === 'stale'" class="form-hint">{{ $t('当前没有可用的连接检查结果。需要生成关系数据时，请核对来源和连接条件后再验证。') }}</p>
            <p v-if="checkHint" class="form-hint">{{ checkHint }}</p>
            <p v-if="definition.realization === 'materialize' && !sourceSetupNeeded && !validationInProgress && (dataSetupPending || formData.materialization_status === 'stale')" class="form-hint">{{ $t(relationshipModelOnlyAdvice) }}</p>
            <template v-if="dependencyMessages.length && !validationInProgress">
              <ul v-if="!mappingIssues.length || sourceSetupNeeded" class="dependency-summary">
                <li v-for="detail in dependencyMessages" :key="detail">{{ $t(detail) }}</li>
              </ul>
              <p v-if="sourceSetupNeeded" class="form-hint">{{ $t(relationshipSourceSetupAdvice) }}</p>
              <a-button v-if="scopeExcluded" type="link" size="small" @click="openModelingScope">{{ $t('调整建模范围') }}</a-button>
            </template>
          </div>
        </section>
      </div>
    </a-form>
      </div>
    </div>
  </a-modal>
</template>

<style scoped>
.audit-example { display: block; overflow-wrap: anywhere; }
/* ── 左侧「关系」切换栏（用户 2026-10-14）────────────────────────────────────
   与属性弹框的 `.attribute-nav` 同款：固定宽栏 + 搜索 + 清单 + 常驻「＋ 新增关系」。
   没传 `navRelations` 时整栏不渲染，主区退回原来的单栏宽度。 */
.relation-edit-shell { display: flex; align-items: stretch; gap: 14px; min-height: 0; }
.relation-edit-shell.has-nav .relation-edit-main { flex: 1 1 auto; min-width: 0; }
.relation-nav {
  flex: 0 0 216px;
  display: flex;
  flex-direction: column;
  gap: 6px;
  min-width: 0;
  padding-right: 12px;
  border-right: 1px solid #eef2f7;
}
.relation-nav-search { width: 100%; }
.relation-nav-list {
  flex: 1 1 auto;
  min-height: 0;
  max-height: min(56vh, 540px);
  overflow-y: auto;
  display: flex;
  flex-direction: column;
  gap: 2px;
}
.relation-nav-item {
  display: flex;
  align-items: center;
  gap: 6px;
  width: 100%;
  padding: 4px 7px;
  border: 1px solid transparent;
  border-radius: 7px;
  background: transparent;
  color: #334155;
  font-size: 12px;
  text-align: left;
  cursor: pointer;
}
.relation-nav-item:hover { background: #eef2ff; color: #4338ca; }
.relation-nav-item.is-on { background: #4f46e5; border-color: #4f46e5; color: #fff; }
.relation-nav-text { flex: 1 1 auto; min-width: 0; display: flex; flex-direction: column; gap: 0; }
.relation-nav-name { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
/* 第二行 = 两端对象（重名关系的唯一区分） */
.relation-nav-path {
  color: #94a3b8;
  font-size: 10.5px;
  font-style: normal;
  line-height: 1.35;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.relation-nav-item.is-on .relation-nav-path { color: rgba(255, 255, 255, .8); }
.relation-nav-item b { flex: none; color: #94a3b8; font-size: 10px; font-weight: 500; }
.relation-nav-item.is-on b { color: rgba(255, 255, 255, .78); }
/* 「纯语义」小标（用户 2026-10-14）：只写语义、不产生关系数据、不同步目标系统。
   琥珀=表达状态（与平台口径一致：分数/状态类的琥珀保留），扫列表时一眼能挑出这些"只挂在模型里"的关系。 */
.relation-nav-semantic {
  flex: none;
  padding: 0 5px;
  border-radius: 999px;
  background: #fef3c7;
  color: #92400e;
  font-size: 9.5px;
  font-style: normal;
  line-height: 14px;
  white-space: nowrap;
}
.relation-nav-item.is-on .relation-nav-semantic { background: rgba(255, 255, 255, .92); }
.relation-nav-tag {
  flex: none;
  padding: 0 4px;
  border-radius: 999px;
  background: rgba(255, 255, 255, .9);
  color: #3730a3;
  font-size: 9.5px;
  font-style: normal;
  line-height: 14px;
}
.relation-nav-empty { padding: 8px 2px; color: #94a3b8; font-size: 11.5px; }
.relation-nav-add { width: 100%; }
.relation-form { max-height: min(66vh, 680px); overflow-y: auto; padding-right: 6px; }
.relation-form-section { padding: 0 0 16px; }
.materialization-section { padding: 0; }

/* ── 三栏：语义定义 / 来源与数据生成 / 样本试连 ──
   2026-10-10（用户）：「三栏高低不匹配、整体失衡」⇒ 三栏统一成同一种卡片（同底色/描边/圆角/内边距）
   并 `align-items: stretch` 等高：短的那两栏用留白补齐，视觉上三栏是一个整体，而不是"左边一长条、右边两小块"。
   宽度也重分了一下：左栏（表单）略窄、中栏（连接字段）最宽、右栏（结论）最窄。 */
.attribute-match-row { display: grid; grid-template-columns: minmax(0, 1fr) auto minmax(0, 1fr) auto; align-items: center; gap: 8px; margin-bottom: 10px; }
.legacy-rule-details { margin-top: 12px; }
.legacy-rule-details pre { white-space: pre-wrap; overflow-wrap: anywhere; max-height: 220px; overflow: auto; padding: 10px; background: #f8fafc; border-radius: 8px; }
.relation-form-columns { display: grid; grid-template-columns: minmax(0, 0.95fr) minmax(0, 1.2fr); gap: 24px; align-items: start; }
.relationship-control { display: flex; flex-wrap: wrap; align-items: center; gap: 8px 14px; margin-bottom: 12px; }
.relationship-control-label { flex: 0 0 4.5em; color: #475569; font-size: 12px; font-weight: 600; }
.relationship-tabs { min-width: 0; }
.relationship-tabs :deep(button) { white-space: normal; }
.recommendation-actions { display: flex; flex-wrap: wrap; gap: 8px; margin: 10px 0; }
.object-match-section { min-width: 0; padding: 4px 0 0; }
.object-match-section :deep(.ant-form-item), .semantic-section :deep(.ant-form-item) { margin-bottom: 14px; }
.object-match-section h4 { margin: 0; font-size: 13px; font-weight: 600; overflow-wrap: anywhere; }
.binding-heading, .validation-panel { margin-top: 16px; padding-top: 12px; border-top: 1px solid #e2e8f0; }
.binding-heading { font-size: 13px; font-weight: 600; margin-bottom: 8px; }
.binding-actions { display: flex; align-items: center; justify-content: space-between; gap: 8px; margin: -8px 0 8px; color: #64748b; }
.connection-path { font-size: 13px; font-weight: 600; color: #334155; overflow-wrap: anywhere; }
.pair-arrow { color: #64748b; }
.dependency-summary { color: #854d0e; font-size: 12px; margin: 0 0 6px; }
.legacy-rule-details { overflow-wrap: anywhere; font-size: 12px; }
.draft-action { margin-top: 8px; }
@media (max-width: 1000px) { .relation-form-columns { grid-template-columns: minmax(0, 1fr); gap: 12px; } }
@media (max-width: 620px) { .relation-edit-shell { flex-direction: column; } .relation-nav { flex: auto; border-right: 0; padding-right: 0; } .relation-nav-list { max-height: 110px; } }
.relation-form-columns.is-split { grid-template-columns: minmax(0, 1fr) minmax(0, 1.04fr); align-items: stretch; gap: 16px; }
.relation-form-columns.is-triple { grid-template-columns: minmax(0, 0.98fr) minmax(0, 1.06fr) minmax(0, 0.86fr); align-items: stretch; gap: 16px; }
.relation-form-columns.is-split > .relation-form-section,
.relation-form-columns.is-triple > .relation-form-section {
  padding: 14px 16px;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  background: #f8fafc;
}
/* ── 口径条：关系数据来源（要不要产生数据）——三栏之上、整行、浅靛底；
   强调只用「底色 + 描边 + 分段按钮」，不用左侧竖条（全局规范禁止） ── */
/* ── 口径条：关系数据来源（要不要产生数据）——三栏之上、整行；
   2026-10-10（用户二次反馈）：**不要底色**——原来那层浅靛底和共享分段控件的浅灰轨道太接近，
   选中项反而更看不出来。现在只留「一条浅分隔线 + 靛色粗体标签」作锚点，让分段控件自己说话。
   强调只用「分隔线 + 标签字重 + 共享分段控件」，不用左侧竖条（全局规范禁止）。 ── */
.mode-banner {
  margin-bottom: 14px;
  padding: 0 0 14px;
  border-bottom: 1px solid #eef2f7;
  background: transparent;
}
.mode-banner-main { display: flex; align-items: center; flex-wrap: wrap; gap: 10px; }
.mode-banner-label { color: #3730a3; font-size: 13px; font-weight: 600; white-space: nowrap; }
.mode-banner-hint { margin: 8px 0 0; color: #6b7280; font-size: 12px; line-height: 1.5; }
.mode-banner :deep(.ant-alert) { margin-top: 10px; }
.mode-status-tag { margin-right: 0; }

.section-heading, .source-rule-heading { display: flex; align-items: flex-start; justify-content: space-between; gap: 12px; }
.section-heading { margin-bottom: 12px; }
.section-heading h3 { margin: 0; color: #1f2937; font-size: 14px; font-weight: 600; }
.section-heading p, .source-rule-heading span, .form-hint { color: #6b7280; font-size: 12px; line-height: 1.5; }
.relationship-mode-help { margin: 6px 0 12px; padding-inline-start: 18px; }
.relationship-mode-help li + li { margin-top: 4px; }
.section-heading p { margin: 3px 0 0; }
.form-grid { display: grid; gap: 12px; }
.two-columns { grid-template-columns: repeat(2, minmax(0, 1fr)); }
.three-columns { grid-template-columns: repeat(3, minmax(0, 1fr)); }
.name-input-row { display: flex; gap: 6px; }
.name-input-row :deep(.ant-input) { min-width: 0; }
.ai-name-btn { flex: 0 0 38px; padding: 0; }
.ai-loading-text { margin-top: 5px; color: #4f46e5; font-size: 12px; }
.ai-name-feedback { margin-top: 5px; color: #b45309; font-size: 12px; line-height: 1.5; }
.status-block { display: flex; align-items: center; gap: 6px; color: #6b7280; font-size: 12px; white-space: nowrap; }
.materialization-section :deep(.ant-alert) { margin-bottom: 14px; }
.source-rule-heading { align-items: center; margin: 14px 0 8px; }
.source-rule-heading strong { display: block; color: #374151; font-size: 13px; }
.source-rule-heading span { display: block; margin-top: 2px; }
/* 写入前规则检查的结论（新建态）：浅靛底细条，不用左侧竖条 */
.prewrite-validation { margin: 8px 0 0; padding: 8px 10px; border-radius: 6px; background: #eef2ff; }
.prewrite-validation p { margin: 0; font-size: 12px; line-height: 1.55; }
.prewrite-validation-pass { color: #4338ca; }
.prewrite-validation-fail { color: #b45309; font-weight: 600; }
.prewrite-validation-issue { margin-top: 2px !important; color: #b45309; }
.join-draft-note {
  margin: 0 0 8px;
  padding: 6px 8px;
  border-radius: 6px;
  background: #eef2ff;
  color: #4338ca;
  font-size: 12px;
  line-height: 1.5;
}
.join-row { margin-bottom: 10px; padding: 8px 10px; border: 1px solid #e5e7eb; border-radius: 6px; background: #fff; }
/* ── 关联字段＝可读的连接条件：每组两行（源表.源字段 / = 目标表.目标字段），
   组间用「当 / 并且」连接词，行间用「=」符号，避免用户面对四张裸下拉框猜语义 ── */
.join-line-badge {
  flex: 0 0 auto;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-width: 22px;
  height: 18px;
  padding: 0 5px;
  border-radius: 4px;
  background: #eef2ff;
  color: #4f46e5;
  font-size: 11px;
  font-weight: 600;
}
.join-line-badge.is-connector { background: #ecfdf5; color: #047857; }
.join-line-badge.is-operator { background: #f1f5f9; color: #334155; }
.join-row-line { display: flex; align-items: center; gap: 6px; }
.join-row-line + .join-row-line { margin-top: 6px; }
.join-field-label { flex: 0 0 auto; color: #64748b; font-size: 11px; line-height: 1.3; }
.join-select { min-width: 0; }
.join-select--table { flex: 1.15 1 0; }
.join-select--field { flex: 1 1 0; }
.remove-join-button { margin-left: auto; color: #b91c1c; }
.preview-check-button { flex: 0 0 auto; }
.relationship-validation-summary { margin-bottom: 10px; }
.join-preview-empty { margin: 0; color: #94a3b8; font-size: 12px; line-height: 1.6; }
.identity-missing-hint { margin-top: 12px; }
.evidence-structured-list { margin-top: 6px; }
.evidence-structured-chips { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 4px; }
.join-preview-item { margin-bottom: 12px; }
.join-preview-meta { display: block; margin: 4px 0; color: #6b7280; font-size: 12px; line-height: 1.5; }
.join-preview-suggestion {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
  margin: 6px 0;
  padding: 6px 10px;
  border-radius: 8px;
  background: #f8fafc;
  color: #475569;
  font-size: 12px;
}
/* 2026-10-10：键样本（可连接/不能连接的键）不再在弹框里渲染，`.join-preview-samples` / `.sample-label` 样式随之删除；
   关系详情面板仍展示这些内容（那套样式在 WorkbenchInspectorPanel.vue 里）。 */
@media (max-width: 720px) { .two-columns, .three-columns { grid-template-columns: 1fr; } .join-row-line { flex-wrap: wrap; } }
</style>
