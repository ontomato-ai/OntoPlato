<script setup>
import { computed, reactive, ref, watch } from 'vue'
import {
  DeleteOutlined,
  EditOutlined,
  PlusOutlined,
  ReloadOutlined,
  SearchOutlined,
} from '@ant-design/icons-vue'
import { Modal, message } from 'ant-design-vue'
import { confirmOntologyDelete } from '@/utils/ontologyDeleteConfirm.js'
import api from '@/api'
import { createOntologyTablePagination } from '../domain/ontologyManagerUi.js'
import WorkbenchAttributeContractForm from '@/views/project-workbench/WorkbenchAttributeContractForm.vue'
import {
  buildAttributeContractPayload,
  clearIncompatibleConstraints,
  hydrateAttributeContractForm,
  incompatibleConstraintFields,
  validateAttributeContractForm,
} from '@/views/project-workbench/attributeContractForm.js'
import {
  filterStructureRows,
  normalizeRelationCardinality,
  normalizeRelationDirection,
  relationCardinalityLabel,
  relationDirectionLabel,
} from '../domain/ontologyStructureFilters.js'
import { t } from '@/i18n'

const props = defineProps({
  projectId: { type: [Number, String], required: true },
  ontologyId: { type: [Number, String], required: true },
  domains: { type: Array, default: () => [] },
  objects: { type: Array, default: () => [] },
  relations: { type: Array, default: () => [] },
  readOnly: { type: Boolean, default: false },
  navigationMode: { type: String, default: 'internal' },
  activeResource: { type: String, default: 'domains' },
})

const emit = defineEmits(['changed', 'update:activeResource'])
const domainPagination = reactive(createOntologyTablePagination(t('条')))
const objectPagination = reactive(createOntologyTablePagination(t('条')))
const attributePagination = reactive(createOntologyTablePagination(t('条')))
const relationPagination = reactive(createOntologyTablePagination(t('条')))
const internalActiveResource = ref('domains')
const selectedResource = computed({
  get: () => props.navigationMode === 'external' ? props.activeResource : internalActiveResource.value,
  set: value => {
    internalActiveResource.value = value
    emit('update:activeResource', value)
  },
})
const modalOpen = ref(false)
const modalKind = ref('domain')
const modalMode = ref('create')
const modalSaving = ref(false)
const originalKey = ref('')
const ruleError = ref('')
const attributeEditorTab = ref('basic')
const draft = reactive({})
const attributeContractForm = reactive(hydrateAttributeContractForm())
const searchTerms = reactive({
  domains: '',
  objects: '',
  attributes: '',
  relations: '',
})
const domainFilter = ref('all')
const objectFilter = ref('all')
const sourceObjectFilter = ref('all')
const targetObjectFilter = ref('all')
const cardinalityFilter = ref('all')
const directionFilter = ref('all')

const resourceRows = computed(() => {
  if (selectedResource.value === 'domains') return props.domains
  if (selectedResource.value === 'objects') return props.objects
  if (selectedResource.value === 'attributes') return attributeRows.value
  return props.relations
})

const attributeRows = computed(() => props.objects.flatMap(object => (
  (Array.isArray(object.attributes) ? object.attributes : []).map(attribute => ({
    ...attribute,
    objectKey: object.key,
    objectName: object.name,
    objectDomainKey: object.domainKey || object.domain_key || '',
  }))
)))

const objectOptions = computed(() => props.objects.map(object => ({
  value: object.key,
  label: object.name || object.key,
})))

const domainOptions = computed(() => props.domains.map(domain => ({
  value: domain.key,
  label: domain.hierarchyPath || domain.name || domain.key,
})))

const searchTerm = computed({
  get: () => searchTerms[selectedResource.value] || '',
  set: value => {
    searchTerms[selectedResource.value] = value || ''
  },
})

const domainScopedObjects = computed(() => filterStructureRows({
  resource: 'objects',
  rows: props.objects,
  domains: props.domains,
  objects: props.objects,
  domainKey: domainFilter.value,
}))

const filterObjectOptions = computed(() => domainScopedObjects.value.map(object => ({
  value: object.key,
  label: object.name || object.key,
})))

const domainScopedRelations = computed(() => filterStructureRows({
  resource: 'relations',
  rows: props.relations,
  domains: props.domains,
  objects: props.objects,
  domainKey: domainFilter.value,
}))

function relationObjectOptions(endpoint) {
  const keyField = endpoint === 'source' ? 'sourceObjectKey' : 'targetObjectKey'
  const keys = new Set(domainScopedRelations.value.map(row => String(row[keyField] || '')).filter(Boolean))
  return props.objects
    .filter(object => keys.has(String(object.key)))
    .map(object => ({ value: object.key, label: object.name || object.key }))
}

const sourceObjectOptions = computed(() => relationObjectOptions('source'))
const targetObjectOptions = computed(() => relationObjectOptions('target'))

const filteredRows = computed(() => filterStructureRows({
  resource: selectedResource.value,
  rows: resourceRows.value,
  domains: props.domains,
  objects: props.objects,
  search: searchTerm.value,
  domainKey: selectedResource.value === 'domains' ? 'all' : domainFilter.value,
  objectKey: objectFilter.value,
  sourceObjectKey: sourceObjectFilter.value,
  targetObjectKey: targetObjectFilter.value,
  cardinality: cardinalityFilter.value,
  direction: directionFilter.value,
}))

const hasActiveFilters = computed(() => Boolean(
  searchTerm.value
  || (selectedResource.value !== 'domains' && domainFilter.value !== 'all')
  || (selectedResource.value === 'attributes' && objectFilter.value !== 'all')
  || (selectedResource.value === 'relations' && (
    sourceObjectFilter.value !== 'all'
    || targetObjectFilter.value !== 'all'
    || cardinalityFilter.value !== 'all'
    || directionFilter.value !== 'all'
  ))
))

watch(domainScopedObjects, rows => {
  if (objectFilter.value === 'all') return
  if (!rows.some(row => String(row.key) === String(objectFilter.value))) objectFilter.value = 'all'
})

watch(sourceObjectOptions, options => {
  if (sourceObjectFilter.value === 'all') return
  if (!options.some(item => String(item.value) === String(sourceObjectFilter.value))) sourceObjectFilter.value = 'all'
})

watch(targetObjectOptions, options => {
  if (targetObjectFilter.value === 'all') return
  if (!options.some(item => String(item.value) === String(targetObjectFilter.value))) targetObjectFilter.value = 'all'
})

watch(
  [searchTerm, domainFilter, objectFilter, sourceObjectFilter, targetObjectFilter, cardinalityFilter, directionFilter, selectedResource],
  () => {
    domainPagination.current = 1
    objectPagination.current = 1
    attributePagination.current = 1
    relationPagination.current = 1
  },
)

const parentDomainOptions = computed(() => props.domains
  .filter(domain => !domain.synthetic && String(domain.key) !== String(originalKey.value))
  .map(domain => ({
    value: domain.id ?? domain.domain_id ?? domain.key,
    label: domain.hierarchyPath || domain.name || domain.key,
  })))

const modalTitle = computed(() => t('{0}{1}', [modalMode.value === 'edit' ? t('编辑') : t('新增'), kindLabel(modalKind.value)]))

function kindLabel(kind) {
  return {
    domain: t('业务域'),
    object: t('对象'),
    attribute: t('属性'),
    relation: t('关系'),
  }[kind] || t('本体资产')
}

function typeLabel(value) {
  return {
    varchar: t('文本'), string: t('文本'), char: t('文本'), text: t('文本'),
    int: t('整数'), integer: t('整数'), bigint: t('整数'),
    float: t('数值'), double: t('数值'), decimal: t('数值'), number: t('数值'),
    boolean: t('是/否'), bool: t('是/否'), date: t('日期'), datetime: t('日期时间'),
    timestamp: t('日期时间'), json: t('结构化内容'),
  }[String(value || '').toLowerCase()] || value || t('未定义')
}

function cardinalityLabel(row = {}) {
  return relationCardinalityLabel(
    row.cardinality,
    row.relation_cardinality,
    row.relation_type,
    row.relationship_rule?.cardinality,
    row.raw?.cardinality,
  )
}

function directionLabel(row = {}) {
  return relationDirectionLabel(
    row.direction,
    row.relation_direction,
    row.relationship_direction,
    row.relationship_rule?.direction,
    row.raw?.direction,
  )
}

function filteredCount(total, unit) {
  const visible = filteredRows.value.length
  return visible === total ? `${total} ${unit}` : t('筛选出 {0} / {1} {2}', [visible, total, unit])
}

function resetFilters() {
  searchTerms[selectedResource.value] = ''
  domainFilter.value = 'all'
  objectFilter.value = 'all'
  sourceObjectFilter.value = 'all'
  targetObjectFilter.value = 'all'
  cardinalityFilter.value = 'all'
  directionFilter.value = 'all'
}

function blankDraft(kind, row = {}) {
  if (kind === 'domain') return {
    domain_key: row.domain_key || row.key || '',
    name: row.name || row.name_zh || '',
    parent_domain_id: row.parent_domain_id ?? row.parentDomainId ?? null,
    color: row.color || '#396cd8',
    description: row.description || '',
  }
  if (kind === 'object') return {
    class_name: row.key || row.entity_key || '',
    class_alias: row.name || row.name_zh || '',
    domain: row.domainKey || row.domain_key || '',
    source_table: row.source_table || row.sourceTable || '',
    description: row.description || '',
  }
  if (kind === 'attribute') return {
    object_key: row.objectKey || '',
    name: row.key || row.attribute_key || '',
    alias: row.name || row.name_zh || '',
    type: row.dataType || row.data_type || 'string',
    nullable: row.nullable !== false,
    enabled: row.enabled !== false,
    description: row.description || '',
  }
  return {
    edge_name: row.key || row.relationship_key || '',
    edge_alias: row.name || row.edge_alias || '',
    from_class: row.sourceObjectKey || row.from_class || '',
    to_class: row.targetObjectKey || row.to_class || '',
    cardinality: normalizeRelationCardinality(
      row.cardinality,
      row.relation_cardinality,
      row.relation_type,
      row.relationship_rule?.cardinality,
      row.raw?.cardinality,
    ) || (modalMode.value === 'create' ? 'many_to_one' : undefined),
    direction: normalizeRelationDirection(
      row.direction,
      row.relation_direction,
      row.relationship_direction,
      row.relationship_rule?.direction,
      row.raw?.direction,
    ) || (modalMode.value === 'create' ? 'forward' : undefined),
    relationship_rule_text: JSON.stringify(row.relationship_rule || {}, null, 2),
    description: row.description || '',
  }
}

function resetDraft(kind, row = {}) {
  Object.keys(draft).forEach(key => delete draft[key])
  Object.assign(draft, blankDraft(kind, row))
  if (kind === 'attribute') {
    Object.assign(attributeContractForm, hydrateAttributeContractForm(row))
    attributeEditorTab.value = 'basic'
  }
  ruleError.value = ''
}

function updateAttributeContract(value = {}) {
  Object.assign(attributeContractForm, value)
  draft.nullable = Boolean(value.allowNull)
}

function handleAttributeTypeChange(payload = {}) {
  const nextType = String(payload.toType || '').trim()
  if (!nextType || nextType === draft.type) return
  const applyTypeChange = () => {
    draft.type = nextType
    Object.assign(attributeContractForm, clearIncompatibleConstraints(attributeContractForm, nextType))
  }
  if (!payload.incompatibleFields?.length) {
    applyTypeChange()
    return
  }
  Modal.confirm({
    title: t('调整属性类型'),
    content: t('切换类型会清除 {0} 等不兼容设置，是否继续？', [payload.incompatibleFields.join('、')]),
    okText: t('继续切换'),
    cancelText: t('保留原类型'),
    onOk: applyTypeChange,
  })
}

function selectAttributeType(nextType) {
  handleAttributeTypeChange({
    toType: nextType,
    incompatibleFields: incompatibleConstraintFields(
      attributeContractForm,
      draft.type,
      nextType,
    ),
  })
}

function openCreate(kind) {
  if (props.readOnly) return
  modalKind.value = kind
  modalMode.value = 'create'
  originalKey.value = ''
  resetDraft(kind)
  modalOpen.value = true
}

function openEdit(kind, row) {
  if (props.readOnly) return
  modalKind.value = kind
  modalMode.value = 'edit'
  originalKey.value = String(kind === 'domain'
    ? row.domain_key || row.key
    : kind === 'object'
      ? row.key || row.entity_key
      : kind === 'attribute'
        ? row.key || row.attribute_key
        : row.key || row.relationship_key || '')
  resetDraft(kind, row)
  modalOpen.value = true
}

function parseRelationshipRule() {
  const text = String(draft.relationship_rule_text || '').trim()
  if (!text) return {}
  try {
    const value = JSON.parse(text)
    if (!value || typeof value !== 'object' || Array.isArray(value)) throw new Error(t('关系规则必须是 JSON 对象'))
    ruleError.value = ''
    return value
  } catch (error) {
    ruleError.value = error?.message || t('关系规则 JSON 格式不正确')
    return null
  }
}

function requiredFieldsValid() {
  const required = modalKind.value === 'domain'
    ? ['domain_key', 'name']
    : modalKind.value === 'object'
      ? ['class_name', 'class_alias']
      : modalKind.value === 'attribute'
        ? ['object_key', 'name', 'alias']
        : ['edge_name', 'edge_alias', 'from_class', 'to_class']
  if (required.some(key => !String(draft[key] || '').trim())) {
    message.warning(t('请填写所有必填项'))
    return false
  }
  return true
}

function relationPayload() {
  const relationshipRule = parseRelationshipRule()
  if (!relationshipRule) return null
  return {
    edge_name: String(draft.edge_name).trim(),
    edge_alias: String(draft.edge_alias).trim(),
    from_class: String(draft.from_class).trim(),
    to_class: String(draft.to_class).trim(),
    cardinality: draft.cardinality || null,
    direction: draft.direction || 'forward',
    relationship_rule: relationshipRule,
    description: String(draft.description || '').trim(),
  }
}

async function submit() {
  if (props.readOnly || !requiredFieldsValid()) return
  const kind = modalKind.value
  const projectId = props.projectId
  const ontologyId = props.ontologyId
  let payload
  if (kind === 'relation') {
    payload = relationPayload()
    if (!payload) return
  } else if (kind === 'domain') {
    payload = {
      domain_key: String(draft.domain_key).trim(),
      name: String(draft.name).trim(),
      parent_domain_id: draft.parent_domain_id || null,
      color: draft.color || '#396cd8',
      description: String(draft.description || '').trim(),
    }
  } else if (kind === 'object') {
    payload = {
      class_name: String(draft.class_name).trim(),
      class_alias: String(draft.class_alias).trim(),
      domain: draft.domain || null,
      source_table: String(draft.source_table || '').trim() || null,
      description: String(draft.description || '').trim(),
    }
  } else {
    const contractErrors = validateAttributeContractForm(attributeContractForm, draft.type)
    if (contractErrors.length) {
      message.error(contractErrors.join('；'))
      attributeEditorTab.value = 'contract'
      return
    }
    const contractPayload = buildAttributeContractPayload(attributeContractForm, draft.type)
    payload = {
      name: String(draft.name).trim(),
      alias: String(draft.alias).trim(),
      type: draft.type || 'string',
      nullable: contractPayload.nullable,
      required: contractPayload.required,
      constraint_spec: contractPayload.constraint_spec,
      generation_spec: contractPayload.generation_spec,
      enabled: Boolean(draft.enabled),
      description: String(draft.description || '').trim(),
    }
  }

  modalSaving.value = true
  try {
    if (kind === 'domain') {
      if (modalMode.value === 'edit') await api.ontology.updateDomain(projectId, ontologyId, originalKey.value, payload)
      else await api.ontology.createDomain(projectId, ontologyId, payload)
    } else if (kind === 'object') {
      if (modalMode.value === 'edit') await api.ontology.updateClass(projectId, ontologyId, originalKey.value, {
        class_alias: payload.class_alias,
        domain: payload.domain,
        source_table: payload.source_table,
        description: payload.description,
      })
      else await api.ontology.createClass(projectId, ontologyId, payload)
    } else if (kind === 'attribute') {
      if (modalMode.value === 'edit') await api.ontology.updateAttribute(projectId, ontologyId, draft.object_key, originalKey.value, payload)
      else await api.ontology.createAttribute(projectId, ontologyId, draft.object_key, payload)
    } else if (modalMode.value === 'edit') {
      await api.ontology.updateRelation(projectId, ontologyId, originalKey.value, payload)
    } else {
      await api.ontology.createRelation(projectId, ontologyId, payload)
    }
    modalOpen.value = false
    message.success(t('{0}已保存', [kindLabel(kind)]))
    emit('changed', { kind, mode: modalMode.value, key: originalKey.value || payload.domain_key || payload.class_name || payload.name || payload.edge_name })
  } catch (error) {
    if (error?.code === 'identity_edit_cancelled') return
    message.error(error?.response?.data?.detail || error?.message || t('{0}保存失败', [kindLabel(kind)]))
  } finally {
    modalSaving.value = false
  }
}

function confirmDelete(kind, row) {
  if (props.readOnly) return
  const key = kind === 'domain'
    ? row.domain_key || row.key
    : kind === 'object'
      ? row.key || row.entity_key
      : kind === 'attribute'
        ? row.key || row.attribute_key
        : row.key || row.relationship_key
  const objectKey = kind === 'attribute' ? row.objectKey : null
  // 结构治理页的删除同样是真删：按种类给出影响清单（关系/对象/属性/域与图谱、工作台共用一份文案源）
  confirmOntologyDelete({
    kind: kind === 'relation' ? 'relationship' : kind,
    subject: `${kindLabel(kind)}「${row.name || row.name_zh || key}」`,
    title: t('删除{0}（真删）', [kindLabel(kind)]),
    onOk: async () => {
      try {
        if (kind === 'domain') await api.ontology.deleteDomain(props.projectId, props.ontologyId, key)
        else if (kind === 'object') await api.ontology.deleteClass(props.projectId, props.ontologyId, key)
        else if (kind === 'attribute') await api.ontology.deleteAttribute(props.projectId, props.ontologyId, objectKey, key)
        else await api.ontology.deleteRelation(props.projectId, props.ontologyId, key)
        message.success(t('{0}已删除', [kindLabel(kind)]))
        emit('changed', { kind, mode: 'delete', key })
      } catch (error) {
        message.error(error?.response?.data?.detail || error?.message || t('{0}删除失败', [kindLabel(kind)]))
        throw error
      }
    },
  })
}

function domainName(domainKey) {
  return props.domains.find(item => String(item.key) === String(domainKey))?.name || domainKey || t('未分域')
}
</script>

<template>
  <section class="structure-governance" :aria-label="$t('本体结构治理')">
    <header class="structure-governance__header">
      <div>
        <span class="structure-kicker">{{ $t('语义资产控制面') }}</span>
        <h2>{{ $t('本体结构治理') }}</h2>
        <p>{{ $t('维护业务域、对象、属性和关系的正式定义；本体工作台仍负责依据驱动建模与映射。') }}</p>
      </div>
      <div class="structure-actions">
        <a-button type="text" :aria-label="$t('刷新本体结构')" @click="emit('changed', { kind: 'refresh' })"><ReloadOutlined /></a-button>
        <a-button v-if="!readOnly" type="primary" @click="openCreate(selectedResource === 'objects' ? 'object' : selectedResource === 'attributes' ? 'attribute' : selectedResource === 'relations' ? 'relation' : 'domain')"><PlusOutlined />{{ $t('新增\u007b0\u007d', [kindLabel(selectedResource === 'objects' ? 'object' : selectedResource === 'attributes' ? 'attribute' : selectedResource === 'relations' ? 'relation' : 'domain')]) }}</a-button>
      </div>
    </header>

    <a-alert v-if="readOnly" type="info" show-icon :message="$t('当前上下文只读')" :description="$t('已发布版本只能查看；请在草稿工作副本中提交结构变更。')" />

    <a-tabs
      v-model:active-key="selectedResource"
      class="structure-tabs"
      :class="{ 'structure-tabs--external': navigationMode === 'external' }"
    >
      <a-tab-pane key="domains" :tab="$t('业务域')">
        <div class="resource-heading"><div><strong>{{ $t('业务域') }}</strong><span>{{ $t('\u007b0\u007d，支持层级关系', [filteredCount(domains.length, $t('个域'))]) }}</span></div></div>
        <div class="structure-filters structure-filters--domains">
          <a-input v-model:value="searchTerm" allow-clear size="small" :placeholder="$t('搜索业务域')">
            <template #prefix><SearchOutlined /></template>
          </a-input>
          <a-button v-if="hasActiveFilters" type="text" size="small" @click="resetFilters">{{ $t('重置') }}</a-button>
        </div>
        <a-table v-if="filteredRows.length" :data-source="filteredRows" :pagination="domainPagination" size="small" row-key="key" :scroll="{ x: 760 }">
          <a-table-column :title="$t('业务域')" key="name" :width="240"><template #default="{ record }"><div class="row-primary"><strong>{{ record.name }}</strong></div></template></a-table-column>
          <a-table-column :title="$t('层级')" key="hierarchy"><template #default="{ record }">{{ record.hierarchyPath || record.name }}</template></a-table-column>
          <a-table-column :title="$t('对象')" data-index="objectCount" :width="90" />
          <a-table-column :title="$t('关系')" data-index="relationCount" :width="90" />
          <a-table-column :title="$t('操作')" key="actions" :width="100"><template #default="{ record }"><a-button v-if="!readOnly && !record.synthetic" type="link" size="small" :aria-label="$t('编辑业务域')" @click="openEdit('domain', record)"><EditOutlined /></a-button><a-button v-if="!readOnly && !record.synthetic" type="link" danger size="small" :aria-label="$t('删除业务域')" @click="confirmDelete('domain', record)"><DeleteOutlined /></a-button></template></a-table-column>
        </a-table>
        <a-empty v-else :image="false" :description="hasActiveFilters ? $t('没有符合筛选条件的业务域') : $t('尚未定义业务域')" />
      </a-tab-pane>

      <a-tab-pane key="objects" :tab="$t('对象')">
        <div class="resource-heading"><div><strong>{{ $t('本体对象') }}</strong><span>{{ filteredCount(objects.length, $t('个对象')) }}</span></div></div>
        <div class="structure-filters structure-filters--objects">
          <a-input v-model:value="searchTerm" allow-clear size="small" :placeholder="$t('搜索对象')">
            <template #prefix><SearchOutlined /></template>
          </a-input>
          <a-select v-model:value="domainFilter" size="small" show-search option-filter-prop="children" :aria-label="$t('按业务域筛选对象')">
            <a-select-option value="all">{{ $t('全部业务域') }}</a-select-option>
            <a-select-option v-for="item in domainOptions" :key="item.value" :value="item.value">{{ item.label }}</a-select-option>
          </a-select>
          <a-button v-if="hasActiveFilters" type="text" size="small" @click="resetFilters">{{ $t('重置') }}</a-button>
        </div>
        <a-table v-if="filteredRows.length" :data-source="filteredRows" :pagination="objectPagination" size="small" row-key="key" :scroll="{ x: 760 }">
          <a-table-column :title="$t('对象')" key="name" :width="240"><template #default="{ record }"><div class="row-primary"><strong>{{ record.name }}</strong></div></template></a-table-column>
          <a-table-column :title="$t('业务域')" key="domain"><template #default="{ record }">{{ domainName(record.domainKey) }}</template></a-table-column>
          <a-table-column :title="$t('属性')" data-index="attributeCount" :width="90" />
          <a-table-column :title="$t('关系')" data-index="relationCount" :width="90" />
          <a-table-column :title="$t('操作')" key="actions" :width="100"><template #default="{ record }"><a-button v-if="!readOnly" type="link" size="small" :aria-label="$t('编辑对象')" @click="openEdit('object', record)"><EditOutlined /></a-button><a-button v-if="!readOnly" type="link" danger size="small" :aria-label="$t('删除对象')" @click="confirmDelete('object', record)"><DeleteOutlined /></a-button></template></a-table-column>
        </a-table>
        <a-empty v-else :image="false" :description="hasActiveFilters ? $t('没有符合筛选条件的对象') : $t('尚未定义对象')" />
      </a-tab-pane>

      <a-tab-pane key="attributes" :tab="$t('属性')">
        <div class="resource-heading"><div><strong>{{ $t('属性定义') }}</strong><span>{{ filteredCount(attributeRows.length, $t('个属性')) }}</span></div></div>
        <div class="structure-filters structure-filters--attributes">
          <a-input v-model:value="searchTerm" allow-clear size="small" :placeholder="$t('搜索属性')">
            <template #prefix><SearchOutlined /></template>
          </a-input>
          <a-select v-model:value="domainFilter" size="small" show-search option-filter-prop="children" :aria-label="$t('按业务域筛选属性')">
            <a-select-option value="all">{{ $t('全部业务域') }}</a-select-option>
            <a-select-option v-for="item in domainOptions" :key="item.value" :value="item.value">{{ item.label }}</a-select-option>
          </a-select>
          <a-select v-model:value="objectFilter" size="small" show-search option-filter-prop="children" :aria-label="$t('按所属对象筛选属性')">
            <a-select-option value="all">{{ $t('全部对象') }}</a-select-option>
            <a-select-option v-for="item in filterObjectOptions" :key="item.value" :value="item.value">{{ item.label }}</a-select-option>
          </a-select>
          <a-button v-if="hasActiveFilters" type="text" size="small" @click="resetFilters">{{ $t('重置') }}</a-button>
        </div>
        <a-table v-if="filteredRows.length" :data-source="filteredRows" :pagination="attributePagination" size="small" row-key="key" :scroll="{ x: 820 }">
          <a-table-column :title="$t('属性')" key="name" :width="220"><template #default="{ record }"><div class="row-primary"><strong>{{ record.name }}</strong></div></template></a-table-column>
          <a-table-column :title="$t('所属对象')" key="object"><template #default="{ record }">{{ record.objectName }}</template></a-table-column>
          <a-table-column :title="$t('类型')" key="dataType" :width="110"><template #default="{ record }">{{ typeLabel(record.dataType) }}</template></a-table-column>
          <a-table-column :title="$t('状态')" key="status" :width="110"><template #default="{ record }"><a-tag :color="record.enabled === false ? 'default' : 'green'">{{ record.enabled === false ? $t('停用') : $t('启用') }}</a-tag></template></a-table-column>
          <a-table-column :title="$t('操作')" key="actions" :width="100"><template #default="{ record }"><a-button v-if="!readOnly" type="link" size="small" :aria-label="$t('编辑属性')" @click="openEdit('attribute', record)"><EditOutlined /></a-button><a-button v-if="!readOnly" type="link" danger size="small" :aria-label="$t('删除属性')" @click="confirmDelete('attribute', record)"><DeleteOutlined /></a-button></template></a-table-column>
        </a-table>
        <a-empty v-else :image="false" :description="hasActiveFilters ? $t('没有符合筛选条件的属性') : $t('尚未定义属性')" />
      </a-tab-pane>

      <a-tab-pane key="relations" :tab="$t('关系')">
        <div class="resource-heading"><div><strong>{{ $t('关系定义') }}</strong><span>{{ filteredCount(relations.length, $t('条关系')) }}</span></div></div>
        <div class="structure-filters structure-filters--relations">
          <a-input v-model:value="searchTerm" allow-clear size="small" :placeholder="$t('搜索关系')">
            <template #prefix><SearchOutlined /></template>
          </a-input>
          <a-select v-model:value="domainFilter" size="small" show-search option-filter-prop="children" :aria-label="$t('按业务域筛选关系')">
            <a-select-option value="all">{{ $t('全部业务域') }}</a-select-option>
            <a-select-option v-for="item in domainOptions" :key="item.value" :value="item.value">{{ item.label }}</a-select-option>
          </a-select>
          <a-select v-model:value="sourceObjectFilter" size="small" show-search option-filter-prop="children" :aria-label="$t('按起点对象筛选关系')">
            <a-select-option value="all">{{ $t('全部起点') }}</a-select-option>
            <a-select-option v-for="item in sourceObjectOptions" :key="item.value" :value="item.value">{{ item.label }}</a-select-option>
          </a-select>
          <a-select v-model:value="targetObjectFilter" size="small" show-search option-filter-prop="children" :aria-label="$t('按终点对象筛选关系')">
            <a-select-option value="all">{{ $t('全部终点') }}</a-select-option>
            <a-select-option v-for="item in targetObjectOptions" :key="item.value" :value="item.value">{{ item.label }}</a-select-option>
          </a-select>
          <a-select v-model:value="cardinalityFilter" size="small" :aria-label="$t('按基数筛选关系')">
            <a-select-option value="all">{{ $t('全部基数') }}</a-select-option>
            <a-select-option value="one_to_one">{{ $t('一对一') }}</a-select-option>
            <a-select-option value="one_to_many">{{ $t('一对多') }}</a-select-option>
            <a-select-option value="many_to_one">{{ $t('多对一') }}</a-select-option>
            <a-select-option value="many_to_many">{{ $t('多对多') }}</a-select-option>
            <a-select-option value="missing">{{ $t('待补充') }}</a-select-option>
          </a-select>
          <a-select v-model:value="directionFilter" size="small" :aria-label="$t('按方向筛选关系')">
            <a-select-option value="all">{{ $t('全部方向') }}</a-select-option>
            <a-select-option value="forward">{{ $t('正向') }}</a-select-option>
            <a-select-option value="reverse">{{ $t('反向') }}</a-select-option>
            <a-select-option value="bidirectional">{{ $t('双向') }}</a-select-option>
            <a-select-option value="missing">{{ $t('待补充') }}</a-select-option>
          </a-select>
          <a-button v-if="hasActiveFilters" type="text" size="small" @click="resetFilters">{{ $t('重置') }}</a-button>
        </div>
        <a-table v-if="filteredRows.length" :data-source="filteredRows" :pagination="relationPagination" size="small" row-key="key" :scroll="{ x: 900 }">
          <a-table-column :title="$t('关系')" key="name" :width="230"><template #default="{ record }"><div class="row-primary"><strong>{{ record.name }}</strong></div></template></a-table-column>
          <a-table-column :title="$t('端点')" key="endpoints"><template #default="{ record }">{{ record.sourceObjectName || record.sourceObjectKey }} → {{ record.targetObjectName || record.targetObjectKey }}</template></a-table-column>
          <a-table-column :title="$t('基数')" key="cardinality" :width="110"><template #default="{ record }">{{ cardinalityLabel(record) }}</template></a-table-column>
          <a-table-column :title="$t('方向')" key="direction" :width="110"><template #default="{ record }">{{ directionLabel(record) }}</template></a-table-column>
          <a-table-column :title="$t('操作')" key="actions" :width="100"><template #default="{ record }"><a-button v-if="!readOnly" type="link" size="small" :aria-label="$t('编辑关系')" @click="openEdit('relation', record)"><EditOutlined /></a-button><a-button v-if="!readOnly" type="link" danger size="small" :aria-label="$t('删除关系')" @click="confirmDelete('relation', record)"><DeleteOutlined /></a-button></template></a-table-column>
        </a-table>
        <a-empty v-else :image="false" :description="hasActiveFilters ? $t('没有符合筛选条件的关系') : $t('尚未定义关系')" />
      </a-tab-pane>
    </a-tabs>

    <a-modal v-model:open="modalOpen" :title="modalTitle" :confirm-loading="modalSaving" :ok-text="$t('保存')" :cancel-text="$t('取消')" width="760px" @ok="submit">
      <a-form layout="vertical" class="structure-form">
        <template v-if="modalKind === 'domain'">
          <div class="form-grid"><a-form-item :label="$t('技术标识')" required><a-input v-model:value="draft.domain_key" :disabled="modalMode === 'edit'" :placeholder="$t('例如 order_fulfillment')" /><span v-if="modalMode === 'edit'" class="form-hint">{{ $t('技术标识在编辑时保持稳定') }}</span></a-form-item><a-form-item :label="$t('显示名称')" required><a-input v-model:value="draft.name" /></a-form-item></div>
          <div class="form-grid"><a-form-item :label="$t('父业务域')"><a-select v-model:value="draft.parent_domain_id" allow-clear style="width: 100%"><a-select-option v-for="item in parentDomainOptions" :key="item.value" :value="item.value">{{ item.label }}</a-select-option></a-select></a-form-item><a-form-item :label="$t('颜色')"><a-input v-model:value="draft.color" /></a-form-item></div>
          <a-form-item :label="$t('业务说明')"><a-textarea v-model:value="draft.description" :rows="3" /></a-form-item>
        </template>
        <template v-else-if="modalKind === 'object'">
          <div class="form-grid"><a-form-item :label="$t('技术标识')" required><a-input v-model:value="draft.class_name" :disabled="modalMode === 'edit'" :placeholder="$t('例如 PurchaseOrder')" /><span v-if="modalMode === 'edit'" class="form-hint">{{ $t('技术标识在编辑时保持稳定') }}</span></a-form-item><a-form-item :label="$t('显示名称')" required><a-input v-model:value="draft.class_alias" /></a-form-item></div>
          <div class="form-grid"><a-form-item :label="$t('业务域')"><a-select v-model:value="draft.domain" allow-clear style="width: 100%"><a-select-option v-for="item in domains" :key="item.key" :value="item.key">{{ item.hierarchyPath || item.name }}</a-select-option></a-select></a-form-item><a-form-item :label="$t('主源表')"><a-input v-model:value="draft.source_table" /></a-form-item></div>
          <a-form-item :label="$t('对象说明')"><a-textarea v-model:value="draft.description" :rows="3" /></a-form-item>
        </template>
        <template v-else-if="modalKind === 'attribute'">
          <a-tabs v-model:active-key="attributeEditorTab" class="manager-attribute-tabs">
            <a-tab-pane key="basic" :tab="$t('基本信息')">
              <div class="form-grid"><a-form-item :label="$t('所属对象')" required><a-select v-model:value="draft.object_key" :disabled="modalMode === 'edit'" style="width: 100%"><a-select-option v-for="item in objectOptions" :key="item.value" :value="item.value">{{ item.label }}</a-select-option></a-select></a-form-item><a-form-item :label="$t('技术标识')" required><a-input v-model:value="draft.name" :disabled="modalMode === 'edit'" /><span v-if="modalMode === 'edit'" class="form-hint">{{ $t('技术标识在编辑时保持稳定') }}</span></a-form-item></div>
              <div class="form-grid"><a-form-item :label="$t('显示名称')" required><a-input v-model:value="draft.alias" /></a-form-item><a-form-item :label="$t('数据类型')"><a-select :value="draft.type" style="width: 100%" @change="selectAttributeType"><a-select-option v-for="item in ['string', 'int', 'float', 'boolean', 'date', 'datetime', 'json']" :key="item" :value="item">{{ item }}</a-select-option></a-select></a-form-item></div>
              <div class="form-grid"><a-form-item :label="$t('允许为空')"><a-switch :checked="attributeContractForm.allowNull" @change="updateAttributeContract({ ...attributeContractForm, allowNull: $event, nullRate: $event ? attributeContractForm.nullRate : 0 })" /></a-form-item><a-form-item :label="$t('对外启用')"><a-switch v-model:checked="draft.enabled" /></a-form-item></div>
              <a-form-item :label="$t('属性说明')"><a-textarea v-model:value="draft.description" :rows="3" /></a-form-item>
            </a-tab-pane>
            <a-tab-pane key="contract" :tab="$t('约束与生成')">
              <WorkbenchAttributeContractForm
                :model-value="attributeContractForm"
                :data-type="draft.type"
                :show-ai-suggestion="false"
                @update:model-value="updateAttributeContract"
                @request-type-change="handleAttributeTypeChange"
              />
            </a-tab-pane>
          </a-tabs>
        </template>
        <template v-else>
          <div class="form-grid"><a-form-item :label="$t('技术标识')" required><a-input v-model:value="draft.edge_name" :disabled="modalMode === 'edit'" /><span v-if="modalMode === 'edit'" class="form-hint">{{ $t('关系技术标识保持稳定，显示名称可调整') }}</span></a-form-item><a-form-item :label="$t('显示名称')" required><a-input v-model:value="draft.edge_alias" /></a-form-item></div>
          <div class="form-grid"><a-form-item :label="$t('起点对象')" required><a-select v-model:value="draft.from_class" style="width: 100%"><a-select-option v-for="item in objectOptions" :key="item.value" :value="item.value">{{ item.label }}</a-select-option></a-select></a-form-item><a-form-item :label="$t('终点对象')" required><a-select v-model:value="draft.to_class" style="width: 100%"><a-select-option v-for="item in objectOptions" :key="item.value" :value="item.value">{{ item.label }}</a-select-option></a-select></a-form-item></div>
          <div class="form-grid"><a-form-item :label="$t('基数')"><a-select v-model:value="draft.cardinality" style="width: 100%"><a-select-option value="one_to_one">{{ $t('一对一') }}</a-select-option><a-select-option value="one_to_many">{{ $t('一对多') }}</a-select-option><a-select-option value="many_to_one">{{ $t('多对一') }}</a-select-option><a-select-option value="many_to_many">{{ $t('多对多') }}</a-select-option></a-select></a-form-item><a-form-item :label="$t('方向')"><a-select v-model:value="draft.direction" style="width: 100%"><a-select-option value="forward">{{ $t('正向') }}</a-select-option><a-select-option value="reverse">{{ $t('反向') }}</a-select-option><a-select-option value="bidirectional">{{ $t('双向') }}</a-select-option></a-select></a-form-item></div>
          <a-form-item :label="$t('关系规则')"><a-textarea v-model:value="draft.relationship_rule_text" :rows="5" /><span v-if="ruleError" class="form-error">{{ ruleError }}</span><span class="form-hint">{{ $t('使用 JSON 描述连接字段、关系数据来源表或执行规则') }}</span></a-form-item>
          <a-form-item :label="$t('关系说明')"><a-textarea v-model:value="draft.description" :rows="3" /></a-form-item>
        </template>
      </a-form>
    </a-modal>
  </section>
</template>

<style scoped>
.structure-governance { min-width: 0; padding: 18px 0 4px; color: #344054; font-size: 14px; }
.structure-governance__header { display: flex; align-items: flex-start; justify-content: space-between; gap: 18px; margin-bottom: 15px; }
.structure-governance__header > div:first-child { display: grid; gap: 4px; min-width: 0; }
.structure-kicker { color: #718096; font-size: 11px; }
.structure-governance h2 { margin: 0; color: #22304b; font-size: 18px; }
.structure-governance p { margin: 2px 0 0; color: #667085; font-size: 12px; line-height: 1.6; }
.structure-actions { display: inline-flex; align-items: center; gap: 8px; }
.structure-tabs { min-width: 0; }
.structure-tabs--external :deep(> .ant-tabs-nav) { display: none; }
.structure-filters { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; margin: 0 0 12px; padding: 9px 10px; border: 1px solid #e7ebf2; border-radius: 7px; background: #f8fafc; }
.structure-filters .ant-input-affix-wrapper { width: 220px; }
.structure-filters .ant-select { min-width: 132px; }
.structure-filters--relations .ant-input-affix-wrapper { width: 190px; }
.structure-filters :deep(.ant-input), .structure-filters :deep(.ant-select-selection-item), .structure-filters :deep(.ant-select-selection-placeholder) { font-size: 13px; }
.structure-filters :deep(.anticon) { color: #98a2b3; }
.resource-heading { display: flex; align-items: center; justify-content: space-between; margin: 3px 0 12px; }
.resource-heading > div { display: grid; gap: 3px; }
.resource-heading strong { color: #344054; font-size: 13px; }
.resource-heading span { color: #7a8495; font-size: 11px; }
.row-primary { display: grid; gap: 2px; min-width: 0; }
.row-primary strong { overflow: hidden; color: #344054; font-size: 12px; text-overflow: ellipsis; white-space: nowrap; }
.row-primary code, .ant-table code { color: #8a95a6; font-size: 10px; }
.structure-form { padding-top: 4px; }
.manager-attribute-tabs :deep(.ant-tabs-nav) { margin-bottom: 14px; }
.manager-attribute-tabs :deep(.ant-tabs-tab) { padding: 7px 4px; color: #667085; font-size: 13px; }
.manager-attribute-tabs :deep(.ant-tabs-tab-active) { color: #1d4ed8; font-weight: 600; }
.form-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 0 14px; }
.form-hint, .form-error { display: block; margin-top: 4px; color: #7a8495; font-size: 11px; line-height: 1.45; }
.form-error { color: #d92d20; }
.structure-governance .structure-kicker,
.structure-governance .resource-heading span,
.structure-governance .row-primary code,
.structure-governance .ant-table code,
.structure-governance .form-hint,
.structure-governance .form-error { font-size: 12px; }
.structure-governance .resource-heading strong,
.structure-governance .row-primary strong { font-size: 14px; }
@media (max-width: 720px) { .structure-governance__header { flex-direction: column; }.structure-actions { align-self: flex-end; }.form-grid { grid-template-columns: 1fr; }.structure-filters > * { flex: 1 1 145px; }.structure-filters .ant-input-affix-wrapper, .structure-filters--relations .ant-input-affix-wrapper { width: auto; } }
</style>
