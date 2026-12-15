<script setup>
import { computed, ref } from 'vue'
import { message, Modal } from 'ant-design-vue'
import api from '@/api'
import WorkbenchAttributeEditModal from '../WorkbenchAttributeEditModal.vue'
import { buildWorkbenchAttributePayload, clearIncompatibleConstraints, hydrateAttributeContractForm, validateAttributeContractForm } from '../attributeContractForm.js'

const props = defineProps({
  projectId: Number,
  ontologyId: Number,
  tables: { type: Array, default: () => [] },
  definitions: { type: Array, default: () => [] },
})
const emit = defineEmits(['changed', 'open-object-editor'])
const target = ref(null)
const form = ref({})
const contract = ref({})
const saving = ref(false)
const mappingRetry = ref(false)
const sourceTables = computed(() => props.tables.map(table => ({
  ...table,
  tableAlias: table.alias,
  fields: table.fields.map(field => ({ ...field, fieldName: field.name })),
})))
const attributeMappings = computed(() => props.definitions.filter(definition => {
  const destination = definition.target || {}
  return (destination.class_name || destination.entity_key) === target.value?.className
    && (destination.attribute_name || destination.attribute_key || destination.attr_key) === target.value?.name
}))

function open(object, attribute, raw = {}) {
  const name = attribute?.name || ''
  target.value = {
    className: object.className,
    objectName: object.className,
    objectLabel: object.alias || object.className,
    payload: raw,
    name,
    attributeName: name,
    title: attribute?.alias || name,
    systemIdentity: Boolean(attribute?.systemGeneratedIdentity),
  }
  mappingRetry.value = false
  form.value = {
    name,
    alias: attribute?.alias || '',
    type: attribute?.type || 'string',
    is_pk: Boolean(attribute?.isPrimaryKey),
    is_nullable: attribute?.nullable ?? true,
    description: attribute?.description || '',
    enabled: raw.enabled !== false,
  }
  contract.value = hydrateAttributeContractForm({ ...raw, nullable: form.value.is_nullable })
}

function close() {
  if (!saving.value) target.value = null
}

function changeType({ toType, incompatibleFields } = {}) {
  if (!toType || toType === form.value.type) return
  const apply = () => {
    form.value.type = toType
    contract.value = clearIncompatibleConstraints(contract.value, toType)
  }
  if (!incompatibleFields?.length) return apply()
  Modal.confirm({
    title: '调整属性类型',
    content: `切换类型会清除以下不兼容约束：${incompatibleFields.join('、')}`,
    okText: '继续切换',
    cancelText: '保留原类型',
    onOk: apply,
  })
}

function errorText(error) {
  const detail = error?.response?.data?.detail
  return detail?.message || (typeof detail === 'string' ? detail : error?.message) || '请稍后重试'
}

async function save({ fieldMappingDefinitions = [] } = {}) {
  if (saving.value || !target.value || target.value.systemIdentity) return
  const errors = validateAttributeContractForm(contract.value, form.value.type)
  if (errors.length) return message.error(errors.join('；'))
  const { className, name } = target.value
  const payload = buildWorkbenchAttributePayload(form.value, contract.value)
  const { projectId, ontologyId } = props
  saving.value = true
  let attributeWritten = mappingRetry.value
  try {
    const response = await (name
      ? api.ontology.updateAttribute(projectId, ontologyId, className, name, payload)
      : api.ontology.createAttribute(projectId, ontologyId, className, payload))
    attributeWritten = true
    const saved = response?.data || response || {}
    const savedName = saved.attr_key || saved.attribute_key || name || payload.name.trim()
    if (fieldMappingDefinitions.length) {
      try {
        await api.ontology.saveMappingDefinitions(projectId, ontologyId, { mapping_definitions: fieldMappingDefinitions })
      } catch (error) {
        mappingRetry.value = true
        target.value = { ...target.value, name: savedName, attributeName: savedName, title: payload.alias || savedName }
        emit('changed')
        throw error
      }
    }
    const invalidated = Number(saved.invalidated_rule_versions || 0)
    if (invalidated) message.warning(`属性已保存，${invalidated} 条映射规则需要在治理待办中更新`)
    else message.success('属性已保存')
    target.value = null
    emit('changed')
  } catch (error) {
    message.error(`${attributeWritten ? '属性已写入，请检查未完成的修改' : '属性保存失败'}：${errorText(error)}`)
  } finally {
    saving.value = false
  }
}

defineExpose({ open })
</script>

<template>
  <WorkbenchAttributeEditModal
    v-if="target"
    :open="true"
    :selected-node="target"
    :is-creating="!target.name"
    :system-generated-identity="target.systemIdentity"
    :attribute-form="form"
    :attribute-contract-form="contract"
    :project-id="projectId"
    :ontology-id="ontologyId"
    :source-schema-tables="sourceTables"
    :attribute-mappings="attributeMappings"
    :can-open-object-editor="true"
    :saving="saving"
    @close="close"
    @save="save"
    @update:attribute-contract-form="contract = $event"
    @request-attribute-type-change="changeType"
    @open-object-editor="emit('open-object-editor', target.className); close()"
    @edit-object-identity="emit('open-object-editor', target.className); close()"
  />
</template>
