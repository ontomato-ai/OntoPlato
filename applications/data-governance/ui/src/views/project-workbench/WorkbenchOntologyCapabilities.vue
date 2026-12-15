<script setup>
import { computed, ref, watch } from 'vue'
import { CodeOutlined, DeleteOutlined, EditOutlined, EyeOutlined, PlusOutlined } from '@ant-design/icons-vue'
import { Modal, message } from 'ant-design-vue'
import api from '@/api'
import OntologyCapabilityEditorModal from '@/modules/ontology-manager/components/OntologyCapabilityEditorModal.vue'
import FunctionCodeVersions from '@/modules/ontology-manager/components/FunctionCodeVersions.vue'
import ActionProductPages from './ActionProductPages.vue'
import { t } from '@/i18n'

const props = defineProps({
  rows: { type: Object, default: () => ({}) },
  projectId: { type: [Number, String], default: 0 },
  ontologyId: { type: [Number, String], default: 0 },
  objectName: { type: String, default: '' },
  editable: { type: Boolean, default: true },
})
const emit = defineEmits(['changed'])
const activeKind = ref('action')
const actionRows = ref([])
const functionRows = ref([])
const loading = ref(false)
const editorOpen = ref(false)
const editorMode = ref('create')
const editorKind = ref('action')
const editorValue = ref({})
const codeWorkspaceOpen = ref(false)
const codeWorkspaceFunction = ref(null)
let capabilityRequestSequence = 0
let displayedCapabilityScope = null

const editable = computed(() => props.editable !== false)
const activeRows = computed(() => activeKind.value === 'action' ? actionRows.value : functionRows.value)
const activeKey = computed(() => activeKind.value === 'action' ? 'action_key' : 'function_key')

function responseData(response) { return response?.data?.data ?? response?.data ?? response ?? {} }
function capabilityRequestScope() {
  return {
    projectId: Number(props.projectId || 0),
    ontologyId: Number(props.ontologyId || 0),
    objectKey: String(props.objectName || '').trim(),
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
  actionRows.value = [...snapshotActions]
  functionRows.value = [...snapshotFunctions]
  displayedCapabilityScope = { ...scope }
  if (!scope.projectId || !scope.ontologyId || !scope.objectKey) {
    loading.value = false
    return
  }
  loading.value = true
  try {
    const [actions, functions] = await Promise.all([
      api.ontology.listActions(scope.projectId, scope.ontologyId, scope.objectKey),
      api.ontology.listFunctions(scope.projectId, scope.ontologyId, scope.objectKey),
    ])
    if (!isCapabilityRequestCurrent(scope, requestSequence)) return
    const actionData = responseData(actions)
    const functionData = responseData(functions)
    actionRows.value = Array.isArray(actionData?.items) ? actionData.items : (Array.isArray(actionData) ? actionData : [])
    functionRows.value = Array.isArray(functionData?.items) ? functionData.items : (Array.isArray(functionData) ? functionData : [])
    displayedCapabilityScope = { ...scope }
  } catch (error) {
    if (!isCapabilityRequestCurrent(scope, requestSequence)) return
    actionRows.value = [...snapshotActions]
    functionRows.value = [...snapshotFunctions]
    displayedCapabilityScope = { ...scope }
    console.warn(t('加载对象业务能力失败'), error)
  } finally {
    if (isCapabilityRequestCurrent(scope, requestSequence)) loading.value = false
  }
}
function openCreate(kind) {
  if (!editable.value) return
  editorKind.value = kind; editorMode.value = 'create'; editorValue.value = {}; editorOpen.value = true
}
function openEdit(kind, row) {
  if (!editable.value) return
  editorKind.value = kind; editorMode.value = 'edit'; editorValue.value = row || {}; editorOpen.value = true
}
function openView(kind, row) {
  editorKind.value = kind; editorMode.value = 'view'; editorValue.value = row || {}; editorOpen.value = true
}
function openFunctionCode(row) { codeWorkspaceFunction.value = row; codeWorkspaceOpen.value = true }
async function handleSaved(capability) {
  const operation = editorMode.value
  const kind = editorKind.value
  await loadCapabilities()
  emit('changed', { operation, kind, capability })
}
function confirmDelete(kind, row) {
  if (!editable.value) return
  const scope = displayedCapabilityScope && { ...displayedCapabilityScope } || capabilityRequestScope()
  const keyName = kind === 'action' ? 'action_key' : 'function_key'
  const key = row?.[keyName]
  Modal.confirm({
    title: t('删除 {0}', [kind === 'action' ? 'Action' : 'Function']),
    content: t('确定删除「{0}」吗？', [row?.name_zh || key]), okText: t('删除'), okType: 'danger', cancelText: t('取消'),
    async onOk() {
      try {
        if (kind === 'action') await api.ontology.deleteAction(scope.projectId, scope.ontologyId, scope.objectKey, key)
        else await api.ontology.deleteFunction(scope.projectId, scope.ontologyId, scope.objectKey, key)
        if (capabilityRequestScopeKey(scope) === capabilityRequestScopeKey()) await loadCapabilities()
        emit('changed', { operation: 'delete', kind, capability: row }); message.success(t('业务能力已删除'))
      } catch (error) { message.error(error?.response?.data?.detail || error?.message || t('业务能力删除失败')); throw error }
    },
  })
}
function statusColor(status) { return { active: 'green', deprecated: 'red', draft: 'blue' }[String(status || '').toLowerCase()] || 'default' }
function statusLabel(status) { return { active: t('生效'), deprecated: t('已废弃'), draft: t('草稿') }[String(status || '').toLowerCase()] || status || t('草稿') }
function riskLabel(value) { return { low: t('低'), medium: t('中'), high: t('高'), critical: t('严重') }[String(value || '').toLowerCase()] || value || t('中') }
function purityLabel(value) { return { pure: t('纯计算'), context_dependent: t('依赖只读上下文'), external: t('外部计算') }[String(value || '').toLowerCase()] || value || t('纯计算') }
function hasExecutionBinding(row = {}) { return Boolean(row.execution_binding && Object.keys(row.execution_binding).length) }

watch(() => [props.projectId, props.ontologyId, props.objectName, props.rows], () => void loadCapabilities(), { deep: true, immediate: true })
</script>

<template>
  <div class="ontology-capabilities">
    <div class="capability-toolbar">
      <a-radio-group v-model:value="activeKind" size="small" button-style="solid">
        <a-radio-button value="action">Action <span class="capability-count">{{ actionRows.length }}</span></a-radio-button>
        <a-radio-button value="function">Function <span class="capability-count">{{ functionRows.length }}</span></a-radio-button>
      </a-radio-group>
      <ActionProductPages v-if="activeKind === 'action' && projectId && ontologyId && objectName" :key="capabilityRequestScopeKey()" :project-id="Number(projectId)" :ontology-id="Number(ontologyId)" :entity-key="objectName" />
      <a-tooltip v-if="editable" :title="$t('新增业务能力')"><a-button type="primary" size="small" :aria-label="$t('新增业务能力')" @click="openCreate(activeKind)"><PlusOutlined />{{ $t('新增') }}</a-button></a-tooltip>
    </div>
    <div class="capability-intro"><span v-if="activeKind === 'action'">{{ $t('会改变业务状态的操作，例如审批、提交或更新记录。') }}</span><span v-else>{{ $t('查询、计算或派生结果，例如计算金额、评分或汇总信息。') }}</span></div>
    <a-spin :spinning="loading">
      <div v-if="activeRows.length" class="capability-rows">
        <article v-for="row in activeRows" :key="row.id || row[activeKey]" class="capability-row">
          <div class="capability-row-main">
            <div class="capability-row-title"><strong>{{ row.name_zh || row.name_en || row[activeKey] }}</strong><a-tag :color="statusColor(row.status)">{{ statusLabel(row.status) }}</a-tag></div>
            <code>{{ row[activeKey] }}</code><p v-if="row.description">{{ row.description }}</p>
            <div class="capability-row-meta">
              <span v-if="activeKind === 'action'">{{ $t('风险 \u007b0\u007d', [riskLabel(row.risk_level)]) }}</span><span v-if="activeKind === 'action' && row.requires_confirmation">{{ $t('执行前确认') }}</span>
              <span v-if="activeKind === 'function'">{{ purityLabel(row.purity) }}</span><span v-if="hasExecutionBinding(row)">{{ $t('已绑定执行入口') }}</span>
              <span v-else-if="activeKind === 'action'">{{ $t('执行方式待配置') }}</span><span v-else-if="row.execution_mode === 'sandbox_code'">{{ $t('平台受限代码') }}</span>
            </div>
          </div>
          <div class="capability-row-actions">
            <a-tooltip :title="$t('查看详情')"><a-button size="small" shape="circle" :aria-label="$t('查看业务能力详情')" @click="openView(activeKind, row)"><EyeOutlined /></a-button></a-tooltip>
            <a-tooltip v-if="activeKind === 'function'" :title="$t('代码与版本')"><a-button size="small" shape="circle" :aria-label="$t('打开 Function 代码与版本')" @click="openFunctionCode(row)"><CodeOutlined /></a-button></a-tooltip>
            <a-tooltip v-if="editable" :title="$t('编辑')"><a-button size="small" shape="circle" :aria-label="$t('编辑业务能力')" @click="openEdit(activeKind, row)"><EditOutlined /></a-button></a-tooltip>
            <a-tooltip v-if="editable" :title="$t('删除')"><a-button size="small" shape="circle" danger :aria-label="$t('删除业务能力')" @click="confirmDelete(activeKind, row)"><DeleteOutlined /></a-button></a-tooltip>
          </div>
        </article>
      </div>
      <p v-else class="capability-empty">{{ $t('当前对象还没有\u007b0\u007d。', [activeKind === 'action' ? ' Action' : ' Function']) }}<button v-if="editable" type="button" @click="openCreate(activeKind)">{{ $t('新增一项') }}</button></p>
    </a-spin>
    <OntologyCapabilityEditorModal v-model:open="editorOpen" :mode="editorMode" :kind="editorKind" :project-id="projectId" :ontology-id="ontologyId" :object-key="objectName" :initial-value="editorValue" @saved="handleSaved" />
    <a-drawer v-model:open="codeWorkspaceOpen" :title="$t('Function 代码与版本')" width="min(1180px, 94vw)" destroy-on-close>
      <FunctionCodeVersions v-if="codeWorkspaceFunction" :project-id="projectId" :ontology-id="ontologyId" :object-key="objectName" :function="codeWorkspaceFunction" :read-only="!editable" @changed="handleSaved(codeWorkspaceFunction)" @published="handleSaved(codeWorkspaceFunction)" @restored="handleSaved(codeWorkspaceFunction)" />
    </a-drawer>
  </div>
</template>

<style scoped>
.ontology-capabilities { display: grid; gap: 8px; margin-top: 10px; }.capability-toolbar { display: flex; align-items: center; justify-content: space-between; gap: 8px; }.capability-count { margin-left: 3px; color: #64748b; font-size: 11px; }.capability-intro { color: #64748b; font-size: 11px; line-height: 17px; }.capability-rows { display: grid; gap: 7px; }.capability-row { min-width: 0; display: grid; grid-template-columns: minmax(0, 1fr) auto; gap: 8px; padding: 9px 10px; border: 1px solid #e5e7eb; border-radius: 7px; background: #fbfdff; }.capability-row-main { min-width: 0; display: grid; gap: 3px; }.capability-row-title { min-width: 0; display: flex; align-items: center; gap: 6px; }.capability-row-title strong { min-width: 0; overflow: hidden; color: #0f172a; font-size: 12px; text-overflow: ellipsis; white-space: nowrap; }.capability-row code { overflow: hidden; color: #475569; font-size: 10px; text-overflow: ellipsis; white-space: nowrap; }.capability-row p { margin: 0; overflow-wrap: anywhere; color: #64748b; font-size: 11px; line-height: 16px; }.capability-row-meta { display: flex; flex-wrap: wrap; gap: 4px 10px; color: #64748b; font-size: 10px; }.capability-row-actions { display: flex; align-items: center; gap: 4px; }.capability-empty { margin: 2px 0 0; color: #94a3b8; font-size: 11px; line-height: 18px; }.capability-empty button { padding: 0; border: 0; background: transparent; color: #4f46e5; cursor: pointer; font-size: inherit; }
</style>
