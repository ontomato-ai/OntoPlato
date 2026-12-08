<script setup>
import { computed, ref, watch } from 'vue'
import {
  AppstoreAddOutlined,
  EyeOutlined,
  PauseCircleOutlined,
  PlayCircleOutlined,
  PlusOutlined,
  ReloadOutlined,
  RocketOutlined,
  SafetyCertificateOutlined,
  SendOutlined,
  WarningOutlined,
} from '@ant-design/icons-vue'
import { Modal, message } from 'ant-design-vue'
import api from '@/api'
import { formatAppDateTime } from '@/utils/time.js'
import { createOntologyTablePagination } from '../domain/ontologyManagerUi.js'
import {
  loadOntologyConsumerGovernance,
  publishedOntologyVersions,
} from '../api/ontologyManagerApi.js'
import OntologyBlueprintPreview from './OntologyBlueprintPreview.vue'
import { t } from '@/i18n'

const props = defineProps({
  projectId: { type: [Number, String], required: true },
  ontologyId: { type: [Number, String], required: true },
  versions: { type: Array, default: () => [] },
  mappingBundles: { type: Array, default: () => [] },
  navigationMode: { type: String, default: 'internal' },
  activeSection: { type: String, default: 'bindings' },
})
const emit = defineEmits(['update:activeSection', 'open-services'])

function emptyState() {
  return {
    bindings: [],
    impact: null,
    registry: null,
    blueprints: [],
    invocations: [],
    warnings: [],
  }
}

function responseData(response) {
  let value = response
  for (let index = 0; index < 2; index += 1) {
    if (!value || typeof value !== 'object' || Array.isArray(value)
      || !Object.prototype.hasOwnProperty.call(value, 'data')) break
    value = value.data
  }
  return value ?? {}
}

function asObject(value, fallback = {}) {
  return value && typeof value === 'object' && !Array.isArray(value) ? value : fallback
}

function asRows(value) {
  return Array.isArray(value) ? value : []
}

function safeJson(value) {
  if (value === undefined || value === null || value === '') return '{}'
  try {
    return JSON.stringify(value, null, 2)
  } catch {
    return '{}'
  }
}

function parseObject(value, label) {
  const text = String(value || '').trim()
  if (!text) return {}
  try {
    const parsed = JSON.parse(text)
    if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) {
      throw new Error('not an object')
    }
    return parsed
  } catch {
    throw new Error(t('{0}必须是 JSON 对象', [label]))
  }
}

function redactValue(value, key = '') {
  const sensitive = /password|secret|token|credential|authorization|api[_-]?key/i.test(String(key))
  if (sensitive) return '***'
  if (Array.isArray(value)) return value.map(item => redactValue(item))
  if (!value || typeof value !== 'object') return value
  return Object.fromEntries(Object.entries(value).map(([childKey, childValue]) => (
    [childKey, redactValue(childValue, childKey)]
  )))
}

function capabilityKey(item = {}, kind = 'action') {
  return String(item?.[`${kind}_key`] || item?.capability_key || item?.key || '').trim()
}

function capabilityName(item = {}, kind = 'action') {
  return item?.name_zh || item?.display_name || item?.name || item?.name_en || capabilityKey(item, kind)
}

function consumerName(item = {}) {
  return item.display_name || item.consumer_name || t('未命名消费方')
}

function bindingVersionName(item = {}) {
  return item.ontology_version?.version || t('已发布版本')
}

function mappingBundleLabel(item = {}) {
  return item.mapping_bundle_id ? t('已绑定映射包') : t('未绑定映射包')
}

function blueprintName(item = {}) {
  return item.display_name || item.name || t('未命名蓝图')
}

function invocationName(item = {}) {
  return item.display_name || item.capability_name || item.capability_key || t('未命名能力')
}

function versionLabel(version = {}) {
  return version.version || version.name || t('版本 {0}', [version.id])
}

function statusColor(status) {
  const value = String(status || '').toLowerCase()
  if (['active', 'published', 'success', 'succeeded', 'completed'].includes(value)) return 'green'
  if (['paused', 'waiting_confirmation', 'pending', 'draft'].includes(value)) return 'gold'
  if (['failed', 'error', 'retired'].includes(value)) return 'red'
  return 'default'
}

function statusLabel(status) {
  const labels = {
    active: t('启用'), paused: t('暂停'), retired: t('已退役'), draft: t('草稿'),
    published: t('已发布'), success: t('成功'), succeeded: t('成功'), completed: t('完成'),
    failed: t('失败'), error: t('失败'), waiting_confirmation: t('待确认'), pending: t('待处理'),
  }
  return labels[String(status || '').toLowerCase()] || status || t('未标记')
}

function formatJson(value) {
  return safeJson(redactValue(value || {}))
}

const internalActiveSection = ref('bindings')
const selectedSection = computed({
  get: () => props.navigationMode === 'external' ? props.activeSection : internalActiveSection.value,
  set: value => {
    internalActiveSection.value = value
    emit('update:activeSection', value)
  },
})
const loading = ref(false)
const reloadSequence = ref(0)
const selectedVersionId = ref(null)
const state = ref(emptyState())
const bindingDialogOpen = ref(false)
const bindingSaving = ref(false)
const bindingForm = ref({})
const blueprintDialogOpen = ref(false)
const blueprintSaving = ref(false)
const blueprintMode = ref('create')
const targetBlueprint = ref(null)
const blueprintForm = ref({})
const capabilityKind = ref('action')
const capabilityForm = ref(defaultCapabilityForm())
const invoking = ref(false)
const invocationResult = ref(null)
  const confirmationDialogOpen = ref(false)
  const pendingInvocation = ref(null)
const keyDialogOpen = ref(false)
const keySaving = ref(false)
const keyResult = ref(null)
const keyForm = ref({ binding: null, name: '', scopes: ['ontology.registry.read', 'ontology.services.read'] })
const bindingClientMode = ref('select')
const bindingClientId = ref(null)
const platformClients = ref([])
const platformClientsLoading = ref(false)

const publishedVersions = computed(() => publishedOntologyVersions(props.versions))
const publishedVersionSignature = computed(() => publishedVersions.value.map(item => item.id).join(','))
const hasPublishedVersion = computed(() => Boolean(selectedVersionId.value))
const selectedVersion = computed(() => (
  publishedVersions.value.find(item => String(item.id) === String(selectedVersionId.value)) || null
))
const registryCapabilities = computed(() => asObject(state.value.registry?.capabilities))
const actionCapabilities = computed(() => asRows(registryCapabilities.value.actions))
const functionCapabilities = computed(() => asRows(registryCapabilities.value.functions))
const selectableCapabilities = computed(() => (
  capabilityKind.value === 'function' ? functionCapabilities.value : actionCapabilities.value
))
const selectedCapability = computed(() => selectableCapabilities.value.find(item => (
  capabilityKey(item, capabilityKind.value) === capabilityForm.value.capability_key
)) || null)
const selectedCapabilityRequiresConfirmation = computed(() => Boolean(
  capabilityKind.value === 'action' && selectedCapability.value?.requires_confirmation,
))
const bindingRows = computed(() => asRows(state.value.bindings))
const blueprintRows = computed(() => asRows(state.value.blueprints))
const invocationRows = computed(() => asRows(state.value.invocations))
const bindingPagination = createOntologyTablePagination(t('条绑定'))
const invocationPagination = createOntologyTablePagination(t('条记录'))
const impact = computed(() => asObject(state.value.impact, null))
const clientPickerOptions = computed(() => {
  const currentProjectId = Number(props.projectId)
  return platformClients.value
    .filter(client => !client.project_id || Number(client.project_id) === currentProjectId)
    .map(client => ({
      value: client.id,
      label: (client.tenant_name || t('未命名消费方')) + '（' + client.tenant_id + '）',
      tenantId: client.tenant_id,
      name: client.tenant_name,
    }))
})
const selectedPickerClient = computed(() => (
  clientPickerOptions.value.find(item => String(item.value) === String(bindingClientId.value)) || null
))
const registryEntities = computed(() => {
  const snapshot = asObject(state.value.registry?.snapshot)
  return ['classes', 'entities', 'objects'].flatMap(key => asRows(snapshot[key]))
})
const registryEntityOptions = computed(() => registryEntities.value.map(item => {
  const key = String(item.entity_key || item.key || item.name_en || '').trim()
  const name = item.name_zh || item.name || item.name_en || key
  return { value: key, label: key ? name + ' · ' + key : name || t('未命名对象') }
}).filter(item => item.value))
const bindingConsumerOptions = computed(() => bindingRows.value.map(item => ({
  value: String(item.consumer_key || '').trim(),
  label: consumerName(item) + '（' + item.consumer_key + '）',
})).filter(item => item.value))
const bundleOptions = computed(() => asRows(props.mappingBundles).map(item => ({
  value: Number(item.id),
  label: item.name || item.bundle_name || item.display_name || t('映射包 #{0}', [item.id]),
})).filter(item => Number.isFinite(item.value)))
const actionCapabilityOptions = computed(() => actionCapabilities.value.map(item => ({
  value: capabilityValue('action', capabilityKey(item, 'action')),
  label: capabilityName(item, 'action'),
})))
const functionCapabilityOptions = computed(() => functionCapabilities.value.map(item => ({
  value: capabilityValue('function', capabilityKey(item, 'function')),
  label: capabilityName(item, 'function'),
})))

function defaultBindingForm() {
  return {
    consumer_key: '',
    display_name: '',
    consumer_type: 'application',
    environment_key: 'default',
    mapping_bundle_id: null,
    metadata_text: '{}',
  }
}

function defaultBlueprintForm(blueprint = null, version = null) {
  return {
    blueprint_key: blueprint?.blueprint_key || '',
    display_name: blueprint?.display_name || '',
    description: blueprint?.description || '',
    definition_text: safeJson(version?.definition || {}),
    change_summary: '',
  }
}

function defaultCapabilityForm() {
  return {
    capability_key: '',
    inputs_text: '{}',
    entity_key: '',
    source_consumer_key: '',
  }
}

function synchronizeSelection() {
  const selectedStillPublished = publishedVersions.value.some(item => (
    String(item.id) === String(selectedVersionId.value)
  ))
  if (!selectedStillPublished) {
    selectedVersionId.value = publishedVersions.value[0]?.id || null
  }
}

function synchronizeCapabilitySelection() {
  const stillAvailable = selectableCapabilities.value.some(item => (
    capabilityKey(item, capabilityKind.value) === capabilityForm.value.capability_key
  ))
  if (!stillAvailable) {
    capabilityForm.value.capability_key = capabilityKey(selectableCapabilities.value[0], capabilityKind.value)
  }
}

function environmentLabel(key) {
  const labels = {
    default: '默认环境',
    production: t('生产环境'),
    staging: t('预发环境'),
    test: t('测试环境'),
    dev: t('开发环境'),
  }
  return labels[String(key || '').trim()] || key || 'default'
}

function blueprintTemplateJson() {
  return JSON.stringify({
    pages: [
      {
        key: 'home',
        title: t('首页'),
        sections: [
          {
            key: 'overview',
            title: t('概览'),
            widget: { kind: 'entity_table', entity_key: '' },
            actions: [],
          },
        ],
      },
    ],
  }, null, 2)
}

function inputTemplateFor(capability) {
  const schema = asObject(capability?.input_schema)
  const properties = asObject(schema.properties)
  const required = new Set(asRows(schema.required))
  const buildValue = (property, key) => {
    const type = String(property?.type || '').toLowerCase()
    if (property?.default !== undefined) return property.default
    if (property?.enum?.length) return property.enum[0]
    if (type === 'object') {
      const nested = asObject(property.properties)
      return Object.fromEntries(Object.keys(nested).map(childKey => (
        [childKey, buildValue(nested[childKey], childKey)]
      )))
    }
    if (type === 'array') return []
    if (type === 'boolean') return false
    if (type === 'number' || type === 'integer') return 0
    if (type === 'string') return required.has(key) ? '' : null
    return null
  }
  const skeleton = {}
  for (const key of Object.keys(properties)) {
    if (required.has(key)) skeleton[key] = buildValue(properties[key], key)
  }
  return JSON.stringify(skeleton, null, 2)
}

function applyInputTemplate() {
  capabilityForm.value.inputs_text = inputTemplateFor(selectedCapability.value)
}

function applyBlueprintTemplate() {
  blueprintForm.value.definition_text = blueprintTemplateJson()
  syncPagesFromDefinition()
}

const blueprintEditorMode = ref('visual')
const blueprintPages = ref([])
const blueprintEditorError = ref('')
const blueprintPreviewOpen = ref(false)
const blueprintPreviewTarget = ref(null)

function blankEditorPage() {
  return { key: '', title: '', object_key: null, capability_keys: [] }
}

function capabilityValue(kind, key) {
  return kind + ':' + key
}

function normalizeBlueprintPages(definition) {
  const sourcePages = definition && Array.isArray(definition.pages) ? definition.pages : []
  return sourcePages.map((page, index) => {
    const capabilities = []
    for (const item of (Array.isArray(page.capabilities) ? page.capabilities : [])) {
      const kind = String(item.kind || '').trim().toLowerCase()
      const key = String(item.key || item.action_key || item.function_key || '').trim()
      if (key && (kind === 'action' || kind === 'function')) {
        capabilities.push(capabilityValue(kind, key))
      }
    }
    return {
      key: String(page.key || 'page_' + (index + 1)).trim(),
      title: String(page.title || '').trim(),
      object_key: String(page.object_key || page.entity_key || '').trim() || null,
      capability_keys: capabilities,
    }
  })
}

function compilePagesToDefinition() {
  const pages = blueprintPages.value.map((page, index) => {
    const capabilities = (page.capability_keys || []).map(value => {
      const parts = String(value).split(':')
      return { kind: parts[0] || 'function', key: parts.slice(1).join(':') }
    })
    const compiled = { key: page.key || ('page_' + (index + 1)), title: page.title, capabilities }
    if (page.object_key) compiled.object_key = page.object_key
    return compiled
  })
  return { schema_version: 'app-blueprint/v1', pages }
}

function syncPagesToDefinition() {
  blueprintForm.value.definition_text = JSON.stringify(compilePagesToDefinition(), null, 2)
}

function syncPagesFromDefinition() {
  try {
    const definition = parseObject(blueprintForm.value.definition_text, t('蓝图定义'))
    const pages = normalizeBlueprintPages(definition)
    blueprintPages.value = pages.length ? pages : [blankEditorPage()]
    blueprintEditorError.value = ''
  } catch (error) {
    blueprintEditorError.value = error.message || t('蓝图定义解析失败')
  }
}

function switchBlueprintEditorMode(mode) {
  if (mode === blueprintEditorMode.value) return
  if (mode === 'json') {
    syncPagesToDefinition()
  } else {
    syncPagesFromDefinition()
    if (blueprintEditorError.value) {
      message.warning(blueprintEditorError.value)
      return
    }
  }
  blueprintEditorMode.value = mode
}

function addBlueprintPage() {
  blueprintPages.value.push(blankEditorPage())
}

function removeBlueprintPage(index) {
  blueprintPages.value.splice(index, 1)
  if (!blueprintPages.value.length) blueprintPages.value.push(blankEditorPage())
}

function openBlueprintPreview(blueprint, version) {
  blueprintPreviewTarget.value = { blueprint, version }
  blueprintPreviewOpen.value = true
}

function initBlueprintEditor() {
  blueprintEditorMode.value = 'visual'
  blueprintEditorError.value = ''
  try {
    const definition = parseObject(blueprintForm.value.definition_text, t('蓝图定义'))
    const pages = normalizeBlueprintPages(definition)
    blueprintPages.value = pages.length ? pages : [blankEditorPage()]
  } catch {
    blueprintPages.value = [blankEditorPage()]
  }
}

async function loadGovernance() {
  if (!props.projectId || !props.ontologyId) {
    state.value = emptyState()
    return
  }
  const requestId = ++reloadSequence.value
  loading.value = true
  try {
    const next = await loadOntologyConsumerGovernance({
      apiClient: api,
      projectId: Number(props.projectId),
      ontologyId: Number(props.ontologyId),
      ontologyVersionId: selectedVersionId.value || null,
    })
    if (requestId !== reloadSequence.value) return
    // The loader normally obtains the contract. Keep the direct fallback for
    // older deployments that expose the Registry route after the manager API.
    if (!next.registry && selectedVersionId.value && typeof api.ontology?.getRegistry === 'function') {
      try {
        next.registry = responseData(await api.ontology.getRegistry(
          Number(props.projectId),
          Number(props.ontologyId),
          { version_id: selectedVersionId.value },
        ))
      } catch {
        // The loader has already turned this optional fact into a visible warning.
      }
    }
    state.value = next
    synchronizeCapabilitySelection()
  } catch (error) {
    if (requestId !== reloadSequence.value) return
    state.value = emptyState()
    message.error(error?.response?.data?.detail || error?.message || t('应用与消费治理信息读取失败'))
  } finally {
    if (requestId === reloadSequence.value) loading.value = false
  }
}

function refreshGovernance() {
  void loadGovernance()
}

async function openBindingDialog() {
  if (!hasPublishedVersion.value) return
  bindingForm.value = defaultBindingForm()
  bindingClientMode.value = 'select'
  bindingClientId.value = null
  bindingDialogOpen.value = true
  if (!platformClients.value.length) {
    platformClientsLoading.value = true
    try {
      const response = await api.platform.listClients({ limit: 200 })
      const value = responseData(response)
      platformClients.value = Array.isArray(value) ? value : value?.items || []
    } catch {
      platformClients.value = []
    } finally {
      platformClientsLoading.value = false
    }
  }
}

function applyPickerClient() {
  const client = selectedPickerClient.value
  if (!client) return
  if (!String(bindingForm.value.consumer_key || '').trim()) {
    bindingForm.value.consumer_key = client.tenantId || ''
  }
  if (!String(bindingForm.value.display_name || '').trim()) {
    bindingForm.value.display_name = client.name || ''
  }
}

function openServiceKeyDialog(binding) {
  keyResult.value = null
  keyForm.value = {
    binding,
    name: `${consumerName(binding)} 服务凭据`,
    scopes: ['ontology.registry.read', 'ontology.services.read'],
  }
  keyDialogOpen.value = true
}

async function createServiceKey() {
  const form = keyForm.value
  if (!form.binding?.id || !String(form.name || '').trim() || !form.scopes?.length) {
    message.error(t('请填写凭据名称并至少选择一个 Scope'))
    return
  }
  keySaving.value = true
  try {
    const response = await api.ontology.createConsumerServiceKey(
      Number(props.projectId),
      Number(props.ontologyId),
      Number(form.binding.id),
      { name: String(form.name).trim(), scopes: form.scopes },
    )
    keyResult.value = responseData(response)
    message.success(t('服务凭据已创建；密钥只显示这一次'))
  } catch (error) {
    message.error(error?.response?.data?.detail || error?.message || t('服务凭据创建失败'))
  } finally {
    keySaving.value = false
  }
}

async function saveBinding() {
  if (!hasPublishedVersion.value) return
  const form = bindingForm.value
  if (!String(form.consumer_key || '').trim() || !String(form.display_name || '').trim()) {
    message.error(t('请填写应用技术标识和显示名称'))
    return
  }
  let metadataJson
  try {
    metadataJson = parseObject(form.metadata_text, t('应用元数据'))
  } catch (error) {
    message.error(error.message)
    return
  }
  bindingSaving.value = true
  try {
    await api.ontology.saveManagerBinding(Number(props.projectId), Number(props.ontologyId), {
      consumer_key: String(form.consumer_key).trim(),
      display_name: String(form.display_name).trim(),
      ontology_version_id: selectedVersionId.value,
      mapping_bundle_id: form.mapping_bundle_id ? Number(form.mapping_bundle_id) : null,
      consumer_type: String(form.consumer_type || 'application').trim() || 'application',
      environment_key: String(form.environment_key || 'default').trim() || 'default',
      status: 'active',
      metadata_json: metadataJson,
    })
    bindingDialogOpen.value = false
    message.success(t('应用已绑定到指定本体版本'))
    await loadGovernance()
  } catch (error) {
    message.error(error?.response?.data?.detail || error?.message || t('应用绑定保存失败'))
  } finally {
    bindingSaving.value = false
  }
}

function toggleBinding(binding) {
  const nextStatus = String(binding.status || '').toLowerCase() === 'active' ? 'paused' : 'active'
  const verb = nextStatus === 'active' ? t('恢复') : t('暂停')
  Modal.confirm({
    title: t('{0}应用绑定', [verb]),
    content: t('{0}后不会改变本体版本或映射包，只改变此消费方的使用状态。', [verb]),
    okText: verb,
    cancelText: t('取消'),
    async onOk() {
      try {
        await api.ontology.setManagerBindingStatus(
          Number(props.projectId),
          Number(props.ontologyId),
          binding.id,
          { status: nextStatus },
        )
        message.success(t('已{0}应用绑定', [verb]))
        await loadGovernance()
      } catch (error) {
        message.error(error?.response?.data?.detail || error?.message || t('应用绑定状态更新失败'))
        throw error
      }
    },
  })
}

function latestBlueprintVersion(blueprint) {
  return asRows(blueprint?.versions)[0] || null
}

function openCreateBlueprint() {
  if (!hasPublishedVersion.value) return
  blueprintMode.value = 'create'
  targetBlueprint.value = null
  blueprintForm.value = defaultBlueprintForm()
  blueprintDialogOpen.value = true
  initBlueprintEditor()
}

function openCreateBlueprintVersion(blueprint) {
  if (!hasPublishedVersion.value) return
  blueprintMode.value = 'version'
  targetBlueprint.value = blueprint
  blueprintForm.value = defaultBlueprintForm(blueprint, latestBlueprintVersion(blueprint))
  blueprintDialogOpen.value = true
  initBlueprintEditor()
}

async function saveBlueprint() {
  if (!hasPublishedVersion.value) return
  const form = blueprintForm.value
  if (blueprintMode.value === 'create' && (!String(form.blueprint_key || '').trim() || !String(form.display_name || '').trim())) {
    message.error(t('请填写蓝图技术标识和显示名称'))
    return
  }
  if (blueprintEditorMode.value === 'visual') syncPagesToDefinition()
  let definition
  try {
    definition = parseObject(form.definition_text, t('蓝图定义'))
  } catch (error) {
    message.error(error.message)
    return
  }
  blueprintSaving.value = true
  try {
    if (blueprintMode.value === 'create') {
      await api.ontology.createManagerBlueprint(Number(props.projectId), Number(props.ontologyId), {
        blueprint_key: String(form.blueprint_key).trim(),
        display_name: String(form.display_name).trim(),
        ontology_version_id: selectedVersionId.value,
        definition,
        description: String(form.description || '').trim(),
        change_summary: String(form.change_summary || '').trim(),
      })
      message.success(t('应用蓝图草稿已创建'))
    } else {
      await api.ontology.createManagerBlueprintVersion(
        Number(props.projectId),
        Number(props.ontologyId),
        targetBlueprint.value.id,
        {
          ontology_version_id: selectedVersionId.value,
          definition,
          change_summary: String(form.change_summary || '').trim(),
        },
      )
      message.success(t('应用蓝图新版本已创建'))
    }
    blueprintDialogOpen.value = false
    await loadGovernance()
  } catch (error) {
    message.error(error?.response?.data?.detail || error?.message || t('应用蓝图保存失败'))
  } finally {
    blueprintSaving.value = false
  }
}

function publishBlueprintVersion(blueprint, version) {
  Modal.confirm({
    title: t('发布应用蓝图版本'),
    content: t('将发布 {0} 的第 {1} 个版本，并继续绑定本体 {2}。已发布蓝图版本不可修改。', [blueprint.display_name, version.version_no, versionLabel(selectedVersion.value)]),
    okText: t('发布版本'),
    cancelText: t('取消'),
    async onOk() {
      try {
        await api.ontology.publishManagerBlueprintVersion(
          Number(props.projectId),
          Number(props.ontologyId),
          blueprint.id,
          version.id,
        )
        message.success(t('应用蓝图版本已发布'))
        await loadGovernance()
      } catch (error) {
        message.error(error?.response?.data?.detail || error?.message || t('应用蓝图发布失败'))
        throw error
      }
    },
  })
}

function buildInvocationPayload(confirmed = false) {
  if (!hasPublishedVersion.value) throw new Error(t('请先选择已发布本体版本'))
  const key = String(capabilityForm.value.capability_key || '').trim()
  if (!key) throw new Error(t('请选择已发布的 Action 或 Function'))
  return {
    ontology_version_id: selectedVersionId.value,
    capability_kind: capabilityKind.value,
    capability_key: key,
    inputs: parseObject(capabilityForm.value.inputs_text, t('调用输入')),
    entity_key: String(capabilityForm.value.entity_key || '').trim() || null,
    source_consumer_key: String(capabilityForm.value.source_consumer_key || '').trim() || null,
    confirmed,
  }
}

function confirmationRequired(result) {
  const data = asObject(result?.data)
  return String(result?.status || '').toLowerCase() === 'waiting_confirmation'
    || result?.requires_confirmation === true
    || result?.confirmation_required === true
    || data.requires_confirmation === true
    || data.confirmation_required === true
}

async function invokeCapability({ confirmed = false, payload = null } = {}) {
  let requestPayload
  try {
    requestPayload = payload || buildInvocationPayload(confirmed)
  } catch (error) {
    message.error(error.message || t('调用参数无效'))
    return
  }
  invoking.value = true
  try {
    const response = await api.ontology.invokeManagerCapability(
      Number(props.projectId),
      Number(props.ontologyId),
      { ...requestPayload, confirmed },
    )
    const result = responseData(response)
    invocationResult.value = redactValue(result)
    if (!confirmed && confirmationRequired(result)) {
      pendingInvocation.value = requestPayload
      confirmationDialogOpen.value = true
      return
    }
    pendingInvocation.value = null
    message.success(t('本体能力调用已处理'))
    await loadGovernance()
  } catch (error) {
    invocationResult.value = redactValue(responseData(error?.response) || { error: error?.message || t('调用失败') })
    message.error(error?.response?.data?.detail || error?.message || t('本体能力调用失败'))
  } finally {
    invoking.value = false
  }
}

async function confirmCapabilityInvocation() {
  if (!pendingInvocation.value) return
  confirmationDialogOpen.value = false
  await invokeCapability({ confirmed: true, payload: pendingInvocation.value })
}

watch(
  () => [props.projectId, props.ontologyId, publishedVersionSignature.value],
  () => {
    synchronizeSelection()
    void loadGovernance()
  },
  { immediate: true },
)

watch(selectedVersionId, () => {
  void loadGovernance()
})

watch(capabilityKind, () => {
  synchronizeCapabilitySelection()
})

watch(selectableCapabilities, () => {
  synchronizeCapabilitySelection()
}, { deep: true })

watch(bindingClientId, () => {
  applyPickerClient()
})

watch(blueprintEditorMode, (next, previous) => {
  if (!next || next === previous) return
  if (next === 'json') {
    syncPagesToDefinition()
  } else {
    syncPagesFromDefinition()
    if (blueprintEditorError.value) {
      message.warning(blueprintEditorError.value)
      blueprintEditorMode.value = 'json'
    }
  }
})
</script>

<template>
  <section class="consumer-governance">
    <header class="consumer-governance__header">
      <div>
        <span class="consumer-governance__kicker">{{ $t('本体控制面') }}</span>
        <h2>{{ $t('应用与消费治理') }}</h2>
        <p>{{ $t('应用、蓝图和能力调用均显式绑定已发布版本；不会使用 latest 或工作副本。') }}</p>
      </div>
      <div class="consumer-governance__header-actions">
        <a-button type="link" size="small" @click="emit('open-services')">{{ $t('服务目录') }}</a-button>
        <a-select
          v-model:value="selectedVersionId"
          class="release-select"
          :disabled="!publishedVersions.length"
          :placeholder="$t('选择已发布版本')"
          :aria-label="$t('选择已发布本体版本')"
        >
          <a-select-option v-for="item in publishedVersions" :key="item.id" :value="item.id">
            {{ versionLabel(item) }}
          </a-select-option>
        </a-select>
        <a-tooltip :title="$t('重新读取消费治理信息')">
          <a-button shape="circle" :loading="loading" :aria-label="$t('重新读取消费治理信息')" @click="refreshGovernance">
            <ReloadOutlined />
          </a-button>
        </a-tooltip>
      </div>
    </header>

    <div v-if="hasPublishedVersion" class="consumer-guide-strip">
      <div class="consumer-guide-step">
        <em>1</em>
        <span><strong>{{ $t('选择已发布版本') }}</strong><small>{{ $t('右上角选定后，本页所有操作都只作用于这个版本') }}</small></span>
      </div>
      <div class="consumer-guide-step">
        <em>2</em>
        <span><strong>{{ $t('绑定应用') }}</strong><small>{{ $t('从已有 API Client 中挑选即可，系统会自动带出消费方标识') }}</small></span>
      </div>
      <div class="consumer-guide-step">
        <em>3</em>
        <span><strong>{{ $t('生成密钥或试运行') }}</strong><small>{{ $t('给应用签发服务密钥；即使没有 Action/Function，本体语义数据服务也可以直接消费') }}</small></span>
      </div>
    </div>

    <a-alert
      v-if="!hasPublishedVersion"
      class="release-alert"
      type="warning"
      show-icon
      :message="$t('暂无已发布版本')"
      :description="$t('先在“版本与变更”中固化本体版本，再创建应用绑定、应用蓝图或调用已发布能力。这里不会使用 latest。')"
    />

    <a-alert
      v-else-if="state.warnings?.length"
      class="release-alert"
      type="warning"
      show-icon
      :message="$t('部分消费治理信息暂时不可用')"
      :description="state.warnings.map(item => `${item.key}：${item.message}`).join('；')"
    />

    <div v-if="hasPublishedVersion" class="release-context">
      <SafetyCertificateOutlined />
      <span>{{ $t('当前消费上下文') }}</span>
      <strong>{{ versionLabel(selectedVersion) }}</strong>
      <span v-if="!state.registry" class="release-context__warning"><WarningOutlined /> {{ $t('未取得完整 Registry 契约，能力试运行不可用') }}</span>
      <details class="release-context-details"><summary>{{ $t('查看技术信息') }}</summary><code>ontology_version_id={{ selectedVersionId }}</code></details>
    </div>

    <a-spin :spinning="loading">
      <a-tabs
        v-model:active-key="selectedSection"
        class="consumer-governance__tabs"
        :class="{ 'consumer-governance__tabs--external': navigationMode === 'external' }"
      >
        <a-tab-pane key="bindings" :tab="$t('应用绑定')">
          <section class="governance-section">
            <header class="section-heading">
              <div><strong>{{ $t('应用绑定') }}</strong><span>{{ $t('每个消费方固定使用一个已发布本体版本与可选映射包。') }}</span></div>
              <a-button type="primary" :disabled="!hasPublishedVersion" @click="openBindingDialog"><PlusOutlined />{{ $t('新建绑定') }}</a-button>
            </header>
            <a-table :data-source="bindingRows" :pagination="bindingPagination" size="small" row-key="id" :scroll="{ x: 900 }">
              <a-table-column :title="$t('消费方')" key="consumer" :width="240"><template #default="{ record }"><div class="primary-cell"><strong>{{ consumerName(record) }}</strong></div></template></a-table-column>
              <a-table-column :title="$t('本体版本')" key="version" :width="150"><template #default="{ record }"><span>{{ bindingVersionName(record) }}</span></template></a-table-column>
              <a-table-column :title="$t('环境')" key="environment" :width="135"><template #default="{ record }">{{ environmentLabel(record.environment_key) }}</template></a-table-column>
              <a-table-column :title="$t('映射包')" key="mapping" :width="130"><template #default="{ record }">{{ mappingBundleLabel(record) }}</template></a-table-column>
              <a-table-column :title="$t('状态')" key="status" :width="100"><template #default="{ record }"><a-tag :color="statusColor(record.status)">{{ statusLabel(record.status) }}</a-tag></template></a-table-column>
              <a-table-column :title="$t('操作')" key="actions" :width="190"><template #default="{ record }"><a-button type="link" size="small" :disabled="record.status !== 'active'" @click="openServiceKeyDialog(record)">{{ $t('生成服务密钥') }}</a-button><a-tooltip :title="record.status === 'active' ? $t('暂停绑定') : $t('恢复绑定')"><a-button type="text" size="small" :aria-label="record.status === 'active' ? $t('暂停绑定') : $t('恢复绑定')" @click="toggleBinding(record)"><PauseCircleOutlined v-if="record.status === 'active'" /><PlayCircleOutlined v-else /></a-button></a-tooltip></template></a-table-column>
            </a-table>
            <a-empty v-if="!bindingRows.length && !loading" :image="false" :description="$t('尚未有应用绑定')" />
          </section>
        </a-tab-pane>

        <a-tab-pane key="impact" :tab="$t('版本影响')">
          <section class="governance-section">
            <header class="section-heading"><div><strong>{{ $t('版本影响') }}</strong><span>{{ $t('仅统计当前选中的已发布版本，供发布和变更评审使用。') }}</span></div></header>
            <div v-if="impact" class="impact-summary">
              <div><strong>{{ impact.active_consumer_count || 0 }}</strong><span>{{ $t('活跃消费方') }}</span></div>
              <div><strong>{{ impact.binding_count || 0 }}</strong><span>{{ $t('全部绑定') }}</span></div>
              <div><strong>{{ impact.blueprint_count || 0 }}</strong><span>{{ $t('蓝图版本') }}</span></div>
              <div><strong>{{ impact.invocation_count || 0 }}</strong><span>{{ $t('调用记录') }}</span></div>
            </div>
            <div v-if="impact" class="impact-details">
              <section><strong>{{ $t('消费方') }}</strong><div class="impact-details__list"><a-empty v-if="!(impact.bindings || []).length" :image="false" :description="$t('无绑定')" /><ul v-else><li v-for="item in impact.bindings" :key="`${item.consumer_key}:${item.environment_key}`"><strong>{{ consumerName(item) }}</strong><span>{{ item.environment_key }} · {{ statusLabel(item.status) }}</span></li></ul></div></section>
              <section><strong>{{ $t('蓝图使用') }}</strong><div class="impact-details__list"><a-empty v-if="!(impact.blueprints || []).length" :image="false" :description="$t('无蓝图版本')" /><ul v-else><li v-for="item in impact.blueprints" :key="`${item.blueprint_key}:${item.version}`"><strong>{{ blueprintName(item) }}</strong><span>v{{ item.version }} · {{ statusLabel(item.status) }}</span></li></ul></div></section>
              <section><strong>{{ $t('能力调用') }}</strong><div class="impact-details__list"><a-empty v-if="!(impact.invocations || []).length" :image="false" :description="$t('无调用记录')" /><ul v-else><li v-for="item in impact.invocations" :key="`${item.capability_kind}:${item.capability_key}:${item.status}`"><strong>{{ invocationName(item) }}</strong><span>{{ statusLabel(item.status) }}</span></li></ul></div></section>
            </div>
            <a-empty v-if="!impact && !loading" :image="false" :description="$t('当前版本暂无影响摘要')" />
          </section>
        </a-tab-pane>

        <a-tab-pane key="blueprints" :tab="$t('应用蓝图')">
          <section class="governance-section">
            <header class="section-heading">
              <div><strong>{{ $t('应用蓝图') }}</strong><span>{{ $t('蓝图定义与页面实现解耦，每一版都固定引用一个本体发布版本。') }}</span></div>
              <a-button type="primary" :disabled="!hasPublishedVersion" @click="openCreateBlueprint"><AppstoreAddOutlined />{{ $t('新建蓝图') }}</a-button>
            </header>
            <div v-if="blueprintRows.length" class="blueprint-list">
              <article v-for="blueprint in blueprintRows" :key="blueprint.id" class="blueprint-row">
                <header><div class="primary-cell"><strong>{{ blueprintName(blueprint) }}</strong><span v-if="blueprint.description">{{ blueprint.description }}</span></div><a-button size="small" @click="openCreateBlueprintVersion(blueprint)"><PlusOutlined />{{ $t('新版本') }}</a-button></header>
                <div class="blueprint-versions">
                  <div v-for="version in blueprint.versions || []" :key="version.id" class="blueprint-version">
                    <div><strong>v{{ version.version_no }}</strong><span>{{ $t('本体 \u007b0\u007d', [version.ontology_version_id ? `#${version.ontology_version_id}` : '-']) }}</span><small>{{ version.change_summary || $t('未填写变更说明') }}</small></div>
                    <div class="blueprint-version__actions"><a-tag :color="statusColor(version.status)">{{ statusLabel(version.status) }}</a-tag><a-button v-if="version.status === 'published'" type="link" size="small" @click="openBlueprintPreview(blueprint, version)"><EyeOutlined />{{ $t('预览') }}</a-button><a-button v-if="version.status === 'draft'" type="link" size="small" @click="publishBlueprintVersion(blueprint, version)"><RocketOutlined />{{ $t('发布') }}</a-button></div>
                  </div>
                </div>
              </article>
            </div>
            <a-empty v-else-if="!loading" :image="false" :description="$t('尚未创建应用蓝图')" />
          </section>
        </a-tab-pane>

        <a-tab-pane key="run" :tab="$t('能力试运行')">
          <section class="governance-section">
            <header class="section-heading"><div><strong>{{ $t('已发布能力试运行') }}</strong><span>{{ $t('能力选项完全来自当前 Registry；不允许输入任意 Action 或 Function 技术标识。') }}</span></div></header>
            <a-alert v-if="!state.registry" type="warning" show-icon :message="$t('Registry 契约尚不可用')" :description="$t('请先检查本体版本发布与 Registry 服务状态，再执行能力调用。')" />
            <a-alert v-else-if="!actionCapabilities.length && !functionCapabilities.length" type="info" show-icon :message="$t('当前版本没有可试运行的 Action / Function')" :description="$t('本体语义数据服务（语义版本包、MCP 接入）不依赖能力，可直接在“服务目录”查看消费端点；需要写操作或计算能力时，先在结构治理中定义并重新固化版本。')" />
            <a-form v-else layout="vertical" class="capability-form">
              <div class="form-grid">
                <a-form-item :label="$t('能力类型')"><a-radio-group v-model:value="capabilityKind"><a-radio-button value="action">{{ $t('Action（写操作）') }}</a-radio-button><a-radio-button value="function">{{ $t('Function（查询/计算）') }}</a-radio-button></a-radio-group><span class="form-hint">{{ $t('Action 会改动业务数据、需要确认；Function 只读取或计算，不会写数据。') }}</span></a-form-item>
                <a-form-item :label="$t('已发布能力')" required><a-select v-model:value="capabilityForm.capability_key" :placeholder="$t('选择 Registry 中的能力')" :disabled="!selectableCapabilities.length"><a-select-option v-for="item in selectableCapabilities" :key="capabilityKey(item, capabilityKind)" :value="capabilityKey(item, capabilityKind)">{{ capabilityName(item, capabilityKind) }}</a-select-option></a-select></a-form-item>
              </div>
              <a-alert v-if="selectedCapability" class="capability-contract" type="info" show-icon :message="capabilityName(selectedCapability, capabilityKind)" :description="selectedCapability.description || $t('该能力未填写说明')" />
              <a-alert v-if="selectedCapabilityRequiresConfirmation" class="capability-contract" type="warning" show-icon :message="$t('该 Action 要求人工确认')" :description="$t('第一次调用会返回待确认状态；确认后才会实际提交执行。')" />
              <div class="form-grid">
                <a-form-item :label="$t('目标对象（可选）')">
                  <a-select v-model:value="capabilityForm.entity_key" :options="registryEntityOptions" allow-clear show-search :filter-option="(input, option) => String(option?.label || '').toLowerCase().includes(String(input || '').toLowerCase())" :placeholder="$t('不选择则由能力自行决定对象')" />
                  <span class="form-hint">{{ $t('从当前已发布版本的对象清单中选择，不需要手填对象标识。') }}</span>
                </a-form-item>
                <a-form-item :label="$t('来源消费方（可选）')">
                  <a-select v-model:value="capabilityForm.source_consumer_key" :options="bindingConsumerOptions" allow-clear show-search :filter-option="(input, option) => String(option?.label || '').toLowerCase().includes(String(input || '').toLowerCase())" :placeholder="$t('选择发起调用的应用绑定')" />
                  <span class="form-hint">{{ $t('从已创建的应用绑定中选择；用于审计与权限判定。') }}</span>
                </a-form-item>
              </div>
              <a-form-item :label="$t('调用输入')" required>
                <div class="input-template-row">
                  <a-textarea v-model:value="capabilityForm.inputs_text" :rows="8" class="json-input" />
                  <a-button size="small" :disabled="!selectedCapability" @click="applyInputTemplate">{{ $t('按输入模板填充') }}</a-button>
                </div>
                <span class="form-hint">{{ $t('点击“按输入模板填充”会按所选能力的输入定义生成骨架，再替换为真实业务值即可。服务端会继续做权限和发布契约校验。') }}</span>
              </a-form-item>
              <a-button type="primary" :loading="invoking" :disabled="!capabilityForm.capability_key" @click="invokeCapability()"><SendOutlined />{{ $t('调用已发布能力') }}</a-button>
            </a-form>
            <section v-if="invocationResult" class="invocation-result"><header><strong>{{ $t('最近调用结果') }}</strong><a-tag :color="statusColor(invocationResult.status)">{{ statusLabel(invocationResult.status) }}</a-tag></header><pre>{{ formatJson(invocationResult) }}</pre></section>
          </section>
        </a-tab-pane>

        <a-tab-pane key="audit" :tab="$t('调用审计')">
          <section class="governance-section">
            <header class="section-heading"><div><strong>{{ $t('调用审计') }}</strong><span>{{ $t('记录已发布本体能力的调用结果，输入输出会按安全策略脱敏。') }}</span></div></header>
            <a-table :data-source="invocationRows" :pagination="invocationPagination" size="small" row-key="id" :scroll="{ x: 940 }">
              <a-table-column :title="$t('时间')" key="created_at" :width="165"><template #default="{ record }">{{ formatAppDateTime(record.created_at) || '-' }}</template></a-table-column>
              <a-table-column :title="$t('能力')" key="capability" :width="220"><template #default="{ record }"><div class="primary-cell"><strong>{{ invocationName(record) }}</strong><span>{{ record.capability_kind === 'action' ? 'Action' : 'Function' }}</span></div></template></a-table-column>
              <a-table-column :title="$t('状态')" key="status" :width="105"><template #default="{ record }"><a-tag :color="statusColor(record.status)">{{ statusLabel(record.status) }}</a-tag></template></a-table-column>
              <a-table-column :title="$t('耗时')" key="duration" :width="95"><template #default="{ record }">{{ record.duration_ms === null || record.duration_ms === undefined ? '-' : `${record.duration_ms} ms` }}</template></a-table-column>
              <a-table-column :title="$t('来源')" key="source" :width="160"><template #default="{ record }">{{ record.source_consumer_key || '-' }}</template></a-table-column>
              <a-table-column :title="$t('结果摘要')" key="result"><template #default="{ record }"><details class="audit-details"><summary>{{ $t('查看') }}</summary><pre>{{ formatJson(record.result_summary) }}</pre></details></template></a-table-column>
            </a-table>
            <a-empty v-if="!invocationRows.length && !loading" :image="false" :description="$t('当前版本尚无调用审计记录')" />
          </section>
        </a-tab-pane>
      </a-tabs>
    </a-spin>

    <a-modal v-model:open="bindingDialogOpen" :title="$t('新建应用绑定')" :confirm-loading="bindingSaving" :ok-text="$t('保存绑定')" :cancel-text="$t('取消')" width="720px" @ok="saveBinding">
      <a-alert class="modal-release-notice" type="info" show-icon :message="$t('将绑定到 \u007b0\u007d', [versionLabel(selectedVersion)])" :description="$t('应用部署后应保存此明确版本引用，而不是跟随草稿或 latest。')" />
      <a-form layout="vertical" class="consumer-form">
        <a-form-item :label="$t('选择消费方')" required>
          <a-radio-group v-model:value="bindingClientMode">
            <a-radio-button value="select">{{ $t('从已有 API Client 选择') }}</a-radio-button>
            <a-radio-button value="manual">{{ $t('手动填写技术标识') }}</a-radio-button>
          </a-radio-group>
          <span class="form-hint">{{ $t('消费方就是调用本体服务的应用。API Client 在“系统管理 → 平台管理”中创建，选择后会自动带出下方标识和名称。') }}</span>
        </a-form-item>
        <a-form-item v-if="bindingClientMode === 'select'" :label="$t('已有 API Client')">
          <a-select
            v-model:value="bindingClientId"
            :loading="platformClientsLoading"
            :options="clientPickerOptions"
            :placeholder="$t('选择要绑定本体的应用')"
            show-search
            :filter-option="(input, option) => String(option?.label || '').toLowerCase().includes(String(input || '').toLowerCase())"
          />
          <span class="form-hint">{{ $t('只列出当前项目或全平台的 API Client；没有合适选项时切换到“手动填写”。') }}</span>
        </a-form-item>
        <div class="form-grid">
          <a-form-item :label="$t('消费方技术标识')" required>
            <a-input v-model:value="bindingForm.consumer_key" :placeholder="$t('tenant_xxx 格式，由系统自动生成')" />
            <span class="form-hint">{{ $t('这是应用与本体服务的匹配凭据（API Client 的 tenant_id），一般不用手填。') }}</span>
          </a-form-item>
          <a-form-item :label="$t('显示名称')" required>
            <a-input v-model:value="bindingForm.display_name" :placeholder="$t('例如 CRM 控制台')" />
          </a-form-item>
        </div>
        <div class="form-grid">
          <a-form-item :label="$t('消费方类型')">
            <a-select v-model:value="bindingForm.consumer_type" :options="[{ label: $t('业务应用'), value: 'application' }, { label: $t('平台服务'), value: 'service' }, { label: $t('AI 助手'), value: 'agent' }]" />
            <span class="form-hint">{{ $t('只是分类标记，不影响调用权限。') }}</span>
          </a-form-item>
          <a-form-item :label="$t('使用环境')">
            <a-select v-model:value="bindingForm.environment_key" :options="[{ label: $t('默认环境'), value: 'default' }, { label: $t('生产环境'), value: 'production' }, { label: $t('预发环境'), value: 'staging' }, { label: $t('测试环境'), value: 'test' }, { label: $t('开发环境'), value: 'dev' }]" />
            <span class="form-hint">{{ $t('同一应用可以按环境创建多条绑定，互不影响。') }}</span>
          </a-form-item>
        </div>
        <a-form-item :label="$t('数据映射包（可选）')">
          <a-select
            v-model:value="bindingForm.mapping_bundle_id"
            :options="bundleOptions"
            allow-clear
            show-search
            :filter-option="(input, option) => String(option?.label || '').toLowerCase().includes(String(input || '').toLowerCase())"
            :placeholder="$t('不选择则使用该版本默认映射')"
          />
          <span class="form-hint">{{ $t('仅当这个应用需要与默认不同的数据映射时才选择；通常保持为空即可。') }}</span>
        </a-form-item>
        <a-form-item :label="$t('应用备注（可选，JSON）')">
          <a-textarea v-model:value="bindingForm.metadata_text" :rows="4" class="json-input" :placeholder="$t('\u007b\u0022team\u0022: \u0022数据平台组\u0022\u007d')" />
          <span class="form-hint">{{ $t('业务备注，不影响服务调用；保持空对象也可以。') }}</span>
        </a-form-item>
      </a-form>
    </a-modal>

    <a-modal v-model:open="keyDialogOpen" :title="$t('生成本体服务密钥')" :confirm-loading="keySaving" :ok-text="keyResult ? $t('关闭') : $t('生成密钥')" :cancel-text="$t('取消')" width="620px" @ok="keyResult ? (keyDialogOpen = false) : createServiceKey()">
      <template v-if="!keyResult">
        <a-alert type="info" show-icon :message="$t('消费方：\u007b0\u007d', [consumerName(keyForm.binding || {})])" :description="$t('密钥只允许访问当前项目中已发布且绑定的本体服务。')" />
        <a-form layout="vertical" class="consumer-form">
          <a-form-item :label="$t('凭据名称')" required><a-input v-model:value="keyForm.name" :placeholder="$t('例如 CRM 生产服务')" /></a-form-item>
          <a-form-item :label="$t('允许的服务范围')" required><a-checkbox-group v-model:value="keyForm.scopes" :options="[{ label: $t('读取本体版本包'), value: 'ontology.registry.read' }, { label: $t('读取服务目录'), value: 'ontology.services.read' }, { label: $t('调用已发布能力'), value: 'ontology.services.invoke' }, { label: $t('确认执行 Action'), value: 'ontology.services.action.confirm' }]" /></a-form-item>
        </a-form>
      </template>
      <template v-else>
        <a-alert type="warning" show-icon :message="$t('请立即保存密钥')" :description="$t('出于安全原因，密钥明文不会再次显示。')" />
        <dl class="service-key-result"><div><dt>Key ID</dt><dd><code>{{ keyResult.key?.key_id }}</code></dd></div><div><dt>Key Secret</dt><dd><code>{{ keyResult.key?.key_secret }}</code></dd></div><div><dt>{{ $t('服务地址') }}</dt><dd><code>/api/v1/ontology/{{ props.ontologyId }}/services/versions/{{ keyResult.binding?.ontology_version_id }}/mcp</code></dd></div></dl>
      </template>
    </a-modal>

    <a-modal v-model:open="blueprintDialogOpen" :title="blueprintMode === 'create' ? $t('新建应用蓝图') : $t('创建 \u007b0\u007d 的新版本', [targetBlueprint?.display_name || ''])" :confirm-loading="blueprintSaving" :ok-text="$t('保存草稿')" :cancel-text="$t('取消')" width="800px" @ok="saveBlueprint">
      <a-alert class="modal-release-notice" type="info" show-icon :message="$t('蓝图将绑定到 \u007b0\u007d', [versionLabel(selectedVersion)])" :description="$t('蓝图版本不可变；修改应用体验时创建新版本，再单独发布。')" />
      <a-form layout="vertical" class="consumer-form">
        <a-alert class="modal-release-notice" type="info" show-icon :message="$t('蓝图是什么')" :description="$t('蓝图声明了应用页面由哪些对象、能力和视图组成；它把页面实现与本体版本解耦，发布后应用按蓝图渲染界面。')" />
        <template v-if="blueprintMode === 'create'">
          <div class="form-grid">
            <a-form-item :label="$t('蓝图技术标识')" required>
              <a-input v-model:value="blueprintForm.blueprint_key" :placeholder="$t('例如 sales_workspace')" />
              <span class="form-hint">{{ $t('只用小写字母、数字和下划线；创建后不可修改，建议用稳定业务名。') }}</span>
            </a-form-item>
            <a-form-item :label="$t('显示名称')" required>
              <a-input v-model:value="blueprintForm.display_name" :placeholder="$t('例如 销售工作台')" />
            </a-form-item>
          </div>
          <a-form-item :label="$t('蓝图说明')">
            <a-textarea v-model:value="blueprintForm.description" :rows="2" :placeholder="$t('一句话说明这个蓝图给谁用、包含哪些页面')" />
          </a-form-item>
        </template>
        <a-form-item :label="$t('变更说明')">
          <a-input v-model:value="blueprintForm.change_summary" :placeholder="$t('说明本次版本的页面、交互或能力引用变化')" />
        </a-form-item>
        <a-form-item :label="$t('编辑方式')">
          <a-radio-group v-model:value="blueprintEditorMode">
            <a-radio-button value="visual">{{ $t('可视化设计') }}</a-radio-button>
            <a-radio-button value="json">{{ $t('JSON 定义（高级）') }}</a-radio-button>
          </a-radio-group>
          <span class="form-hint">{{ $t('可视化设计像搭积木一样选页面、对象和能力，系统自动生成定义；高级模式直接编辑 JSON。') }}</span>
        </a-form-item>

        <template v-if="blueprintEditorMode === 'visual'">
          <div class="blueprint-page-list">
            <article v-for="(page, index) in blueprintPages" :key="index" class="blueprint-page-card">
              <header>
                <strong>{{ $t('页面 \u007b0\u007d', [index + 1]) }}</strong>
                <a-button type="text" size="small" danger :disabled="blueprintPages.length <= 1" @click="removeBlueprintPage(index)">{{ $t('删除') }}</a-button>
              </header>
              <div class="form-grid">
                <a-form-item :label="$t('页面标题')" required>
                  <a-input v-model:value="page.title" :placeholder="$t('例如 订单列表')" />
                </a-form-item>
                <a-form-item :label="$t('页面标识')">
                  <a-input v-model:value="page.key" :placeholder="$t('例如 order_list，留空自动生成')" />
                  <span class="form-hint">{{ $t('只影响技术引用，用户看不到。') }}</span>
                </a-form-item>
              </div>
              <a-form-item :label="$t('本页承载的对象（可选）')">
                <a-select v-model:value="page.object_key" :options="registryEntityOptions" allow-clear show-search :filter-option="(input, option) => String(option?.label || '').toLowerCase().includes(String(input || '').toLowerCase())" :placeholder="$t('选择后，预览会优先展示该对象的数据')" />
                <span class="form-hint">{{ $t('从当前已发布版本的对象清单中选择。') }}</span>
              </a-form-item>
              <a-form-item :label="$t('本页可用能力（可选）')">
                <div class="blueprint-capability-pickers">
                  <div class="blueprint-capability-picker">
                    <span class="picker-label">{{ $t('Action（写操作，需确认）') }}</span>
                    <a-checkbox-group v-if="actionCapabilityOptions.length" v-model:value="page.capability_keys" :options="actionCapabilityOptions" />
                    <span v-else class="form-hint">{{ $t('当前版本没有已发布 Action') }}</span>
                  </div>
                  <div class="blueprint-capability-picker">
                    <span class="picker-label">{{ $t('Function（查询/计算）') }}</span>
                    <a-checkbox-group v-if="functionCapabilityOptions.length" v-model:value="page.capability_keys" :options="functionCapabilityOptions" />
                    <span v-else class="form-hint">{{ $t('当前版本没有已发布 Function') }}</span>
                  </div>
                </div>
                <span class="form-hint">{{ $t('勾选后，页面预览会出现对应按钮；Action 需要确认才会真正执行。') }}</span>
              </a-form-item>
            </article>
          </div>
          <a-button block size="small" @click="addBlueprintPage"><PlusOutlined />{{ $t('添加页面') }}</a-button>
        </template>

        <template v-else>
          <a-form-item :label="$t('蓝图定义')" required>
            <div class="input-template-row">
              <a-textarea v-model:value="blueprintForm.definition_text" :rows="14" class="json-input" />
              <a-button size="small" @click="applyBlueprintTemplate">{{ $t('插入示例结构') }}</a-button>
            </div>
            <span class="form-hint">{{ $t('JSON 描述页面、区块和引用的对象/能力；引用的对象和能力必须存在于当前已发布版本。切回可视化设计时会自动解析这份 JSON。') }}</span>
          </a-form-item>
        </template>
      </a-form>
    </a-modal>

    <a-modal v-model:open="confirmationDialogOpen" :title="$t('确认执行 Action')" :ok-text="$t('确认提交')" :cancel-text="$t('取消')" :confirm-loading="invoking" @ok="confirmCapabilityInvocation">
      <a-alert type="warning" show-icon :message="$t('该 Action 将执行写操作')" :description="$t('已完成前置校验。确认后将按当前本体发布版本和权限策略实际提交。')" />
    </a-modal>

    <OntologyBlueprintPreview
      v-model:open="blueprintPreviewOpen"
      :project-id="projectId"
      :ontology-id="ontologyId"
      :blueprint="(blueprintPreviewTarget && blueprintPreviewTarget.blueprint) || null"
      :version="(blueprintPreviewTarget && blueprintPreviewTarget.version) || null"
    />
  </section>
</template>

<style scoped>
.consumer-governance { min-width: 0; padding: 18px 0 4px; color: #344054; font-size: 14px; }
.consumer-governance__header, .section-heading, .blueprint-row > header, .invocation-result > header { display: flex; align-items: flex-start; justify-content: space-between; gap: 16px; }
.consumer-governance__header > div:first-child, .section-heading > div, .primary-cell { display: grid; gap: 3px; min-width: 0; }
.consumer-governance__kicker { color: #718096; font-size: 11px; }
.consumer-governance h2 { margin: 0; color: #22304b; font-size: 18px; }
.consumer-governance__header p, .section-heading span, .primary-cell span, .form-hint { margin: 2px 0 0; color: #667085; font-size: 12px; line-height: 1.55; }
.consumer-governance__header-actions { display: inline-flex; align-items: center; flex: 0 0 auto; gap: 8px; }
.release-select { width: 210px; }
.release-alert { margin: 14px 0; }
.release-context { display: flex; align-items: center; flex-wrap: wrap; gap: 7px; margin: 14px 0 4px; padding: 9px 11px; border: 1px solid #dbe5f4; border-radius: 5px; background: #f8fbff; color: #475467; font-size: 12px; }
.release-context > .anticon { color: #466ac0; }
.release-context strong { color: #344054; }
.release-context code, .primary-cell code { color: #64748b; font-size: 11px; }
.release-context__warning { display: inline-flex; align-items: center; gap: 4px; color: #b54708; }
.release-context-details { display: inline-flex; align-items: center; gap: 4px; margin-left: auto; }
.release-context-details summary { color: #466ac0; cursor: pointer; font-size: 13px; }
.release-context-details code { color: #64748b; font-size: 12px; }
.consumer-governance__tabs { min-width: 0; }
.consumer-guide-strip { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 8px; margin: 14px 0 4px; }
.consumer-guide-step { display: flex; align-items: flex-start; gap: 8px; padding: 9px 10px; border: 1px solid #dbe5f4; border-radius: 6px; background: #f8fbff; }
.consumer-guide-step em { display: inline-grid; width: 20px; height: 20px; flex: 0 0 auto; place-items: center; border-radius: 50%; background: #466ac0; color: #fff; font-size: 11px; font-style: normal; font-weight: 700; }
.consumer-guide-step span { display: grid; gap: 2px; min-width: 0; }
.consumer-guide-step strong { color: #344054; font-size: 12px; }
.consumer-guide-step small { color: #7a8495; font-size: 11px; line-height: 1.5; }
.input-template-row { display: grid; gap: 6px; }
.input-template-row .ant-btn { justify-self: end; }
.blueprint-page-list { display: grid; gap: 10px; max-height: 380px; overflow: auto; padding-right: 4px; scrollbar-gutter: stable; }
.blueprint-page-card { padding: 12px; border: 1px solid #e6eaf0; border-radius: 6px; background: #fbfcfe; }
.blueprint-page-card > header { display: flex; align-items: center; justify-content: space-between; margin-bottom: 8px; }
.blueprint-page-card > header strong { color: #344054; font-size: 13px; }
.blueprint-capability-pickers { display: grid; gap: 8px; width: 100%; }
.blueprint-capability-picker { display: grid; gap: 4px; padding: 8px; border: 1px solid #edf0f4; border-radius: 4px; background: #fff; }
.picker-label { color: #7a8495; font-size: 11px; font-weight: 600; }
.blueprint-capability-picker :deep(.ant-checkbox-group) { display: flex; flex-wrap: wrap; gap: 2px 16px; }
@media (max-width: 760px) { .consumer-guide-strip { grid-template-columns: 1fr; } }
.consumer-governance__tabs--external :deep(> .ant-tabs-nav) { display: none; }
.governance-section { min-width: 0; padding: 14px 0 4px; }
.section-heading { margin-bottom: 14px; }
.section-heading strong { color: #344054; font-size: 14px; }
.primary-cell strong { overflow: hidden; color: #344054; font-size: 12px; text-overflow: ellipsis; white-space: nowrap; }
.impact-summary { display: grid; grid-template-columns: repeat(4, minmax(110px, 1fr)); margin-bottom: 14px; border: 1px solid #e2e8f0; background: #fff; }
.impact-summary > div { display: grid; gap: 2px; min-height: 68px; align-content: center; padding: 9px 12px; border-right: 1px solid #e2e8f0; }
.impact-summary > div:last-child { border-right: 0; }
.impact-summary strong { color: #182338; font-size: 20px; line-height: 24px; }
.impact-summary span { color: #64748b; font-size: 11px; }
.impact-details { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 10px; }
.impact-details section { min-width: 0; padding: 10px 11px; border: 1px solid #e7ebf1; border-radius: 5px; background: #fff; }
.impact-details section > strong { color: #475467; font-size: 12px; }
.impact-details ul { display: grid; gap: 7px; margin: 9px 0 0; padding: 0; list-style: none; }
.impact-details__list { max-height: 210px; overflow: auto; scrollbar-gutter: stable; }
.impact-details li { display: grid; gap: 2px; min-width: 0; }
.impact-details code { overflow: hidden; color: #475467; font-size: 11px; text-overflow: ellipsis; white-space: nowrap; }
.impact-details span { color: #7a8495; font-size: 10px; }
.impact-details li strong { overflow: hidden; color: #344054; font-size: 13px; text-overflow: ellipsis; white-space: nowrap; }
.blueprint-list { display: grid; gap: 9px; max-height: min(520px, calc(100vh - 400px)); overflow: auto; padding-right: 4px; scrollbar-gutter: stable; }
.blueprint-row { min-width: 0; padding: 13px; border: 1px solid #e6eaf0; border-radius: 6px; background: #fff; }
.blueprint-row > header { align-items: center; }
.blueprint-versions { display: grid; gap: 2px; margin-top: 11px; padding-top: 10px; border-top: 1px solid #eef2f6; }
.blueprint-version { display: flex; align-items: center; justify-content: space-between; gap: 12px; padding: 7px 0; }
.blueprint-version > div:first-child { display: grid; grid-template-columns: 44px minmax(100px, .8fr) minmax(0, 1fr); align-items: center; gap: 8px; min-width: 0; }
.blueprint-version strong { color: #344054; font-size: 12px; }
.blueprint-version span, .blueprint-version small { overflow: hidden; color: #7a8495; font-size: 11px; text-overflow: ellipsis; white-space: nowrap; }
.blueprint-version__actions { display: inline-flex; align-items: center; flex: 0 0 auto; gap: 4px; }
.capability-form { max-width: 860px; }
.form-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 0 14px; }
.capability-contract, .modal-release-notice { margin: 0 0 13px; }
.json-input { font-family: Consolas, 'Courier New', monospace; font-size: 12px; }
.form-hint { display: block; margin-top: 4px; font-size: 11px; }
.invocation-result { margin-top: 16px; padding: 12px; border: 1px solid #e2e8f0; border-radius: 5px; background: #fbfcfe; }
.invocation-result > header { align-items: center; }
.invocation-result strong { color: #475467; font-size: 12px; }
.invocation-result pre, .audit-details pre { max-height: 280px; margin: 10px 0 0; padding: 10px; overflow: auto; border-radius: 4px; background: #101828; color: #d0d5dd; font-size: 11px; line-height: 1.5; white-space: pre-wrap; word-break: break-word; }
.audit-details summary { color: #466ac0; cursor: pointer; font-size: 11px; }
.consumer-form { padding-top: 5px; }
.service-key-result { display: grid; gap: 10px; margin: 16px 0 0; }.service-key-result div { display: grid; gap: 4px; padding: 9px 10px; border: 1px solid #e7ebf1; background: #fafbfd; }.service-key-result dt { color: #7a8495; font-size: 11px; }.service-key-result dd { margin: 0; overflow-wrap: anywhere; }.service-key-result code { color: #344054; font-size: 12px; }
@media (max-width: 900px) { .impact-details { grid-template-columns: 1fr; }.impact-summary { grid-template-columns: repeat(2, minmax(0, 1fr)); }.impact-summary > div:nth-child(2) { border-right: 0; }.impact-summary > div:nth-child(-n + 2) { border-bottom: 1px solid #e2e8f0; } }
@media (max-width: 680px) { .consumer-governance__header, .section-heading { flex-direction: column; }.consumer-governance__header-actions { width: 100%; }.release-select { flex: 1; width: auto; }.form-grid { grid-template-columns: 1fr; }.blueprint-row > header, .blueprint-version { align-items: flex-start; flex-direction: column; }.blueprint-version > div:first-child { grid-template-columns: 44px 1fr; }.blueprint-version small { grid-column: 1 / -1; }.impact-summary { grid-template-columns: 1fr; }.impact-summary > div { border-right: 0; border-bottom: 1px solid #e2e8f0; }.impact-summary > div:last-child { border-bottom: 0; } }
.consumer-governance .consumer-governance__kicker,
.consumer-governance .release-context,
.consumer-governance .section-heading span,
.consumer-governance .primary-cell code,
.consumer-governance .primary-cell span,
.consumer-governance .form-hint { font-size: 13px; }
.consumer-governance .section-heading strong,
.consumer-governance .primary-cell strong,
.consumer-governance .blueprint-version strong { font-size: 14px; }
</style>
