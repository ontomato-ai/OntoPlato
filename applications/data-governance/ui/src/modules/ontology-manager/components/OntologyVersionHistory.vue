<script setup>
import { computed, ref, watch } from 'vue'
import {
  ApiOutlined,
  ArrowLeftOutlined,
  EyeOutlined,
  FileSearchOutlined,
  RollbackOutlined,
  SwapOutlined,
} from '@ant-design/icons-vue'
import { message, Modal } from 'ant-design-vue'
import api from '@/api'
import { formatAppDateTime } from '@/utils/time.js'
import { buildOntologySnapshotOverview } from '../domain/ontologyManagerModel.js'
import { ontologyVersionStatusLabel } from '../domain/ontologyVersionLabels.js'
import OntologyObjectDetail from './OntologyObjectDetail.vue'
import WorkbenchVersionDiffCanvas from '@/views/project-workbench/WorkbenchVersionDiffCanvas.vue'
import { t } from '@/i18n'

const props = defineProps({
  projectId: { type: [Number, String], required: true },
  ontologyId: { type: [Number, String], required: true },
  ontology: { type: Object, default: null },
  revisions: { type: Array, default: () => [] },
  releaseCandidates: { type: Array, default: () => [] },
  versions: { type: Array, default: () => [] },
  navigationMode: { type: String, default: 'internal' },
  activeSection: { type: String, default: 'revisions' },
})
const emit = defineEmits(['restored', 'update:activeSection'])

const internalActiveSection = ref('revisions')
const selectedSection = computed({
  get: () => props.navigationMode === 'external' ? props.activeSection : internalActiveSection.value,
  set: value => {
    internalActiveSection.value = value
    emit('update:activeSection', value)
  },
})
const selectedVersion = ref(null)
const selectedRevision = ref(null)
const snapshotLoading = ref(false)
const snapshotOverview = ref(null)
const selectedObjectKey = ref('')
const diffLoading = ref(false)
const diffBaseVersion = ref(null)
const comparedVersion = ref(null)
const versionDiff = ref(null)
const restoringVersionId = ref(null)
const comparisonBaseVersionId = ref(null)
const comparisonTargetVersionId = ref(null)
const diffCanvasOpen = ref(false)
const diffDraftGraph = ref({})
const diffTargetGraph = ref({})
const registryVisible = ref(false)
const registryLoading = ref(false)
const registryPackage = ref(null)
const registryError = ref('')

const versionRows = computed(() => props.versions.map(item => ({
  ...item,
  displayVersion: item.version || item.release_version || t('版本 {0}', [item.version_id]),
})))
const publishedVersionRows = computed(() => versionRows.value.filter(isPublishedVersion))
const checkpointRows = computed(() => versionRows.value.filter(isCheckpoint))
const comparisonVersionRows = computed(() => publishedVersionRows.value.filter(item => versionId(item)))
const revisionRows = computed(() => props.revisions.map(item => ({
  ...item,
  displayVersion: item.revision_no ? t('草稿留档 {0}', [item.revision_no]) : t('草稿留档 {0}', [item.id]),
})))
const candidateRows = computed(() => props.releaseCandidates.filter(item => !['published', 'rejected', 'superseded', 'cancelled', 'canceled'].includes(String(item.status || '').toLowerCase())))
const selectedObject = computed(() => snapshotOverview.value?.objects?.find(item => item.key === selectedObjectKey.value) || snapshotOverview.value?.objects?.[0] || null)
const snapshotDomains = computed(() => (snapshotOverview.value?.domains || []).map(domain => ({
  name: domain.name || '未命名业务域',
  hierarchyPath: domain.hierarchyPath || domain.name || t('未命名业务域'),
  objectCount: Number(domain.objectCount || 0),
})))
const snapshotMetrics = computed(() => [
  { label: t('对象'), value: snapshotOverview.value?.stats?.objectCount || 0 },
  { label: t('属性'), value: snapshotOverview.value?.stats?.attributeCount || 0 },
  { label: t('关系'), value: snapshotOverview.value?.stats?.relationshipCount || 0 },
  { label: t('字段映射'), value: snapshotOverview.value?.stats?.mappingDefinitionCount || 0 },
])
const registryStats = computed(() => registryPackage.value?.stats || {})
const registryJson = computed(() => (
  registryPackage.value ? JSON.stringify(registryPackage.value, null, 2) : ''
))
const selectedSnapshotRecord = computed(() => selectedVersion.value || selectedRevision.value || null)
const selectedSnapshotManifest = computed(() => {
  const manifest = selectedSnapshotRecord.value?.release_manifest
  return manifest && typeof manifest === 'object' ? manifest : {}
})
const selectedSnapshotSourceVersion = computed(() => {
  const record = selectedSnapshotRecord.value || {}
  const manifest = selectedSnapshotManifest.value
  return record.rollback_source_version
    || record.change_details?.rollback_source_version
    || manifest.rollback_source_version
    || manifest.rollback_source_manifest?.version
    || ''
})
const selectedSnapshotFreshness = computed(() => String(
  selectedSnapshotRecord.value?.freshness?.status
    || selectedSnapshotRecord.value?.freshness_status
    || '',
).toLowerCase())
const selectedSnapshotStaleReasons = computed(() => {
  const record = selectedSnapshotRecord.value || {}
  return Array.isArray(record.stale_reasons)
    ? record.stale_reasons
    : (Array.isArray(record.freshness?.stale_reasons) ? record.freshness.stale_reasons : [])
})
const selectedSnapshotDecision = computed(() => {
  if (!selectedVersion.value) return t('这是一次草稿留档，可用于核对当时的结构；不能直接作为同步或恢复依据。')
  if (isCheckpoint(selectedVersion.value)) {
    return t('这是一次恢复操作记录，用于追溯当时恢复后的草稿；它不能再次作为恢复或版本对比的对象。')
  }
  if (selectedSnapshotFreshness.value === 'stale') {
    return t('该版本的结构可查看和恢复，但来源或目标环境已经变化；恢复后需要重新检查字段映射和映射规则，重新生成待提交版本。')
  }
  if (['unverified', 'not_evaluated'].includes(selectedSnapshotFreshness.value)) {
    return t('该版本可以作为恢复来源；当前环境尚未重新核验，恢复后需要重新检查字段映射和映射规则，重新生成待提交版本。')
  }
  return t('该版本是可恢复的已固化版本。恢复只会生成新的草稿，不会修改任何已固化版本；恢复后需要重新检查字段映射和映射规则，重新生成待提交版本。')
})
const selectedSnapshotComposition = computed(() => {
  const record = selectedSnapshotRecord.value || {}
  const manifest = selectedSnapshotManifest.value
  const nestedSnapshot = manifest.mapping_snapshot
    || manifest.rollback_source_manifest?.mapping_snapshot
    || {}
  const semanticRevisionId = record.semantic_revision_id || manifest.semantic_revision?.id
  const mappingBundleId = record.mapping_bundle_id || manifest.mapping_bundle?.id
  const mappingDefinitions = manifest.mapping_definitions
    || manifest.rollback_source_manifest?.mapping_definitions
    || manifest.mapping_bundle?.definitions
    || nestedSnapshot.mapping_definitions
    || []
  const mappingDefinitionsPresent = [
    manifest.mapping_definitions,
    manifest.rollback_source_manifest?.mapping_definitions,
    manifest.mapping_bundle?.definitions,
    nestedSnapshot.mapping_definitions,
  ].some(Array.isArray)
  const mappingRuleVersions = manifest.mapping_rule_versions
    || manifest.mapping_rules
    || nestedSnapshot.rules
    || nestedSnapshot.mapping_rule_versions
    || []
  const mappingRulesPresent = [
    manifest.mapping_rule_versions,
    manifest.mapping_rules,
    nestedSnapshot.rules,
    nestedSnapshot.mapping_rule_versions,
  ].some(Array.isArray)
  const mappingCount = Array.isArray(mappingDefinitions)
    ? mappingDefinitions.length
    : Number(record.mapping_definition_count || manifest.mapping_definition_count || 0)
  const mappingRuleCount = Array.isArray(mappingRuleVersions)
    ? mappingRuleVersions.length
    : Number(record.mapping_rule_count || manifest.mapping_rule_count || 0)
  const objectCount = Number(snapshotOverview.value?.stats?.objectCount || record.object_count || manifest.object_count || 0)
  const attributeCount = Number(snapshotOverview.value?.stats?.attributeCount || record.attribute_count || manifest.attribute_count || 0)
  const relationshipCount = Number(snapshotOverview.value?.stats?.relationshipCount || record.relationship_count || manifest.relationship_count || 0)
  const hasStructure = Boolean(semanticRevisionId || snapshotOverview.value || objectCount || attributeCount || relationshipCount)
  const hasMappings = Boolean(mappingBundleId || mappingDefinitionsPresent || record.mapping_definition_count !== undefined)
  const hasMappingRules = Boolean(mappingRulesPresent || record.mapping_rule_count !== undefined)
  return [
    hasStructure ? t('本体结构已固定（{0} 个对象、{1} 个属性、{2} 条关系）', [objectCount, attributeCount, relationshipCount]) : t('本体结构信息未完整保留'),
    hasMappings ? t('字段映射已固定（{0} 条）', [mappingCount]) : t('字段映射未完整保留'),
    hasMappingRules ? t('映射规则已固定（{0} 条）', [mappingRuleCount]) : t('映射规则未完整保留'),
  ].filter(Boolean).join(' · ') || t('该记录未保留完整的版本组成信息')
})
const diffGroups = computed(() => [
  { key: 'domains', label: t('业务域'), changes: versionDiff.value?.changes?.domains || {} },
  { key: 'classes', label: t('对象'), changes: versionDiff.value?.changes?.classes || {} },
  { key: 'attributes', label: t('属性定义'), changes: versionDiff.value?.changes?.attributes || {} },
  { key: 'attribute_constraints', label: t('属性约束与样例生成'), changes: versionDiff.value?.changes?.attribute_constraints || {} },
  { key: 'relationships', label: t('关系'), changes: versionDiff.value?.changes?.relationships || {} },
  { key: 'mapping_definitions', label: t('字段映射'), changes: versionDiff.value?.changes?.mapping_definitions || {} },
  { key: 'mapping_rules', label: t('映射规则'), changes: versionDiff.value?.changes?.mapping_rules || {} },
  { key: 'source_schema', label: t('来源结构'), changes: versionDiff.value?.changes?.source_schema || {} },
  { key: 'release_quality', label: t('发布校验'), changes: versionDiff.value?.changes?.release_quality || {} },
].map(group => ({
  ...group,
  counts: {
    added: group.changes.added?.length || 0,
    removed: group.changes.removed?.length || 0,
    modified: group.changes.modified?.length || 0,
  },
})))
const diffTitle = computed(() => (
  diffBaseVersion.value
    ? t('{0} 与 {1} 的差异', [diffBaseVersion.value.displayVersion, comparedVersion.value?.displayVersion || versionName(comparedVersion.value)])
    : t('当前草稿与 {0} 的差异', [comparedVersion.value?.displayVersion || versionName(comparedVersion.value)])
))
const diffContext = computed(() => (
  diffBaseVersion.value
    ? t('新增、移除和调整均以 {0} 为基准，展示 {1} 的变化。', [diffBaseVersion.value.displayVersion, comparedVersion.value?.displayVersion || versionName(comparedVersion.value)])
    : t('新增、移除和调整均以该历史版本为基准，展示当前草稿的变化。')
))

function statusLabel(value) {
  return ontologyVersionStatusLabel(value)
}

function statusColor(value) {
  const status = String(value || '').toLowerCase()
  if (['published', 'approved'].includes(status)) return 'green'
  if (['rejected', 'superseded'].includes(status)) return 'default'
  return 'gold'
}

function isPublishedVersion(row = {}) {
  const releaseKind = String(row.release_kind || '').toLowerCase()
  const snapshotType = String(row.snapshot_type || '').toLowerCase()
  const status = String(row.status || '').toLowerCase()
  return releaseKind === 'published'
    || (!releaseKind && snapshotType === 'published_release')
    || (!releaseKind && !snapshotType && status === 'published')
}

function isCheckpoint(row = {}) {
  const releaseKind = String(row.release_kind || '').toLowerCase()
  const snapshotType = String(row.snapshot_type || '').toLowerCase()
  const status = String(row.status || '').toLowerCase()
  return releaseKind === 'checkpoint'
    || snapshotType === 'rollback_checkpoint'
    || ['rollback', 'checkpoint'].includes(status)
}

function formatTime(value) {
  return formatAppDateTime(value) || '-'
}

function resetSnapshot() {
  selectedVersion.value = null
  selectedRevision.value = null
  snapshotOverview.value = null
  selectedObjectKey.value = ''
}

function resetDiff() {
  diffBaseVersion.value = null
  comparedVersion.value = null
  versionDiff.value = null
}

function unwrapPayload(response) {
  return response?.data?.data || response?.data || response || {}
}

async function viewRegistry(row) {
  const targetVersionId = versionId(row)
  if (!targetVersionId) {
    message.error(t('缺少已固化版本编号，暂时无法读取应用使用信息'))
    return
  }
  registryVisible.value = true
  registryLoading.value = true
  registryPackage.value = null
  registryError.value = ''
  try {
    const response = await api.ontology.getRegistry(
      Number(props.projectId),
      Number(props.ontologyId),
      { version_id: targetVersionId },
    )
    registryPackage.value = unwrapPayload(response)
  } catch (error) {
    registryError.value = error?.response?.data?.detail || error?.message || t('应用使用信息读取失败')
  } finally {
    registryLoading.value = false
  }
}

async function viewRevision(row) {
  resetDiff()
  selectedVersion.value = null
  selectedRevision.value = row
  snapshotLoading.value = true
  try {
    const response = await api.ontology.getRevision(Number(props.projectId), Number(props.ontologyId), row.id)
    const payload = unwrapPayload(response)
    snapshotOverview.value = buildOntologySnapshotOverview({
      ontology: { ...props.ontology, version: `草稿留档 ${row.revision_no || row.id}` },
      snapshot: payload.snapshot || {},
    })
    selectedObjectKey.value = snapshotOverview.value.objects[0]?.key || ''
  } catch (error) {
    snapshotOverview.value = null
    message.error(error?.response?.data?.detail || error?.message || t('草稿留档读取失败'))
  } finally {
    snapshotLoading.value = false
  }
}

async function viewVersion(row) {
  resetDiff()
  selectedRevision.value = null
  selectedVersion.value = row
  snapshotLoading.value = true
  try {
    const response = await api.ontology.getVersionSnapshot(
      Number(props.projectId),
      Number(props.ontologyId),
      versionId(row),
      isCheckpoint(row) ? { include_checkpoints: true } : {},
    )
    const payload = unwrapPayload(response)
    snapshotOverview.value = buildOntologySnapshotOverview({
      ontology: { ...props.ontology, ...row, version: row.displayVersion, status: isCheckpoint(row) ? 'checkpoint' : 'published' },
      snapshot: payload.snapshot || {},
      mappings: payload.release_manifest?.mapping_definitions
        || payload.release_manifest?.rollback_source_manifest?.mapping_definitions
        || payload.release_manifest?.mapping_snapshot?.mapping_definitions
        || payload.release_manifest?.rollback_source_manifest?.mapping_snapshot?.mapping_definitions
        || [],
    })
    selectedObjectKey.value = snapshotOverview.value.objects[0]?.key || ''
  } catch (error) {
    snapshotOverview.value = null
    message.error(error?.response?.data?.detail || error?.message || t('版本快照读取失败'))
  } finally {
    snapshotLoading.value = false
  }
}

function closeSnapshot() {
  resetSnapshot()
}

function closeDiff() {
  resetDiff()
  diffCanvasOpen.value = false
}

function snapshotPayload(response) {
  const payload = unwrapPayload(response)
  return payload?.snapshot || payload?.graph || payload?.model_json || payload || {}
}

watch(() => props.activeSection, () => {
  if (props.navigationMode !== 'external') return
  resetSnapshot()
  resetDiff()
})

function versionId(row = {}) {
  return Number(row.version_id || row.id || 0)
}

function versionName(row = {}) {
  const safeRow = row || {}
  return safeRow.version || safeRow.release_version || safeRow.displayVersion || t('该历史版本')
}

function qualityLabel(row = {}) {
  const value = String(row.release_quality_status || '').toLowerCase()
  return {
    passed: t('发布时校验通过'),
    released_with_waiver: t('带保留项发布'),
    legacy_unverified: t('未保留校验记录'),
  }[value] || ''
}

function freshnessLabel(row = {}) {
  const status = String(row.freshness?.status || row.freshness_status || '').toLowerCase()
  return {
    fresh: t('当前仍适用'),
    stale: t('需要重新确认来源或目标环境'),
    unverified: t('未重新核验当前环境'),
    not_evaluated: t('尚未核验当前环境'),
  }[status] || ''
}

function freshnessDetailLabel(value) {
  return {
    fresh: t('当前环境已核验'),
    stale: t('当前环境已变化'),
    unverified: t('尚未重新核验'),
    not_evaluated: t('尚未重新核验'),
  }[String(value || '').toLowerCase()] || t('未保留当前环境信息')
}

function staleReasonLabel(value) {
  return {
    source_schema: t('来源结构已变化'),
    source_context: t('来源上下文已变化'),
    target_context: t('目标环境已变化'),
    preview: t('样例检查需要重新执行'),
    data_preview: t('样例检查需要重新执行'),
    llm_runtime: t('AI 运行配置已变化'),
    prompt: t('AI 生成说明已变化'),
  }[String(value || '').toLowerCase()] || String(value || '')
}

function snapshotDescription() {
  if (selectedVersion.value) {
    return selectedVersion.value.change_summary || selectedVersion.value.comment || t('未填写版本说明')
  }
  return selectedRevision.value?.change_set_id ? t('已保存本次结构修改') : t('根据当时本体结构保存')
}

function changeLabel(group, item = {}) {
  const source = item.after || item.before || item
  if (group === 'domains') return source.name_zh || source.display_name || source.name || source.domain_key || source.name_en || t('未命名业务域')
  if (group === 'classes') return source.name_zh || source.display_name || source.class_name || source.entity_key || source.name || t('未命名对象')
  if (group === 'attributes') return [
    source.object_name || source.entity_name || source.class_name || source.entity_key || source.object_key,
    source.name_zh || source.display_name || source.attribute_name || source.attribute_key || source.property_key || source.name,
  ].filter(Boolean).join(' · ') || t('未命名属性')
  if (group === 'attribute_constraints') return [
    source.entity_name || source.entity_key || source.entity_key,
    source.attribute_key || source.attr_key || source.name,
  ].filter(Boolean).join(' · ') || t('属性约束')
  if (group === 'relationships') return source.edge_alias || source.name_zh || source.relationship_key || source.edge_name || source.name || t('未命名关系')
  if (group === 'mapping_definitions') return [
    source.source_field || source.source_column || source.field_name || source.source?.field_name,
    source.target_attribute || source.attribute_key || source.target?.attribute_name || source.target?.attribute_key,
  ].filter(Boolean).join(' → ') || source.display_name || source.name || t('字段映射')
  if (group === 'mapping_rules') return source.display_name || source.name || source.target_attribute || source.mapping_definition_id || t('字段映射规则')
  if (group === 'source_schema') return source.table_name || source.table_ref || source.source_name || source.datasource_name || t('来源结构')
  return t('发布校验结果')
}

function changeDescription(kind) {
  const prefix = diffBaseVersion.value ? t('对比版本') : t('草稿')
  return {
    added: t('{0}新增', [prefix]),
    removed: t('{0}已移除', [prefix]),
    modified: t('已有定义已调整'),
  }[kind] || ''
}

async function compareVersion(row) {
  const targetVersionId = versionId(row)
  if (!targetVersionId) {
    message.error(t('缺少历史版本编号，暂时无法比较'))
    return
  }
  snapshotOverview.value = null
  selectedVersion.value = null
  selectedRevision.value = null
  diffBaseVersion.value = null
  comparedVersion.value = row
  versionDiff.value = null
  diffLoading.value = true
  diffCanvasOpen.value = true
  try {
    const [response, targetSnapshotResponse, draftResponse] = await Promise.all([
      api.ontology.getVersionDiff(
        Number(props.projectId),
        Number(props.ontologyId),
        versionName(row),
        targetVersionId,
      ),
      api.ontology.getVersionSnapshot(Number(props.projectId), Number(props.ontologyId), targetVersionId),
      api.ontology.getModel(Number(props.projectId), Number(props.ontologyId)),
    ])
    versionDiff.value = unwrapPayload(response)
    diffTargetGraph.value = snapshotPayload(targetSnapshotResponse)
    diffDraftGraph.value = snapshotPayload(draftResponse)
  } catch (error) {
    resetDiff()
    diffCanvasOpen.value = false
    message.error(error?.response?.data?.detail || error?.message || t('版本差异读取失败'))
  } finally {
    diffLoading.value = false
  }
}

async function compareHistoryVersions() {
  const base = comparisonVersionRows.value.find(item => versionId(item) === Number(comparisonBaseVersionId.value))
  const target = comparisonVersionRows.value.find(item => versionId(item) === Number(comparisonTargetVersionId.value))
  if (!base || !target) {
    message.warning(t('请先选择两个版本进行对比'))
    return
  }
  if (versionId(base) === versionId(target)) {
    message.warning(t('请选择两个不同的版本'))
    return
  }
  resetSnapshot()
  diffBaseVersion.value = base
  comparedVersion.value = target
  versionDiff.value = null
  diffLoading.value = true
  diffCanvasOpen.value = true
  try {
    const [response, baseSnapshotResponse, targetSnapshotResponse] = await Promise.all([
      api.ontology.getVersionDiff(
        Number(props.projectId),
        Number(props.ontologyId),
        versionName(target),
        versionId(target),
        {
          base_version: versionName(base),
          base_version_id: versionId(base),
        },
      ),
      api.ontology.getVersionSnapshot(Number(props.projectId), Number(props.ontologyId), versionId(base)),
      api.ontology.getVersionSnapshot(Number(props.projectId), Number(props.ontologyId), versionId(target)),
    ])
    versionDiff.value = unwrapPayload(response)
    diffDraftGraph.value = snapshotPayload(baseSnapshotResponse)
    diffTargetGraph.value = snapshotPayload(targetSnapshotResponse)
  } catch (error) {
    resetDiff()
    diffCanvasOpen.value = false
    message.error(error?.response?.data?.detail || error?.message || t('历史版本对比失败'))
  } finally {
    diffLoading.value = false
  }
}

function handleDiffCanvasOpenUpdate(value) {
  if (value) {
    diffCanvasOpen.value = true
    return
  }
  closeDiff()
}

function confirmRestore(row) {
  const targetVersionId = versionId(row)
  if (!targetVersionId) {
    message.error(t('缺少历史版本编号，暂时无法恢复'))
    return
  }
  Modal.confirm({
    title: t('恢复 {0} 为草稿', [versionName(row)]),
    content: t('当前草稿会被这份历史版本替换。恢复操作不会删除或修改任何已固化版本；恢复后需要重新检查字段映射和映射规则，重新生成待提交版本。'),
    okText: t('恢复为草稿'),
    okType: 'danger',
    cancelText: t('取消'),
    async onOk() {
      restoringVersionId.value = targetVersionId
      try {
        const response = await api.ontology.rollbackVersion(
          Number(props.projectId),
          Number(props.ontologyId),
          versionName(row),
          targetVersionId,
        )
        const result = unwrapPayload(response)
        message.success(t('已将 {0} 恢复为草稿', [versionName(row)]))
        resetSnapshot()
        resetDiff()
        emit('restored', result)
      } catch (error) {
        message.error(error?.response?.data?.detail || error?.message || t('恢复历史版本失败'))
        throw error
      } finally {
        restoringVersionId.value = null
      }
    },
  })
}
</script>

<template>
  <section class="version-history">
    <div v-if="!snapshotOverview && !snapshotLoading && !comparedVersion && !diffLoading" class="version-workspace">
      <header class="version-header">
        <div><span>{{ $t('本体生命周期') }}</span><h2>{{ $t('版本与变更') }}</h2><p>{{ $t('在这里查看每次草稿留档、待提交版本和已固化版本，并按需要恢复历史版本。') }}</p></div>
        <a-segmented v-if="navigationMode !== 'external'" v-model:value="selectedSection" :options="[
          { label: $t('草稿留档 \u007b0\u007d', [revisionRows.length]), value: 'revisions' },
          { label: $t('待提交版本 \u007b0\u007d', [candidateRows.length]), value: 'candidates' },
          { label: $t('已固化版本 \u007b0\u007d', [publishedVersionRows.length]), value: 'versions' },
          { label: $t('恢复记录 \u007b0\u007d', [checkpointRows.length]), value: 'checkpoints' },
        ]" />
      </header>

      <section v-if="comparisonVersionRows.length >= 2" class="version-compare-picker">
        <div class="version-compare-picker__copy"><strong>{{ $t('版本之间的差异') }}</strong><span>{{ $t('选择两个已固化版本进行对比，帮助判断是否需要恢复。') }}</span></div>
        <a-select v-model:value="comparisonBaseVersionId" size="small" :placeholder="$t('选择基准版本')" class="version-compare-select">
          <a-select-option v-for="row in comparisonVersionRows" :key="`base-${versionId(row)}`" :value="versionId(row)">{{ row.displayVersion }}</a-select-option>
        </a-select>
        <span class="version-compare-separator">{{ $t('与') }}</span>
        <a-select v-model:value="comparisonTargetVersionId" size="small" :placeholder="$t('选择对比版本')" class="version-compare-select">
          <a-select-option v-for="row in comparisonVersionRows" :key="`target-${versionId(row)}`" :value="versionId(row)">{{ row.displayVersion }}</a-select-option>
        </a-select>
        <a-button size="small" @click="compareHistoryVersions"><SwapOutlined />{{ $t('查看版本差异') }}</a-button>
      </section>

      <div v-if="selectedSection === 'revisions'" class="version-list version-list--bounded">
        <article v-for="row in revisionRows" :key="row.id" class="version-row">
          <div class="version-row__icon"><FileSearchOutlined /></div>
          <div class="version-row__copy"><strong>{{ row.displayVersion }}</strong><span>{{ $t('保存于 \u007b0\u007d', [formatTime(row.created_at)]) }}</span><small>{{ row.change_set_id ? $t('本次修改已留档') : $t('根据当时本体结构保存') }}</small></div>
          <a-button size="small" @click="viewRevision(row)"><EyeOutlined />{{ $t('查看全景') }}</a-button>
        </article>
        <a-empty v-if="!revisionRows.length" :description="$t('还没有保存过草稿留档')" />
      </div>

      <div v-else-if="selectedSection === 'candidates'" class="version-list version-list--bounded">
        <article v-for="row in candidateRows" :key="row.id" class="version-row">
          <div class="version-row__icon version-row__icon--warning"><FileSearchOutlined /></div>
          <div class="version-row__copy"><strong>{{ row.version || $t('待提交版本 \u007b0\u007d', [row.id]) }}</strong><span>{{ statusLabel(row.status) }} · {{ formatTime(row.created_at || row.updated_at) }}</span><small>{{ row.description || row.change_summary || $t('等待确认后固化') }}</small></div>
          <a-tag :color="statusColor(row.status)">{{ statusLabel(row.status) }}</a-tag>
        </article>
        <a-empty v-if="!candidateRows.length" :description="$t('当前没有待提交版本')" />
      </div>

      <div v-else-if="selectedSection === 'versions'" class="version-list version-list--bounded">
        <article v-for="row in publishedVersionRows" :key="row.version_id" class="version-row">
          <div class="version-row__icon version-row__icon--success"><FileSearchOutlined /></div>
          <div class="version-row__copy"><strong>{{ row.displayVersion }}</strong><span>{{ $t('固化于 \u007b0\u007d · \u007b1\u007d 个对象 · \u007b2\u007d 个属性', [formatTime(row.published_at || row.created_at), row.class_count || 0, row.attribute_count || 0]) }}</span><small>{{ row.change_summary || row.comment || $t('已固化的本体版本') }}<template v-if="qualityLabel(row)"> · {{ qualityLabel(row) }}</template><template v-if="freshnessLabel(row)"> · {{ freshnessLabel(row) }}</template></small></div>
              <div class="version-row__actions">
                <a-button size="small" @click="viewVersion(row)"><EyeOutlined />{{ $t('查看全景') }}</a-button>
                <a-button size="small" @click="viewRegistry(row)"><ApiOutlined />{{ $t('应用使用信息') }}</a-button>
                <a-button size="small" @click="compareVersion(row)"><SwapOutlined />{{ $t('与草稿对比') }}</a-button>
            <a-button size="small" danger :loading="restoringVersionId === versionId(row)" @click="confirmRestore(row)"><RollbackOutlined />{{ $t('恢复为草稿') }}</a-button>
          </div>
        </article>
        <a-empty v-if="!publishedVersionRows.length" :description="$t('尚未固化本体版本')" />
      </div>

      <div v-else class="version-list version-list--bounded">
        <article v-for="row in checkpointRows" :key="row.version_id" class="version-row">
          <div class="version-row__icon"><FileSearchOutlined /></div>
          <div class="version-row__copy"><strong>{{ row.displayVersion }}</strong><span>{{ $t('保存于 \u007b0\u007d', [formatTime(row.published_at || row.created_at)]) }}</span><small>{{ $t('这是一条恢复操作记录，可查看当时恢复后的本体全景；不能再次作为恢复目标。') }}</small></div>
          <a-button size="small" @click="viewVersion(row)"><EyeOutlined />{{ $t('查看全景') }}</a-button>
        </article>
        <a-empty v-if="!checkpointRows.length" :description="$t('尚未执行过版本恢复')" />
      </div>
    </div>

    <a-spin v-else-if="comparedVersion || diffLoading" :spinning="diffLoading">
      <header class="snapshot-header"><div><span>{{ $t('版本差异') }}</span><h2>{{ diffTitle }}</h2><p>{{ $t('\u007b0\u007d 不会修改任何版本内容。', [diffContext]) }}</p></div><a-button @click="closeDiff"><ArrowLeftOutlined />{{ $t('返回版本列表') }}</a-button></header>
      <div v-if="versionDiff" class="diff-workspace">
        <section class="diff-summary">
          <div v-for="group in diffGroups" :key="group.key" class="diff-summary-item">
            <span>{{ group.label }}</span>
            <strong>{{ group.counts.added + group.counts.removed + group.counts.modified }}</strong>
            <small><em v-if="group.counts.added">{{ $t('新增 \u007b0\u007d', [group.counts.added]) }}</em><em v-if="group.counts.removed">{{ $t('移除 \u007b0\u007d', [group.counts.removed]) }}</em><em v-if="group.counts.modified">{{ $t('调整 \u007b0\u007d', [group.counts.modified]) }}</em><template v-if="!group.counts.added && !group.counts.removed && !group.counts.modified">{{ $t('没有变化') }}</template></small>
          </div>
        </section>
        <section v-for="group in diffGroups" :key="group.key" class="diff-group">
          <header><div><strong>{{ group.label }}</strong><span>{{ diffBaseVersion ? $t('从 \u007b0\u007d 到 \u007b1\u007d', [diffBaseVersion.displayVersion, comparedVersion?.displayVersion || versionName(comparedVersion)]) : $t('与 \u007b0\u007d 相比', [comparedVersion?.displayVersion || versionName(comparedVersion)]) }}</span></div><a-tag v-if="group.counts.added + group.counts.removed + group.counts.modified" color="blue">{{ $t('\u007b0\u007d 项变化', [group.counts.added + group.counts.removed + group.counts.modified]) }}</a-tag><a-tag v-else>{{ $t('无变化') }}</a-tag></header>
          <div v-if="group.counts.added + group.counts.removed + group.counts.modified" class="diff-change-list">
            <div v-for="kind in ['added', 'removed', 'modified']" :key="kind">
              <article v-for="item in group.changes[kind] || []" :key="`${kind}-${changeLabel(group.key, item)}`" :class="['diff-change-row', `diff-change-row--${kind}`]"><span>{{ changeDescription(kind) }}</span><strong>{{ changeLabel(group.key, item) }}</strong></article>
            </div>
          </div>
          <p v-else>{{ $t('这一部分与当前草稿一致。') }}</p>
        </section>
      </div>
      <div v-else-if="!diffLoading" class="snapshot-loading"><a-empty :description="$t('暂时无法读取版本差异')" /></div>
    </a-spin>

    <a-spin v-else-if="snapshotOverview" :spinning="snapshotLoading">
      <header class="snapshot-header"><div><span>{{ $t('历史版本全景') }}</span><h2>{{ selectedVersion?.displayVersion || selectedRevision?.displayVersion }}</h2><p>{{ $t('这里展示该历史版本的完整对象、属性、关系和字段映射，不会混入当前草稿。') }}</p></div><a-button @click="closeSnapshot"><ArrowLeftOutlined />{{ $t('返回版本列表') }}</a-button></header>
      <section class="snapshot-summary">
        <div class="snapshot-metrics"><div v-for="item in snapshotMetrics" :key="item.label"><strong>{{ item.value }}</strong><span>{{ item.label }}</span></div></div>
        <div class="snapshot-summary-copy snapshot-summary-copy--domains"><strong>{{ $t('业务域') }}</strong><div v-if="snapshotDomains.length" class="snapshot-domain-list"><span v-for="item in snapshotDomains" :key="item.hierarchyPath" class="snapshot-domain-item"><b>{{ item.hierarchyPath }}</b><small>{{ $t('\u007b0\u007d 个对象', [item.objectCount]) }}</small></span></div><span v-else>{{ $t('该版本未划分业务域') }}</span></div>
        <div class="snapshot-summary-copy"><strong>{{ $t('版本说明') }}</strong><span>{{ snapshotDescription() }}</span></div>
        <div class="snapshot-summary-copy snapshot-summary-copy--decision"><strong>{{ $t('恢复建议') }}</strong><span>{{ selectedSnapshotDecision }}</span></div>
        <div v-if="selectedVersion" class="snapshot-summary-copy"><strong>{{ $t('发布时检查') }}</strong><span>{{ qualityLabel(selectedVersion) || $t('未保留检查记录') }}</span></div>
        <div v-if="selectedVersion" class="snapshot-summary-copy"><strong>{{ $t('当前可用性') }}</strong><span>{{ freshnessDetailLabel(selectedSnapshotFreshness) }}</span><small v-if="selectedSnapshotStaleReasons.length">{{ selectedSnapshotStaleReasons.map(staleReasonLabel).filter(Boolean).join('、') }}</small></div>
        <div v-if="selectedVersion" class="snapshot-summary-copy"><strong>{{ $t('已知问题') }}</strong><span>{{ Number(selectedVersion.known_defect_count || 0) ? $t('\u007b0\u007d 项已记录', [selectedVersion.known_defect_count]) : $t('没有已记录问题') }}</span></div>
        <div v-if="selectedVersion" class="snapshot-summary-copy"><strong>{{ $t('版本组成') }}</strong><span>{{ selectedSnapshotComposition }}</span></div>
        <div v-if="selectedSnapshotSourceVersion" class="snapshot-summary-copy"><strong>{{ $t('恢复来源') }}</strong><span>{{ selectedSnapshotSourceVersion }}</span></div>
      </section>
      <div class="snapshot-layout">
        <aside class="snapshot-objects"><strong>{{ $t('版本中的对象') }}</strong><button v-for="object in snapshotOverview.objects" :key="object.key" type="button" :class="{ active: selectedObject?.key === object.key }" @click="selectedObjectKey = object.key"><span>{{ object.name }}</span><small>{{ $t('\u007b0\u007d 个属性', [object.attributeCount]) }}</small></button><a-empty v-if="!snapshotOverview.objects.length" :image="false" :description="$t('这个版本没有对象')" /></aside>
        <OntologyObjectDetail v-if="selectedObject" :project-id="projectId" :ontology-id="ontologyId" :object="selectedObject" :relations="snapshotOverview.relations" :mappings="snapshotOverview.mappings" read-only />
        <a-empty v-else :description="$t('请选择快照对象')" />
      </div>
    </a-spin>
    <div v-else-if="snapshotLoading" class="snapshot-loading">
      <a-spin :tip="$t('正在读取历史快照')" />
    </div>
    <WorkbenchVersionDiffCanvas
      :open="diffCanvasOpen"
      :loading="diffLoading"
      :diff="versionDiff"
      :draft-graph="diffDraftGraph"
      :target-graph="diffTargetGraph"
      :source-label="diffBaseVersion?.displayVersion || $t('当前草稿')"
      :target-label="comparedVersion?.displayVersion || versionName(comparedVersion)"
      @update:open="handleDiffCanvasOpenUpdate"
    />
    <a-drawer
      v-model:open="registryVisible"
      :title="$t('应用使用信息')"
      width="min(620px, 92vw)"
      destroy-on-close
    >
      <a-spin :spinning="registryLoading">
        <div v-if="registryError" class="registry-error">{{ registryError }}</div>
        <template v-else-if="registryPackage">
          <div class="registry-notice">{{ $t('应用必须绑定具体版本，不能直接使用草稿。') }}</div>
          <dl class="registry-meta">
            <div><dt>{{ $t('本体版本') }}</dt><dd>{{ registryPackage.ontology?.version || '-' }}</dd></div>
            <div><dt>{{ $t('版本状态') }}</dt><dd>{{ $t('已固化，可供应用绑定') }}</dd></div>
          </dl>
          <div class="registry-capability-summary">
            <span>{{ $t('对象 \u007b0\u007d', [registryStats.object_count || 0]) }}</span>
            <span>{{ $t('关系 \u007b0\u007d', [registryStats.relationship_count || 0]) }}</span>
            <span>{{ $t('业务操作 \u007b0\u007d', [registryStats.action_count || 0]) }}</span>
            <span>{{ $t('计算能力 \u007b0\u007d', [registryStats.function_count || 0]) }}</span>
          </div>
          <details class="registry-json-details">
            <summary>{{ $t('查看详细数据（高级）') }}</summary>
            <pre class="registry-json">{{ registryJson }}</pre>
          </details>
        </template>
        <a-empty v-else :description="$t('暂无应用使用信息')" />
      </a-spin>
    </a-drawer>
  </section>
</template>

<style scoped>
.version-history { min-width: 0; }
.version-header,
.snapshot-header { display: flex; align-items: flex-start; justify-content: space-between; gap: 16px; margin-bottom: 16px; }
.version-header > div,
.snapshot-header > div { display: grid; gap: 3px; }
.version-header span,
.snapshot-header span { color: #738096; font-size: 11px; }
.version-header h2,
.snapshot-header h2 { margin: 0; color: #1f2937; font-size: 18px; }
.version-header p,
.snapshot-header p { margin: 3px 0 0; color: #667085; font-size: 12px; }
.version-compare-picker { display: grid; grid-template-columns: minmax(180px, 1fr) minmax(150px, .72fr) auto minmax(150px, .72fr) auto; align-items: center; gap: 8px; margin-bottom: 14px; padding: 10px 12px; border: 1px solid #dbe5f4; border-radius: 6px; background: #f8fbff; }
.version-compare-picker__copy { min-width: 0; display: grid; gap: 2px; }
.version-compare-picker__copy strong { color: #334155; font-size: 12px; }
.version-compare-picker__copy span { color: #64748b; font-size: 11px; }
.version-compare-select { min-width: 0; }
.version-compare-separator { color: #64748b; font-size: 12px; }
.version-list { display: grid; gap: 8px; }
.version-list--bounded { max-height: min(520px, calc(100vh - 360px)); overflow: auto; padding: 2px 4px 2px 0; scrollbar-gutter: stable; }
.version-row { display: grid; grid-template-columns: 30px minmax(0, 1fr) auto; align-items: center; gap: 11px; padding: 13px; border: 1px solid #e7ebf1; border-radius: 6px; background: #fff; }
.version-row__icon { display: grid; width: 28px; height: 28px; place-items: center; border-radius: 5px; background: #eef3ff; color: #466ac0; }
.version-row__icon--warning { background: #fff6e6; color: #b7791f; }
.version-row__icon--success { background: #ebf8f2; color: #187957; }
.version-row__copy { min-width: 0; display: grid; gap: 3px; }
.version-row__copy strong { overflow: hidden; color: #344054; font-size: 13px; text-overflow: ellipsis; white-space: nowrap; }
.version-row__copy span,
.version-row__copy small { overflow: hidden; color: #7a8495; font-size: 11px; text-overflow: ellipsis; white-space: nowrap; }
.version-row__actions { display: inline-flex; flex-wrap: wrap; justify-content: flex-end; gap: 6px; }
.registry-notice { margin-bottom: 14px; padding: 10px 12px; border: 1px solid #dbe5f4; border-radius: 5px; background: #f8fbff; color: #475467; font-size: 12px; line-height: 1.6; }
.registry-error { padding: 10px 12px; border: 1px solid #f2caca; border-radius: 5px; background: #fff7f7; color: #a33a3a; font-size: 12px; }
.registry-meta { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 8px; margin: 0 0 14px; }
.registry-meta div { min-width: 0; padding: 9px 10px; border: 1px solid #e7ebf1; border-radius: 5px; background: #fff; }
.registry-meta dt { color: #7a8495; font-size: 10px; }
.registry-meta dd { margin: 3px 0 0; overflow: hidden; color: #344054; font-size: 12px; text-overflow: ellipsis; white-space: nowrap; }
.registry-capability-summary { display: flex; flex-wrap: wrap; gap: 7px; margin-bottom: 14px; color: #475467; font-size: 11px; }
.registry-capability-summary span { padding: 4px 7px; border: 1px solid #e2e8f0; border-radius: 4px; background: #fafbfd; }
.registry-json-details { border-top: 1px solid #e7ebf1; padding-top: 12px; }
.registry-json-details summary { color: #466ac0; cursor: pointer; font-size: 12px; }
.registry-json { max-height: 430px; margin: 10px 0 0; padding: 10px; overflow: auto; border-radius: 5px; background: #101828; color: #d0d5dd; font-size: 11px; line-height: 1.5; white-space: pre-wrap; word-break: break-word; }
.snapshot-loading { display: grid; min-height: 320px; place-items: center; }
.snapshot-header { padding-bottom: 15px; border-bottom: 1px solid #e7ebf1; }
.snapshot-summary { display: grid; grid-template-columns: minmax(260px, .9fr) repeat(3, minmax(170px, .55fr)); gap: 12px; margin-bottom: 16px; }
.snapshot-metrics { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); border: 1px solid #e2e8f0; border-radius: 6px; background: #fff; }
.snapshot-metrics div { display: grid; gap: 1px; padding: 9px 11px; border-right: 1px solid #e2e8f0; }
.snapshot-metrics div:last-child { border-right: 0; }
.snapshot-metrics strong { color: #182338; font-size: 18px; line-height: 22px; }
.snapshot-metrics span,
.snapshot-summary-copy span { color: #64748b; font-size: 11px; line-height: 17px; }
.snapshot-summary-copy { display: grid; align-content: start; gap: 4px; padding: 9px 11px; border: 1px solid #e2e8f0; border-radius: 6px; background: #fff; }
.snapshot-summary-copy strong { color: #475467; font-size: 11px; }
.snapshot-summary-copy small { color: #a15c16; font-size: 10px; line-height: 15px; }
.snapshot-summary-copy--domains { grid-column: span 2; }
.snapshot-domain-list { display: flex; flex-wrap: wrap; gap: 5px; max-height: 128px; overflow: auto; padding-right: 3px; scrollbar-gutter: stable; }
.snapshot-domain-item { display: inline-flex; align-items: baseline; gap: 4px; min-width: 0; max-width: 100%; padding: 3px 6px; border: 1px solid #e8edf4; border-radius: 4px; background: #fafcff; }
.snapshot-domain-item b { overflow: hidden; color: #475467; font-size: 11px; font-weight: 500; text-overflow: ellipsis; white-space: nowrap; }
.snapshot-domain-item small { flex: none; color: #7a8495; }
.snapshot-summary-copy--decision { grid-column: span 2; }
.snapshot-layout { display: grid; grid-template-columns: 220px minmax(0, 1fr); gap: 18px; }
.snapshot-objects { display: grid; align-content: start; gap: 3px; max-height: min(560px, calc(100vh - 360px)); overflow: auto; padding: 12px 8px 12px 12px; border: 1px solid #e7ebf1; border-radius: 6px; background: #fff; scrollbar-gutter: stable; }
.snapshot-objects > strong { margin-bottom: 7px; color: #667085; font-size: 11px; }
.snapshot-objects button { display: grid; gap: 2px; padding: 8px 9px; border: 0; border-radius: 4px; background: transparent; color: #344054; cursor: pointer; text-align: left; }
.snapshot-objects button:hover,
.snapshot-objects button.active { background: #eef3ff; color: #245dc7; }
.snapshot-objects button span { overflow: hidden; font-size: 12px; text-overflow: ellipsis; white-space: nowrap; }
.snapshot-objects button small { color: #7a8495; font-size: 10px; }
.snapshot-objects button.active small { color: #5078c7; }
.diff-workspace { display: grid; gap: 12px; }
.diff-summary { display: grid; grid-template-columns: repeat(8, minmax(92px, 1fr)); gap: 8px; }
.diff-summary-item { display: grid; gap: 3px; min-width: 0; padding: 10px 11px; border: 1px solid #e2e8f0; border-radius: 6px; background: #fff; }
.diff-summary-item > span { color: #64748b; font-size: 11px; }
.diff-summary-item strong { color: #182338; font-size: 20px; line-height: 24px; }
.diff-summary-item small { display: flex; flex-wrap: wrap; gap: 4px; color: #94a3b8; font-size: 10px; }
.diff-summary-item em { padding: 1px 4px; border-radius: 3px; background: #f1f5f9; color: #475569; font-style: normal; }
.diff-group { overflow: hidden; border: 1px solid #e2e8f0; border-radius: 6px; background: #fff; }
.diff-group > header { display: flex; align-items: center; justify-content: space-between; gap: 10px; padding: 10px 12px; border-bottom: 1px solid #eef2f6; background: #fafbfd; }
.diff-group > header > div { display: grid; gap: 2px; min-width: 0; }
.diff-group > header strong { color: #344054; font-size: 13px; }
.diff-group > header span,
.diff-group > p { color: #7a8495; font-size: 11px; }
.diff-group > p { margin: 0; padding: 11px 12px; }
.diff-change-list { display: grid; gap: 0; max-height: min(420px, calc(100vh - 420px)); overflow: auto; scrollbar-gutter: stable; }
.diff-change-row { display: grid; grid-template-columns: 88px minmax(0, 1fr); gap: 10px; align-items: center; padding: 8px 12px; border-top: 1px solid #f0f3f7; }
.diff-change-row:first-child { border-top: 0; }
.diff-change-row span { width: max-content; max-width: 100%; padding: 2px 6px; border-radius: 3px; background: #f1f5f9; color: #475569; font-size: 10px; }
.diff-change-row strong { overflow: hidden; color: #475467; font-size: 12px; text-overflow: ellipsis; white-space: nowrap; }
.diff-change-row--added span { background: #ecfdf3; color: #027a48; }
.diff-change-row--removed span { background: #fef3f2; color: #b42318; }
.diff-change-row--modified span { background: #fffaeb; color: #b54708; }
@media (max-width: 980px) {
  .version-compare-picker { grid-template-columns: 1fr 1fr auto; }
  .version-compare-picker__copy { grid-column: 1 / -1; }
  .version-compare-separator { display: none; }
  .snapshot-summary { grid-template-columns: 1fr 1fr; }
  .snapshot-metrics { grid-column: 1 / -1; }
  .snapshot-summary-copy--decision { grid-column: span 2; }
  .snapshot-summary-copy--domains { grid-column: span 2; }
  .diff-summary { grid-template-columns: repeat(3, minmax(0, 1fr)); }
}
@media (min-width: 981px) and (max-width: 1280px) {
  .diff-summary { grid-template-columns: repeat(4, minmax(0, 1fr)); }
}
@media (max-width: 850px) {
  .version-header,
  .snapshot-header { flex-direction: column; }
  .snapshot-layout { grid-template-columns: 1fr; }
  .snapshot-objects { max-height: 210px; overflow: auto; }
  .version-row { grid-template-columns: 28px minmax(0, 1fr); }
  .version-row > .ant-btn,
  .version-row > .ant-tag,
  .version-row > .version-row__actions { grid-column: 2; justify-self: start; }
  .version-row__actions { justify-content: flex-start; }
}
@media (max-width: 620px) {
  .version-compare-picker { grid-template-columns: 1fr; }
  .snapshot-summary,
  .diff-summary { grid-template-columns: 1fr; }
  .snapshot-summary-copy--decision { grid-column: auto; }
  .snapshot-summary-copy--domains { grid-column: auto; }
  .snapshot-metrics { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .snapshot-metrics div:nth-child(2) { border-right: 0; }
  .snapshot-metrics div:nth-child(-n+2) { border-bottom: 1px solid #e2e8f0; }
}
.version-history .version-header span,
.version-history .snapshot-header span,
.version-history .version-header p,
.version-history .snapshot-header p,
.version-history .version-compare-picker__copy span,
.version-history .version-row__copy span,
.version-history .version-row__copy small,
.version-history .snapshot-objects button small { font-size: 12px; }
.version-history .version-header h2,
.version-history .snapshot-header h2 { font-size: 18px; }
.version-history .version-row__copy strong,
.version-history .snapshot-objects button span { font-size: 14px; }
</style>
