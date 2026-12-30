<script setup>
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue'
import { Modal, message } from 'ant-design-vue'
import { SearchOutlined } from '@ant-design/icons-vue'
import { modelingScopeLabel } from './modelingScopeState.js'
import { locateScopeConflictResource, modelingScopeConflictKey, relationshipScopeConflicts } from './modelingScopeConflictActions.js'
import { t } from '@/i18n'

const props = defineProps({
  open: { type: Boolean, default: false },
  treeData: { type: Array, default: () => [] },
  scope: { type: Object, default: () => ({}) },
  initialNode: { type: Object, default: null },
  // 从画布进来时带上的**预选**（画布上有多个表被选中时用；key 是资源树的节点 key）
  initialKeys: { type: Array, default: () => [] },
  initialImpact: { type: Object, default: null },
  previewing: { type: Boolean, default: false },
  saving: { type: Boolean, default: false },
})

const emit = defineEmits([
  'update:open',
  'preview-impact',
  'confirm-save',
  'resolve-conflict',
  'refresh-scope',
  'resolve-stale-rule',
  'locate-mapping',
  'edit-relationship',
])

const scopeOptions = [
  { label: t('继承上级'), value: 'inherit' },
  { label: t('参与建模'), value: 'include' },
  { label: t('不参与建模'), value: 'exclude' },
]
const checkedKeys = ref([])
const expandedKeys = ref([])
const resourceTree = ref(null)
const resourceSection = ref(null)
const participationSettings = ref(null)
const conflictActionResult = ref('')
const directState = ref('inherit')
const reason = ref('')
const impact = ref(null)
const initializing = ref(false)
const revisionConflict = ref(false)
const targetStale = ref(false)
const refreshingScope = ref(false)
const persistedConflicts = computed(() => Array.isArray(props.scope?.conflicts) ? props.scope.conflicts : [])
const staleRules = computed(() => Array.isArray(props.scope?.stale_rules) ? props.scope.stale_rules : [])
const suppressedMappings = computed(() => Array.isArray(props.scope?.suppressed_mappings) ? props.scope.suppressed_mappings : [])
const checkedKeyValues = computed(() => (
  Array.isArray(checkedKeys.value)
    ? checkedKeys.value
    : Array.isArray(checkedKeys.value?.checked)
      ? checkedKeys.value.checked
      : []
))

function flatten(nodes = [], parentTitle = '', result = []) {
  for (const node of nodes || []) {
    result.push({ node, parentTitle })
    flatten(node.children || [], [parentTitle, node.title].filter(Boolean).join(' / '), result)
  }
  return result
}

const flatNodes = computed(() => flatten(props.treeData))
const selectedNodes = computed(() => checkedKeyValues.value
  .map(key => flatNodes.value.find(item => String(item.node.key) === String(key))?.node)
  .filter(Boolean))
const singleSelectedNode = computed(() => selectedNodes.value.length === 1 ? selectedNodes.value[0] : null)
const selectedPath = computed(() => {
  const selected = flatNodes.value.find(item => item.node === singleSelectedNode.value)
  return selected ? [selected.parentTitle, selected.node.title].filter(Boolean).join(' / ') : ''
})
const impactDependencies = computed(() => (
  Array.isArray(impact.value?.dependencies) ? impact.value.dependencies : []
))
const impactNewDependencies = computed(() => (
  Array.isArray(impact.value?.new_dependencies)
    ? impact.value.new_dependencies
    : impactDependencies.value
))
const impactHistoricalDependencies = computed(() => (
  Array.isArray(impact.value?.historical_dependencies)
    ? impact.value.historical_dependencies
    : Array.isArray(impact.value?.existing_dependencies)
      ? impact.value.existing_dependencies
      : []
))
const impactResolvedDependencies = computed(() => (
  Array.isArray(impact.value?.resolved_dependencies) ? impact.value.resolved_dependencies : []
))
const impactConflictGroups = computed(() => summarizeConflicts(impactNewDependencies.value))
const impactHistoricalConflictGroups = computed(() => summarizeConflicts(impactHistoricalDependencies.value))
const impactResolvedConflictGroups = computed(() => summarizeConflicts(impactResolvedDependencies.value))
const persistedConflictGroups = computed(() => summarizeConflicts(persistedConflicts.value))
const actionableConflicts = computed(() => persistedConflicts.value.filter(item => item?.kind === 'field_mapping'))
const relationshipConflicts = computed(() => relationshipScopeConflicts([
  ...persistedConflicts.value, ...impactNewDependencies.value, ...impactHistoricalDependencies.value,
]))

function editRelationship(conflict) {
  conflictActionResult.value = t('已打开关联映射编辑；请保存并校验关系后刷新范围，未处理的问题会继续保留。')
  emit('edit-relationship', conflict)
}

async function adjustConflictScope(conflict) {
  const located = locateScopeConflictResource(props.treeData, conflict)
  if (!located) {
    conflictActionResult.value = t('当前资源树找不到此来源，请刷新资源树后重新定位。')
    return
  }
  searchKeyword.value = ''
  scopeLevel.value = 'all'
  scopeState.value = 'all'
  checkedKeys.value = [located.node.key]
  expandedKeys.value = [...new Set([...expandedKeys.value, ...located.ancestorKeys])]
  directState.value = located.node.modelingScope?.directState || 'inherit'
  reason.value = located.node.modelingScope?.reason || ''
  conflictActionResult.value = t('已定位来源，请在左侧调整参与方式并确认保存。恢复范围不会恢复关系的已验证状态，仍需保存并校验关系。')
  await nextTick()
  resourceSection.value?.scrollIntoView?.({ block: 'nearest', behavior: 'smooth' })
  resourceTree.value?.scrollTo?.({ key: located.node.key, align: 'auto' })
  participationSettings.value?.focus?.({ preventScroll: true })
}
const selectedSummary = computed(() => {
  if (!selectedNodes.value.length) return t('还没有选择资源')
  if (selectedNodes.value.length === 1) return selectedPath.value || selectedNodes.value[0].title || t('已选择 1 项资源')
  return t('已选择 {0} 项资源', [selectedNodes.value.length])
})
// 原因只做留痕（2026-09-16 用户拍板）：不再要求「排除/参与例外必须填原因」。
const canPreview = computed(() => selectedNodes.value.length > 0)
// UI 先展示本次影响；提交时服务端仍会在事务中重新核对。
const canSave = computed(() => selectedNodes.value.length > 0 && !revisionConflict.value && Boolean(impact.value?.impact_hash))
let generation = 0, timer
onBeforeUnmount(() => { generation++; clearTimeout(timer) })

watch(() => props.open, (nextOpen) => {
  generation++; clearTimeout(timer)
  if (!nextOpen) {
    initializing.value = false
    return
  }
  const node = props.initialNode
  initializing.value = true
  // 预选：优先用宿主给的 keys（画布多选），否则退回单个 initialNode
  checkedKeys.value = (Array.isArray(props.initialKeys) && props.initialKeys.length)
    ? [...props.initialKeys]
    : (node?.key ? [node.key] : [])
  directState.value = node?.modelingScope?.directState || 'inherit'
  reason.value = node?.modelingScope?.reason || ''
  impact.value = props.initialImpact || null
  revisionConflict.value = false
  targetStale.value = false
  conflictActionResult.value = ''
  nextTick(() => {
    initializing.value = false
    if (props.open && props.scope?.inline_preview !== false && canPreview.value && !impact.value && props.scope?.can_edit) timer = setTimeout(previewImpact, 250)
  })
}, { immediate: true })

watch([checkedKeys, directState, reason, () => props.scope?.revision], () => {
  generation++; clearTimeout(timer)
  if (initializing.value) return
  if (props.open && props.scope?.inline_preview !== false && canPreview.value && props.scope?.can_edit) timer = setTimeout(previewImpact, 250)
  impact.value = null
  revisionConflict.value = false
}, { deep: true, flush: 'sync' })

function scopeLabel(scope = {}) {
  return modelingScopeLabel(scope)
}

function nodeAnnotation(node = {}) {
  const raw = node.raw && typeof node.raw === 'object' ? node.raw : {}
  const candidates = node.nodeType === 'table'
    ? [
        node.tableAlias,
        raw.table_comment,
        raw.tableComment,
        raw.comment,
        raw.description,
      ]
    : node.nodeType === 'field'
      ? [
          raw.comment,
          raw.column_comment,
          raw.columnComment,
          raw.field_comment,
          raw.fieldComment,
          node.alias,
          node.subtitle,
          raw.semantic_description,
          raw.semanticDescription,
          raw.description,
        ]
      : [raw.description, raw.comment]
  const title = String(node.title || '').trim().toLowerCase()
  return candidates
    .map(value => String(value || '').trim())
    .find(value => value && value.toLowerCase() !== title) || ''
}

// ── 资源树快速筛选：关键词搜索 + 按层级 + 按状态过滤 ──
const searchKeyword = ref('')
const scopeLevel = ref('all')
const scopeLevelOptions = [
  { label: t('全部'), value: 'all' },
  { label: t('数据来源'), value: 'datasource' },
  { label: t('表'), value: 'table' },
  { label: t('字段'), value: 'field' },
]
const scopeState = ref('all')
const scopeStateOptions = [
  { label: t('全部状态'), value: 'all' },
  { label: t('参与建模'), value: 'include' },
  { label: t('不参与建模'), value: 'exclude' },
  { label: t('继承上级'), value: 'inherit' },
]

function nodeMatches(node = {}) {
  const levelOk = scopeLevel.value === 'all' || String(node.nodeType || '') === scopeLevel.value
  if (!levelOk) return false
  const state = scopeState.value
  const scope = node.modelingScope || {}
  if (state === 'include' && scope.effectiveState !== 'include') return false
  if (state === 'exclude' && scope.effectiveState !== 'exclude') return false
  if (state === 'inherit' && String(scope.directState || 'inherit') !== 'inherit') return false
  const keyword = searchKeyword.value.trim().toLowerCase()
  if (!keyword) return true
  const title = String(node.title || '').toLowerCase()
  const annotation = nodeAnnotation(node).toLowerCase()
  return title.includes(keyword) || annotation.includes(keyword)
}

// 过滤树：保留匹配节点及其祖先，让命中字段/表时仍能看到完整路径。
function filterTree(nodes = []) {
  const result = []
  for (const node of nodes || []) {
    const children = filterTree(node.children || [])
    if (nodeMatches(node) || children.length) {
      result.push({ ...node, children })
    }
  }
  return result
}

const filteredTreeData = computed(() => filterTree(props.treeData))

function nodeChange(node = {}) {
  return {
    target_type: node.nodeType,
    datasource_id: Number(node.datasourceId || node.rawSource?.id || 0),
    ...(node.nodeType !== 'datasource' ? {
      table_schema_id: Number(node.tableSchemaId || node.raw?.id || 0) || undefined,
      table_name: node.tableName || node.raw?.table_name || undefined,
    } : {}),
    ...(node.nodeType === 'field' ? {
      field_key: node.modelingScope?.fieldKey || node.raw?.source_ref?.physical_key || node.title,
      field_name: node.title || node.raw?.name,
    } : {}),
    direct_state: directState.value,
    reason: reason.value.trim() || undefined,
  }
}

function requestPayload() {
  return {
    expected_revision: Number(props.scope?.revision || 0),
    changes: selectedNodes.value.map(nodeChange),
  }
}

function previewImpact() {
  if (!canPreview.value) {
    message.warning(t('请先选择要设置范围的资源'))
    return
  }
  const current = ++generation
  emit('preview-impact', requestPayload(), {
    onSuccess: (data) => {
      if (current !== generation || !props.open) return
      impact.value = data
      revisionConflict.value = false
    },
    onError: (errorCode) => {
      if (current !== generation) return
      impact.value = null
      if (errorCode === 'scope_revision_conflict') revisionConflict.value = true
      if (errorCode === 'scope_target_stale') targetStale.value = true
    },
  })
}

function confirmSave() {
  if (!canSave.value) return
  const payload = requestPayload()
  const body = { ...payload, impact_hash: impact.value.impact_hash,
    ...(impact.value.feedback?.disposition === 'needs_decision' ? {decision: 'apply_with_pending', decision_ref: impact.value.decision_ref} : {}) }
  emit('confirm-save', body, {
    onSuccess: (nextScope = {}) => {
      impact.value = null
      revisionConflict.value = false
      if (!Array.isArray(nextScope.conflicts) || !nextScope.conflicts.length) {
        checkedKeys.value = []
        reason.value = ''
        emit('update:open', false)
      }
    },
    onError: (errorCode) => {
      if (errorCode === 'scope_decision_required') previewImpact()
      if (errorCode === 'scope_revision_conflict' || errorCode === 'scope_impact_changed') {
        revisionConflict.value = true
      }
      if (errorCode === 'scope_target_stale') targetStale.value = true
    },
  })
}

function resolveConflict(conflict, action) {
  emit('resolve-conflict', {
    expected_revision: Number(props.scope?.revision || 0),
    action,
    mapping_ids: [Number(conflict.mapping_id)],
    reason: reason.value.trim() || conflict.message || '处理本体建模范围冲突',
  })
}

function resolveStaleRule(rule, action) {
  if (action === 'rebind' && (!singleSelectedNode.value || singleSelectedNode.value.nodeType !== rule.target_type)) {
    message.warning(t('请先在上方资源树选择一个当前资源作为重绑目标'))
    return
  }
  const basePayload = {
    action,
    expected_revision: Number(props.scope?.revision || 0),
    reason: reason.value.trim() || rule.reason || '处理失效本体建模范围规则',
    stale_rule_id: Number(rule.id),
  }
  if (action === 'delete') {
    emit('resolve-stale-rule', basePayload)
    return
  }
  const target = {
    ...nodeChange(singleSelectedNode.value),
    direct_state: rule.directive,
    reason: basePayload.reason,
  }
  emit('preview-impact', {
    expected_revision: basePayload.expected_revision,
    changes: [target],
  }, {
    onSuccess: (data = {}) => Modal.confirm({
      title: t('确认重新绑定失效范围规则？'),
      content: t('重新绑定将产生 {0} 项范围变化，请确认目标和影响后继续。', [data.effective_changes?.length || 0]),
      okText: t('确认重绑'),
      cancelText: t('取消'),
      onOk: () => emit('resolve-stale-rule', {
        ...basePayload,
        target,
        impact_hash: data.impact_hash,
      }),
    }),
    onError: (errorCode) => {
      if (errorCode === 'scope_revision_conflict') revisionConflict.value = true
      if (errorCode === 'scope_target_stale') targetStale.value = true
    },
  })
}

function refreshAfterConflict() {
  refreshingScope.value = true
  emit('refresh-scope', {
    onSuccess: () => {
      impact.value = null
      revisionConflict.value = false
      targetStale.value = false
      refreshingScope.value = false
    },
    onError: () => {
      refreshingScope.value = false
    },
  })
}

function requestClose() {
  // 点遮罩/取消都直接关闭（2026-09-16 用户拍板）：不再弹「放弃本次编辑？」二次确认。
  emit('update:open', false)
}

function conflictKey(conflict = {}) {
  return modelingScopeConflictKey(conflict)
}

function friendlyConflictTitle(conflict = {}) {
  return {
    field_mapping: t('字段映射仍在使用被排除字段'),
    attribute_source: t('本体属性仍引用被排除字段'),
    identity_rule: t('对象唯一标识会受到影响'),
    relationship_source: t('对象关系会受到影响'),
    mapping_rule: t('映射规则需要重新生成'),
    mapping_rule_scope_stale: t('映射规则引用了被排除的来源'),
  }[conflict.kind] || t('后续建模结果需要重新检查')
}

function friendlyConflictDescription(conflict = {}) {
  return {
    field_mapping: t('这些字段已经配置了映射。你可以保留参与例外，或暂时停用对应映射。'),
    attribute_source: t('本体属性的来源字段将不再参与建模，需要调整来源或重新纳入字段。'),
    identity_rule: t('对象的唯一标识来源可能不完整，发布前需要重新确认。'),
    relationship_source: t('关系连接字段可能不再可用，需要检查关系两端的来源。'),
    mapping_rule: t('当前规则仍依赖这些来源，保存后需要重新生成并验证。'),
    mapping_rule_scope_stale: t('这些规则引用的来源已被排除出建模范围，需要重新编译或调整范围。'),
  }[conflict.kind] || t('保存后，相关本体建模和发布校验会重新计算。')
}

function friendlyConflictAction(conflict = {}) {
  return {
    field_mapping: t('保留例外或停用映射'),
    attribute_source: t('调整属性来源'),
    identity_rule: t('检查唯一标识'),
    relationship_source: t('检查关系来源'),
    mapping_rule: t('重新生成映射规则'),
    mapping_rule_scope_stale: t('重新编译或调整范围'),
  }[conflict.kind] || t('完成检查后再继续')
}

function conflictSourceLabel(conflict = {}) {
  const table = String(conflict.table_name || conflict.resource_snapshot?.table_name || '').trim()
  const field = String(conflict.field_name || conflict.resource_snapshot?.field_name || '').trim()
  if (table && field) return `${table} / ${field}`
  if (table) return table
  return String(conflict.target || conflict.mapping_key || '').trim()
}

function summarizeConflicts(conflicts = []) {
  const groups = new Map()
  for (const conflict of conflicts || []) {
    const kind = String(conflict?.kind || 'unknown')
    if (!groups.has(kind)) {
      groups.set(kind, {
        kind,
        title: friendlyConflictTitle(conflict),
        description: friendlyConflictDescription(conflict),
        action: friendlyConflictAction(conflict),
        count: 0,
        sources: [],
        refs: [],
      })
    }
    const group = groups.get(kind)
    group.refs.push(conflict)
    group.count += 1
    const source = conflictSourceLabel(conflict)
    if (source && !group.sources.includes(source) && group.sources.length < 3) {
      group.sources.push(source)
    }
  }
  return [...groups.values()]
}
</script>

<template>
  <a-modal
    :open="open"
    :title="$t('管理本体建模范围')"
    width="min(1180px, calc(100vw - 32px))"
    centered
    wrap-class-name="modeling-scope-modal"
    :mask-closable="true"
    :destroy-on-close="false"
    @cancel="requestClose"
  >
    <div class="scope-dialog-columns">
      <section class="scope-dialog-pane scope-dialog-left">
        <a-alert
          v-if="revisionConflict"
          type="warning"
          show-icon
          :message="$t('建模范围已被其他用户修改')"
          :description="$t('当前输入已保留。刷新最新范围后直接保存即可。')"
        >
          <template #action>
            <a-button size="small" :loading="refreshingScope" @click="refreshAfterConflict">{{ $t('刷新最新范围') }}</a-button>
          </template>
        </a-alert>
        <a-alert
          v-else-if="targetStale"
          type="warning"
          show-icon
          :message="$t('所选资源已失效')"
          :description="$t('当前输入已保留。刷新资源树后请重新选择目标。')"
        >
          <template #action>
            <a-button size="small" :loading="refreshingScope" @click="refreshAfterConflict">{{ $t('刷新资源树') }}</a-button>
          </template>
        </a-alert>

        <section ref="resourceSection" class="scope-target-section">
          <div class="scope-section-head">
            <div>
              <strong>{{ $t('选择资源') }}</strong>
              <p class="scope-section-help">{{ $t('可以选择数据来源、表或字段；子级会按继承关系计算。') }}</p>
            </div>
            <span>{{ $t('\u007b0\u007d 项', [selectedNodes.length]) }}</span>
          </div>
          <div class="scope-tree-toolbar">
            <a-input
              v-model:value="searchKeyword"
              allow-clear
              size="small"
              :placeholder="$t('搜索数据来源、表或字段')"
              class="scope-tree-search"
            >
              <template #prefix><SearchOutlined /></template>
            </a-input>
            <a-select
              v-model:value="scopeLevel"
              size="small"
              :options="scopeLevelOptions"
              class="scope-tree-filter"
            />
            <a-select
              v-model:value="scopeState"
              size="small"
              :options="scopeStateOptions"
              class="scope-tree-filter"
            />
          </div>
          <a-tree
            ref="resourceTree"
            v-model:expanded-keys="expandedKeys"
            v-model:checked-keys="checkedKeys"
            checkable
            check-strictly
            block-node
            :tree-data="filteredTreeData"
            :field-names="{ title: 'title', key: 'key', children: 'children' }"
            :selectable="false"
            :disabled="scope?.can_edit === false"
            :height="420"
          >
            <template #title="node">
              <span class="scope-tree-title">
                <span class="scope-tree-label">
                  <span class="scope-tree-name">{{ node.title }}</span>
                  <small
                    v-if="nodeAnnotation(node)"
                    class="scope-tree-comment"
                    :title="nodeAnnotation(node)"
                  >
                    {{ nodeAnnotation(node) }}
                  </small>
                </span>
                <em>{{ scopeLabel(node.modelingScope) }}</em>
              </span>
            </template>
          </a-tree>
        </section>

        <section ref="participationSettings" class="scope-edit-section" tabindex="-1" :aria-label="$t('设置参与方式')">
          <div class="scope-section-head">
            <div>
              <strong>{{ $t('设置参与方式') }}</strong>
              <p class="scope-section-help">{{ $t('“继承”表示跟随上级数据来源或表的设置。') }}</p>
            </div>
            <span v-if="singleSelectedNode">{{ selectedPath }}</span>
          </div>
          <a-segmented v-model:value="directState" block :options="scopeOptions" :disabled="scope?.can_edit === false" />
          <label class="scope-reason-label" for="modeling-scope-reason">{{ $t('为什么这样设置（可选）') }}</label>
          <a-textarea
            id="modeling-scope-reason"
            v-model:value="reason"
            :rows="4"
            :maxlength="2000"
            show-count
            :placeholder="$t('例如：这是技术快照字段，不参与业务本体建模')"
            :disabled="scope?.can_edit === false"
          />
        </section>
      </section>

      <aside class="scope-dialog-pane scope-dialog-right">
        <div class="scope-summary-header">
          <div>
            <span class="scope-eyebrow">{{ $t('范围变更预览') }}</span>
            <h3>{{ $t('这次会发生什么') }}</h3>
            <p>{{ $t('\u007b0\u007d，设置为“\u007b1\u007d”。', [selectedSummary, scopeOptions.find(option => option.value === directState)?.label || $t('继承上级')]) }}</p>
          </div>
          <span class="scope-revision-badge">{{ $t('范围版本 \u007b0\u007d', [scope?.revision || 0]) }}</span>
        </div>

        <section v-if="impact" class="scope-summary-section">
          <div class="scope-section-head">
            <strong>{{ $t('变化概览') }}</strong>
            <span>{{ $t('\u007b0\u007d 项变化', [impact.effective_changes?.length || 0]) }}</span>
          </div>
          <div class="scope-impact-stats">
            <div><span>{{ $t('下级资源会跟着变化') }}</span><strong>{{ impact.affected_descendant_count || 0 }}</strong></div>
            <div><span>{{ $t('需要处理的问题') }}</span><strong>{{ impact.conflict_summary?.blocking || 0 }}</strong></div>
            <div><span>{{ $t('会重新检查的环节') }}</span><strong>{{ impact.invalidations?.length || 0 }}</strong></div>
          </div>
          <a-alert
            v-if="impact.semantic_scope_changed"
            type="info"
            show-icon
            :message="$t('保存后，相关本体、映射和发布检查会按新范围重新计算')"
          />
        </section>
        <div v-else class="scope-empty-summary">
          <strong>{{ $t('会自动预览后保存') }}</strong>
          <p>{{ $t('选择资源和参与方式后会自动预览本次变化。预览未完成或已失效时不会保存。') }}</p>
        </div>

        <section v-if="impact" class="scope-summary-section">
          <div class="scope-section-head">
            <strong>{{ $t('本次新增事项') }}</strong>
            <span>{{ $t('\u007b0\u007d 项', [impactNewDependencies.length]) }}</span>
          </div>
          <a-alert
            v-if="!impactConflictGroups.length"
            type="success"
            show-icon
            :message="$t('本次范围设置没有新增冲突')"
          />
          <div class="scope-readable-list">
            <article v-for="group in impactConflictGroups" :key="`impact:${group.kind}`" class="scope-readable-card">
              <div class="scope-readable-card-head">
                <span class="scope-count-badge">{{ group.count }}</span>
                <strong>{{ group.title }}</strong>
              </div>
              <p>{{ group.description }}</p>
              <div v-if="group.sources.length" class="scope-source-list">
                <span v-for="source in group.sources" :key="source">{{ $t('来源字段：\u007b0\u007d', [source]) }}</span>
              </div>
              <small>{{ $t('下一步：\u007b0\u007d', [group.action]) }}</small>
            </article>
          </div>
        </section>

        <section v-if="impact && impactHistoricalConflictGroups.length" class="scope-summary-section">
          <div class="scope-section-head">
            <strong>{{ $t('既有事项（本次未新增）') }}</strong>
            <span>{{ $t('\u007b0\u007d 项', [impactHistoricalDependencies.length]) }}</span>
          </div>
          <a-alert
            type="info"
            show-icon
            :message="$t('这些事项在本次预览前已经存在，不是当前范围设置引起的')"
            :description="$t('如果之前的排除已改回参与，旧的字段冲突不会继续计入本次影响；这里保留的只是当前仍有效的历史事项。')"
          />
          <div class="scope-readable-list">
            <article v-for="group in impactHistoricalConflictGroups" :key="`history:${group.kind}`" class="scope-readable-card">
              <div class="scope-readable-card-head">
                <span class="scope-count-badge scope-count-badge--history">{{ group.count }}</span>
                <strong>{{ group.title }}</strong>
              </div>
              <p>{{ group.description }}</p>
              <div v-if="group.sources.length" class="scope-source-list">
                <span v-for="source in group.sources" :key="source">{{ $t('来源字段：\u007b0\u007d', [source]) }}</span>
              </div>
              <div v-for="(item, index) in group.refs" :key="index">
                <a-button size="small" type="link" @click="$emit('locate-mapping', item)">{{ $t('先处理引用：') }}{{ item.target_key || item.mapping_key || conflictSourceLabel(item) }}</a-button>
              </div>
              <small>{{ $t('建议：\u007b0\u007d', [group.action]) }}</small>
            </article>
          </div>
        </section>

        <section v-if="impact && impactResolvedConflictGroups.length" class="scope-summary-section">
          <div class="scope-section-head">
            <strong>{{ $t('本次已解除事项') }}</strong>
            <span>{{ $t('\u007b0\u007d 项', [impactResolvedDependencies.length]) }}</span>
          </div>
          <a-alert
            type="success"
            show-icon
            :message="$t('这些历史事项会因本次范围设置而消失')"
            :description="$t('保存后，已重新纳入建模范围的来源不会再作为排除冲突展示。')"
          />
          <div class="scope-readable-list">
            <article v-for="group in impactResolvedConflictGroups" :key="`resolved:${group.kind}`" class="scope-readable-card">
              <div class="scope-readable-card-head">
                <span class="scope-count-badge scope-count-badge--resolved">{{ group.count }}</span>
                <strong>{{ group.title }}</strong>
              </div>
              <p>{{ group.description }}</p>
            </article>
          </div>
        </section>

        <section v-if="!impact && persistedConflictGroups.length" class="scope-summary-section">
          <div class="scope-section-head">
            <strong>{{ $t('当前仍需处理') }}</strong>
            <span>{{ $t('\u007b0\u007d 项', [persistedConflicts.length]) }}</span>
          </div>
          <a-alert type="warning" show-icon :message="$t('处理完这些问题后，才能进行本体完成或发布校验')" />
          <div class="scope-readable-list">
            <article v-for="group in persistedConflictGroups" :key="`saved:${group.kind}`" class="scope-readable-card">
              <div class="scope-readable-card-head">
                <span class="scope-count-badge">{{ group.count }}</span>
                <strong>{{ group.title }}</strong>
              </div>
              <p>{{ group.description }}</p>
              <div v-if="group.sources.length" class="scope-source-list">
                <span v-for="source in group.sources" :key="source">{{ $t('来源字段：\u007b0\u007d', [source]) }}</span>
              </div>
              <small>{{ $t('建议：\u007b0\u007d', [group.action]) }}</small>
            </article>
          </div>
          <div v-if="actionableConflicts.length" class="scope-action-list">
            <div v-for="conflict in actionableConflicts" :key="`action:${conflictKey(conflict)}`" class="scope-action-row">
              <div>
                <strong>{{ $t('字段映射：\u007b0\u007d', [conflictSourceLabel(conflict)]) }}</strong>
                <span>{{ $t('请选择保留例外，或停用这条映射。') }}</span>
              </div>
              <div class="scope-conflict-actions">
                <a-button type="link" size="small" @click="$emit('locate-mapping', conflict)">{{ $t('定位映射') }}</a-button>
                <a-button type="link" size="small" @click="resolveConflict(conflict, 'keep_as_include_exception')">{{ $t('保留参与') }}</a-button>
                <a-button type="link" size="small" danger @click="resolveConflict(conflict, 'suppress_mapping')">{{ $t('停用映射') }}</a-button>
              </div>
            </div>
          </div>
        </section>

        <section v-if="relationshipConflicts.length" class="scope-summary-section">
          <div class="scope-section-head">
            <strong>{{ $t('逐条处理关系来源') }}</strong>
            <span>{{ $t('{0} 项', [relationshipConflicts.length]) }}</span>
          </div>
          <a-alert v-if="conflictActionResult" type="info" show-icon :message="conflictActionResult" />
          <div class="scope-action-list">
            <article v-for="conflict in relationshipConflicts" :key="`relationship:${conflictKey(conflict)}`" class="scope-action-row">
              <div>
                <strong>{{ $t('关系：{0}', [conflict.target_key || conflict.target_id]) }}</strong>
                <span>{{ $t('失效来源：{0}', [conflictSourceLabel(conflict)]) }}</span>
                <span>{{ $t('编辑关联映射，或调整此来源的参与范围后重新校验。') }}</span>
              </div>
              <div class="scope-conflict-actions">
                <a-button type="link" size="small" @click="editRelationship(conflict)">{{ $t('编辑关联映射') }}</a-button>
                <a-tooltip :title="$t('仅定位来源供你调整并保存范围；恢复范围不会恢复已验证状态，仍需保存并校验关系。')">
                  <a-button type="link" size="small" @click="adjustConflictScope(conflict)">{{ $t('调整此来源范围') }}</a-button>
                </a-tooltip>
              </div>
            </article>
          </div>
        </section>

        <section v-if="suppressedMappings.length" class="scope-summary-section">
          <div class="scope-section-head"><strong>{{ $t('已暂时停用的映射') }}</strong><span>{{ $t('\u007b0\u007d 项', [suppressedMappings.length]) }}</span></div>
          <div class="scope-action-list">
            <div v-for="mapping in suppressedMappings" :key="`suppressed:${mapping.mapping_id}`" class="scope-action-row">
              <div>
                <strong>{{ mapping.table_name }} / {{ mapping.field_name }}</strong>
                <span>{{ mapping.can_reactivate ? $t('来源重新纳入后可以恢复') : $t('请先把所有来源重新纳入建模范围') }}</span>
              </div>
              <a-button type="link" size="small" :disabled="!mapping.can_reactivate" @click="resolveConflict(mapping, 'reactivate_mapping')">{{ $t('恢复映射') }}</a-button>
            </div>
          </div>
        </section>

        <section v-if="staleRules.length" class="scope-summary-section">
          <div class="scope-section-head"><strong>{{ $t('需要重新绑定的规则') }}</strong><span>{{ $t('\u007b0\u007d 项', [staleRules.length]) }}</span></div>
          <a-alert type="warning" show-icon :message="$t('Schema 发生变化，旧规则找不到原来的资源')" />
          <div class="scope-action-list">
            <div v-for="rule in staleRules" :key="`stale:${rule.id}`" class="scope-action-row">
              <div>
                <strong>{{ rule.resource_snapshot?.field_name || rule.resource_snapshot?.table_name || $t('原资源') }}</strong>
                <span>{{ $t('只能绑定到同一层级的新资源') }}</span>
              </div>
              <div class="scope-conflict-actions">
                <a-button type="link" size="small" :disabled="!singleSelectedNode || singleSelectedNode.nodeType !== rule.target_type" @click="resolveStaleRule(rule, 'rebind')">{{ $t('重新绑定') }}</a-button>
                <a-button type="link" size="small" danger @click="resolveStaleRule(rule, 'delete')">{{ $t('删除规则') }}</a-button>
              </div>
            </div>
          </div>
        </section>
      </aside>
    </div>

    <template #footer>
      <div class="scope-drawer-footer">
        <span class="scope-revision">{{ $t('范围版本 \u007b0\u007d', [scope?.revision || 0]) }}</span>
        <a-space>
          <a-button @click="requestClose"> {{ $t('取消') }} </a-button>
          <a-button
            :disabled="!canPreview || scope?.can_edit === false"
            :loading="previewing"
            @click="previewImpact"
          > {{ $t('预览影响') }} </a-button>
          <a-button
            type="primary"
            :disabled="!canSave || scope?.can_edit === false"
            :loading="saving"
            @click="confirmSave"
          > {{ impact?.feedback?.disposition === 'needs_decision' ? $t('仍排除并保留待办') : $t('确认并保存') }} </a-button>
        </a-space>
      </div>
    </template>
  </a-modal>
</template>

<style scoped>
.scope-dialog-columns { display: grid; grid-template-columns: minmax(0, 1.02fr) minmax(380px, .98fr); height: min(720px, calc(100vh - 160px)); min-height: 0; max-height: calc(100vh - 160px); overflow: hidden; border: 1px solid #e5e8ef; border-radius: 6px; background: #fff; }
.scope-dialog-pane { min-width: 0; min-height: 0; overflow-x: hidden; overflow-y: auto; padding: 20px; }
.scope-dialog-left { border-right: 1px solid #e5e8ef; background: #fff; }
.scope-dialog-right { background: #f8fafc; }
.scope-target-section,
.scope-edit-section,
.scope-summary-section { display: grid; gap: 10px; }
.scope-tree-toolbar { display: flex; align-items: center; gap: 8px; }
.scope-tree-search { flex: 1; min-width: 0; }
.scope-tree-filter { width: 128px; flex: 0 0 auto; }
.scope-summary-header { display: flex; align-items: flex-start; justify-content: space-between; gap: 16px; padding-bottom: 18px; border-bottom: 1px solid #e5e8ef; }
.scope-summary-header h3 { margin: 3px 0 4px; color: #1f2937; font-size: 20px; line-height: 1.35; }
.scope-summary-header p { margin: 0; color: #687083; line-height: 1.6; }
.scope-eyebrow { color: #4f46e5; font-size: 12px; font-weight: 600; }
.scope-revision-badge { flex: none; padding: 5px 9px; border: 1px solid #dfe3ee; border-radius: 4px; color: #687083; font-size: 12px; white-space: nowrap; }
.scope-section-help { margin: 4px 0 0; color: #8a91a1; font-size: 12px; line-height: 1.5; }
.scope-section-head { display: flex; align-items: center; justify-content: space-between; gap: 12px; }
.scope-section-head > span { color: #7a8295; font-size: 12px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.scope-tree-title { display: flex; align-items: flex-start; justify-content: space-between; gap: 10px; width: 100%; min-width: 0; }
.scope-tree-label { display: grid; min-width: 0; gap: 1px; line-height: 1.35; }
.scope-tree-name { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.scope-tree-comment { overflow: hidden; color: #8a91a1; font-size: 11px; font-weight: 400; line-height: 1.35; text-overflow: ellipsis; white-space: nowrap; }
.scope-tree-title em { color: #7a8295; font-size: 12px; font-style: normal; white-space: nowrap; }
.scope-reason-label { margin-top: 2px; font-weight: 500; }
.scope-impact-stats { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 8px; }
.scope-impact-stats > div { padding: 10px; background: #fff; border: 1px solid #e8ebf1; border-radius: 4px; }
.scope-impact-stats span,
.scope-impact-stats strong { display: block; }
.scope-impact-stats span { color: #7a8295; font-size: 12px; line-height: 1.4; }
.scope-impact-stats strong { margin-top: 3px; font-size: 20px; }
.scope-empty-summary { display: grid; gap: 5px; margin: 18px 0; padding: 16px; border: 1px dashed #cfd5e2; border-radius: 6px; background: #fff; }
.scope-empty-summary strong { color: #374151; }
.scope-empty-summary p { margin: 0; color: #687083; line-height: 1.6; }
.scope-readable-list { display: grid; gap: 8px; }
.scope-readable-card { display: grid; gap: 7px; padding: 12px; border: 1px solid #e3e7ef; border-radius: 5px; background: #fff; }
.scope-readable-card-head { display: flex; align-items: center; gap: 8px; min-width: 0; }
.scope-readable-card-head strong { min-width: 0; color: #283243; line-height: 1.45; }
.scope-count-badge { display: inline-flex; align-items: center; justify-content: center; min-width: 24px; height: 24px; padding: 0 6px; border-radius: 12px; background: #fff1f0; color: #cf1322; font-size: 12px; font-weight: 700; }
.scope-count-badge--history { background: #e6f4ff; color: #0958d9; }
.scope-count-badge--resolved { background: #f6ffed; color: #389e0d; }
.scope-readable-card p { margin: 0; color: #687083; line-height: 1.55; }
.scope-readable-card small { color: #4f46e5; line-height: 1.5; }
.scope-source-list { display: flex; flex-wrap: wrap; gap: 5px; }
.scope-source-list span { padding: 3px 7px; border-radius: 3px; background: #f1f3f7; color: #586174; font-size: 12px; }
.scope-action-list { display: grid; gap: 7px; }
.scope-action-row { display: flex; align-items: center; justify-content: space-between; gap: 12px; padding: 10px 12px; border: 1px solid #e3e7ef; border-radius: 5px; background: #fff; }
.scope-action-row > div:first-child { display: grid; min-width: 0; gap: 3px; }
.scope-action-row strong { color: #354052; line-height: 1.4; }
.scope-action-row span { color: #7a8295; font-size: 12px; line-height: 1.45; }
.scope-more-hint { color: #8a91a1; }
.scope-conflict-actions { display: flex; flex-direction: column; align-items: flex-end; }
.scope-drawer-footer { display: flex; align-items: center; justify-content: space-between; gap: 12px; }
.scope-revision { color: #7a8295; font-size: 12px; }
@media (max-width: 720px) {
  .scope-dialog-columns { grid-template-columns: 1fr; height: auto; max-height: calc(100vh - 160px); overflow: auto; }
  .scope-dialog-pane { overflow: visible; }
  .scope-dialog-left { border-right: 0; border-bottom: 1px solid #e5e8ef; }
  .scope-impact-stats { grid-template-columns: 1fr; }
  .scope-action-row { align-items: flex-start; flex-direction: column; }
  .scope-conflict-actions { align-items: flex-start; }
}

:global(.modeling-scope-modal .ant-modal) { max-width: calc(100vw - 32px); padding-bottom: 0; }
:global(.modeling-scope-modal .ant-modal-content) { overflow: hidden; padding: 0; }
:global(.modeling-scope-modal .ant-modal-header) { margin: 0; padding: 18px 22px; border-bottom: 1px solid #e5e8ef; }
:global(.modeling-scope-modal .ant-modal-body) { padding: 0; }
:global(.modeling-scope-modal .ant-modal-footer) { margin: 0; padding: 12px 22px; border-top: 1px solid #e5e8ef; }
:global(.modeling-scope-modal .scope-dialog-right .ant-alert) { padding: 6px 10px; border-radius: 4px; }
:global(.modeling-scope-modal .scope-dialog-right .ant-alert-with-description) { align-items: flex-start; padding: 8px 10px; }
:global(.modeling-scope-modal .scope-dialog-right .ant-alert-icon) { margin-inline-end: 8px; font-size: 14px; line-height: 1.45; }
:global(.modeling-scope-modal .scope-dialog-right .ant-alert-content) { min-width: 0; }
:global(.modeling-scope-modal .scope-dialog-right .ant-alert-message) { margin-bottom: 0; font-size: 13px; line-height: 1.45; }
:global(.modeling-scope-modal .scope-dialog-right .ant-alert-with-description .ant-alert-message) { margin-bottom: 2px; font-weight: 500; }
:global(.modeling-scope-modal .scope-dialog-right .ant-alert-description) { color: #687083; font-size: 12px; line-height: 1.5; }
</style>

