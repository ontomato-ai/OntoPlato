<template>
  <a-modal :open="open" title="生成实例数据集" :footer="null" @cancel="close">
    <a-form layout="vertical" :disabled="Boolean(busy)">
      <a-form-item label="来源表">
        <a-select v-model:value="form.tableKey" :options="tableOptions" show-search :filter-option="filterTable" @change="resetFields" />
      </a-form-item>
      <a-form-item label="数据集名称"><a-input v-model:value="form.name" :maxlength="80" /></a-form-item>
      <a-form-item label="实例生成方式">
        <a-radio-group v-model:value="form.kind"><a-radio value="project">逐行处理</a-radio><a-radio value="expand">按数组展开</a-radio><a-radio value="group">按字段分组</a-radio></a-radio-group>
      </a-form-item>
      <a-form-item label="原始行的稳定键"><a-select v-model:value="form.sourceKeys" mode="multiple" :options="fields" /></a-form-item>
      <a-form-item label="输出字段"><a-select v-model:value="form.columns" mode="multiple" :options="fields" /></a-form-item>
      <a-space v-for="field in form.columns" :key="field" style="margin-bottom: 8px; display: flex">
        <span>{{ field }}</span>
        <a-select v-model:value="form.outputTypes[field]" :options="outputTypes" style="width: 100px" placeholder="输出类型" />
        <a-button size="small" @click="editingField = field">{{ form.columnRules[field] ? '编辑处理' : '配置处理' }}</a-button>
        <a-button v-if="form.columnRules[field]" size="small" type="link" @click="delete form.columnRules[field]">恢复直取</a-button>
      </a-space>
      <template v-if="form.kind === 'expand'">
        <a-form-item label="要展开的数组字段"><a-select v-model:value="form.arrayField" :options="fields" /></a-form-item>
        <a-form-item label="成员对象中的键字段（标量数组留空）"><a-input v-model:value="form.memberField" /></a-form-item>
        <a-form-item label="成员键输出列"><a-input v-model:value="form.memberKey" /></a-form-item>
        <a-form-item label="对象成员的其他输出列">
          <a-space v-for="(item, index) in form.members" :key="index">
            <a-input v-model:value="item.field" placeholder="成员属性" />
            <a-input v-model:value="item.name" placeholder="结果列名" />
            <a-button @click="form.members.splice(index, 1)">移除</a-button>
          </a-space>
          <a-button size="small" @click="form.members.push({ field: '', name: '' })">添加成员属性</a-button>
        </a-form-item>
        <a-checkbox v-model:checked="form.skipEmpty">跳过空数组</a-checkbox>
      </template>
      <a-form-item v-else-if="form.kind === 'group'" label="计数列（可选）"><a-input v-model:value="form.countField" /></a-form-item>
      <template v-if="form.kind === 'project' && source">
        <a-form-item label="文本抽取规则版本（可选）" :help="extractionError || undefined">
          <a-select v-model:value="form.extractionVersion" :options="extractionOptions" :loading="loadingExtraction"
            :not-found-content="loadingExtraction ? '正在读取规则' : '当前来源表没有可用的抽取规则版本'"
            placeholder="选择已保存的抽取规则" allow-clear />
        </a-form-item>
        <a-form-item v-if="form.extractionVersion" label="抽取输出列">
          <a-select v-model:value="form.extractionFields" mode="multiple" :options="extractionFieldOptions" />
          <small>抽取结果按版本保存，每次最多处理 1,000 行。</small>
        </a-form-item>
      </template>
      <a-form-item label="结果稳定键"><a-select v-model:value="form.keys" mode="multiple" :options="keyOptions" /></a-form-item>
    </a-form>
    <CanvasCompoundStepsEditor v-if="editingField" :key="editingField" :rule="editorRule"
      :target-type="form.outputTypes[editingField] || 'string'" :lookup-tables="lookupTables" :min-steps="1" @apply="applyColumnRule" @close="editingField = null" />
    <a-alert v-if="result" :message="`读取 ${result.source_row_count} 行，预计生成 ${result.row_count} 行`" type="info" show-icon />
    <a-space style="margin-top: 12px">
      <a-button :disabled="!valid || Boolean(busy)" :loading="busy === 'preview'" @click="run(true)">验证完整结果</a-button>
      <a-button type="primary" :disabled="!result || Boolean(busy)" :loading="busy === 'save'" @click="run(false)">生成数据集</a-button>
    </a-space>
  </a-modal>
</template>

<script setup>
import { computed, reactive, ref, watch } from 'vue'
import { message } from 'ant-design-vue'
import api from '@/api'
import CanvasCompoundStepsEditor from './CanvasCompoundStepsEditor.vue'

const props = defineProps({ open: Boolean, projectId: [Number, String], tables: { type: Array, default: () => [] }, lookupTables: Array })
const emit = defineEmits(['update:open', 'created'])
const form = reactive({ name: '', tableKey: undefined, kind: 'expand', sourceKeys: [], columns: [], keys: [], arrayField: undefined, memberField: '', memberKey: 'member_id', countField: '', skipEmpty: false })
Object.assign(form, { columnRules: {}, outputTypes: {}, members: [] })
const editingField = ref(null)
const outputTypes = [
  { value: 'string', label: '文本' }, { value: 'integer', label: '整数' },
  { value: 'decimal', label: '数值' }, { value: 'date', label: '日期' },
  { value: 'boolean', label: '布尔值' },
]
const editorRule = computed(() => ({
  mode: form.columnRules[editingField.value] ? 'compound' : 'direct',
  params: { steps: form.columnRules[editingField.value] || [] },
  sources: [{ tableName: source.value?.tableName, fieldName: editingField.value }],
  targets: [{ className: '实例数据集', attributeName: editingField.value }],
}))
function applyColumnRule({ steps }) {
  form.columnRules[editingField.value] = steps
  editingField.value = null
}
const busy = ref('')
const result = ref(null)
const tableOptions = computed(() => props.tables.map(table => ({
  value: table.key,
  label: `${table.datasourceName} / ${table.alias || table.tableName}`,
  tableName: table.tableName,
})))
function filterTable(query, option) {
  return [option?.label, option?.tableName].some(value => String(value || '').toLowerCase().includes(query.trim().toLowerCase()))
}
const source = computed(() => props.tables.find(table => table.key === form.tableKey))
const fields = computed(() => (source.value?.fields || []).map(field => ({ value: field.name, label: field.alias ? `${field.alias} (${field.name})` : field.name })))
const extractionVersions = ref([])
const loadingExtraction = ref(false)
const extractionError = ref('')
Object.assign(form, { extractionVersion: undefined, extractionFields: [] })
const extractionOptions = computed(() => extractionVersions.value.map(version => ({
  value: version.id,
  label: `${version.outputs.map(field => field.label).join('、')} · v${version.version_no} · #${version.id}`,
})))
const selectedExtraction = computed(() => extractionVersions.value.find(version => version.id === form.extractionVersion))
const extractionFieldOptions = computed(() => (selectedExtraction.value?.outputs || [])
  .filter(field => !form.columns.includes(field.key))
  .map(field => ({ value: field.key, label: `${field.label} (${field.key})` })))
const extractionFields = computed(() => form.kind === 'project' && selectedExtraction.value
  ? form.extractionFields.filter(key => extractionFieldOptions.value.some(option => option.value === key)) : [])
const keyOptions = computed(() => [...new Set([
  ...form.columns, ...extractionFields.value,
  ...(form.kind === 'expand' ? form.members.map(item => item.name.trim()).filter(Boolean) : []),
  ...(form.kind === 'expand' && form.memberKey.trim() ? [form.memberKey.trim()] : []),
])].map(value => ({ value, label: value })))
watch([() => props.open, () => props.projectId, () => form.kind, () => form.tableKey], async (_, __, onCleanup) => {
  let current = true
  onCleanup(() => { current = false })
  extractionVersions.value = []
  extractionError.value = ''
  loadingExtraction.value = false
  if (!props.open || form.kind !== 'project' || !source.value) return
  loadingExtraction.value = true
  try {
    const response = await api.dataAccess.listInstanceExtractionVersions(props.projectId, source.value.datasourceId, source.value.tableName)
    if (current) extractionVersions.value = Array.isArray(response) ? response : []
  } catch (error) {
    if (current) extractionError.value = error?.response?.data?.message || '抽取规则版本读取失败，请重新选择来源表'
  } finally {
    if (current) loadingExtraction.value = false
  }
})
watch(() => form.extractionVersion, () => { form.extractionFields = [] }, { flush: 'sync' })
watch(keyOptions, options => {
  const available = new Set(options.map(option => option.value))
  if (form.keys.some(key => !available.has(key))) form.keys = form.keys.filter(key => available.has(key))
})
const valid = computed(() => source.value && form.name.trim() && form.sourceKeys.length && form.keys.length && form.keys.every(key => keyOptions.value.some(option => option.value === key)) && (form.kind !== 'expand' || (form.arrayField && form.memberKey.trim()))
  && (form.kind !== 'project' || !form.extractionVersion || extractionFields.value.length > 0))
watch(form, () => { result.value = null }, { flush: 'sync' })
function resetFields() {
  form.members = []
  Object.assign(form, { sourceKeys: [], columns: [], keys: [], arrayField: undefined, columnRules: {}, outputTypes: {}, extractionVersion: undefined, extractionFields: [] })
  editingField.value = null
}
function close() { if (!busy.value) emit('update:open', false) }
async function run(preview) {
  if (!valid.value || busy.value || (!preview && !result.value)) return
  const reviewed = result.value
  busy.value = preview ? 'preview' : 'save'
  const plan = { kind: form.kind, table_name: source.value.tableName, source_key_fields: form.sourceKeys, columns: Object.fromEntries(form.columns.map(field => [field, field])) }
  if (form.kind === 'expand') Object.assign(plan, { array_field: form.arrayField, member_key: form.memberKey.trim(), member_field: form.memberField.trim(), empty_array: form.skipEmpty ? 'skip' : 'error' })
  else if (form.kind === 'group' && form.countField.trim()) plan.count_field = form.countField.trim()
  if (form.kind === 'expand' && form.members.length) {
    const names = form.members.map(item => item.name.trim())
    if (form.members.some(item => !item.field.trim() || !item.name.trim()) || new Set(names).size !== names.length) {
      busy.value = ''
      return message.error('请填写成员属性和唯一的结果列名')
    }
    plan.member_columns = Object.fromEntries(form.members.map(item => [item.name.trim(), item.field.trim()]))
  }
  plan.column_rules = Object.fromEntries(form.columns.filter(field => form.columnRules[field]).map(field => [field, {
    target_type: form.outputTypes[field] || 'string', steps: form.columnRules[field],
  }]))
  if (extractionFields.value.length) plan.extraction = {
    rule_version_id: form.extractionVersion,
    outputs: Object.fromEntries(extractionFields.value.map(key => [key, key])),
  }
  try {
    const response = await api.dataAccess.createSqlDataset(Number(props.projectId), {
      name: form.name.trim(), source_datasource_id: Number(source.value.datasourceId), key_fields: form.keys,
      instance_derivation: plan, preview, expected_result: reviewed?.result_fingerprint,
    })
    const data = response?.data || response
    if (preview) result.value = data
    else {
      emit('created', data)
      emit('update:open', false)
      result.value = null
    }
  } catch (error) {
    message.error(error?.response?.data?.detail?.message || error?.response?.data?.message || error.message || '生成实例数据集失败')
  } finally { busy.value = '' }
}
</script>
