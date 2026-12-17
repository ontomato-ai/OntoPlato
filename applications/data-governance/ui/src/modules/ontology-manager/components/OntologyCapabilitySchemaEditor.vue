<script setup>
import { computed, ref, watch } from 'vue'
import { DeleteOutlined, PlusOutlined } from '@ant-design/icons-vue'
import {
  parameterRowsToSchema,
  schemaToParameterRows,
} from '../domain/ontologyCapabilityDraft.js'
import { t } from '@/i18n'

const props = defineProps({
  modelValue: { type: Object, default: () => ({}) },
  label: { type: String, default: '参数' },
  disabled: { type: Boolean, default: false },
  allowSingleValue: { type: Boolean, default: false },
})
const emit = defineEmits(['update:modelValue', 'validity-change'])
const rowDrafts = ref([])
const supported = ref(true)
let rowSequence = 0
let lastEmittedSignature = ''

const projection = computed(() => ({ supported: supported.value, rows: rowDrafts.value }))
const singleValue = computed(() => {
  const type = String(props.modelValue?.type || '')
  return props.allowSingleValue && type && type !== 'object'
})

const typeOptions = [
  { value: 'string', label: t('文本') },
  { value: 'number', label: t('小数') },
  { value: 'integer', label: t('整数') },
  { value: 'boolean', label: t('是/否') },
]

function rows() {
  return rowDrafts.value.map(item => ({ ...item, constraints: { ...(item.constraints || {}) } }))
}

function rowErrors(nextRows) {
  const keys = nextRows.map(item => String(item.key || '').trim())
  const counts = keys.reduce((result, key) => ({ ...result, [key]: (result[key] || 0) + 1 }), {})
  return nextRows.map((item, index) => {
    const key = keys[index]
    if (!key) return t('参数标识不能为空')
    if (counts[key] > 1) return t('参数标识重复：{0}', [key])
    return ''
  })
}

function updateRows(nextRows) {
  const errors = rowErrors(nextRows)
  rowDrafts.value = nextRows.map((item, index) => ({ ...item, _error: errors[index] }))
  const valid = errors.every(item => !item)
  emit('validity-change', { valid, errors: errors.filter(Boolean) })
  if (!valid) return
  const schema = parameterRowsToSchema(nextRows)
  lastEmittedSignature = JSON.stringify(schema)
  emit('update:modelValue', schema)
}

function patchRow(index, values) {
  const next = rows()
  next[index] = { ...next[index], ...values }
  updateRows(next)
}

function addRow() {
  const next = rows()
  const used = new Set(next.map(item => item.key))
  let index = next.length + 1
  let key = `parameter_${index}`
  while (used.has(key)) key = `parameter_${++index}`
  next.push({ _editorId: `parameter-row-${++rowSequence}`, key, title: '', description: '', type: 'string', required: false, constraints: {} })
  updateRows(next)
}

function removeRow(index) {
  const next = rows()
  next.splice(index, 1)
  updateRows(next)
}

function setRootMode(mode) {
  emit('validity-change', { valid: true, errors: [] })
  if (mode === 'single') {
    emit('update:modelValue', { type: 'string', title: t('返回结果'), description: '' })
  } else {
    emit('update:modelValue', { type: 'object', properties: {} })
  }
}

function patchSingle(values) {
  emit('validity-change', { valid: true, errors: [] })
  emit('update:modelValue', { ...(props.modelValue || {}), ...values })
}

watch(() => props.modelValue, value => {
  const signature = JSON.stringify(value || {})
  if (signature === lastEmittedSignature) {
    lastEmittedSignature = ''
    return
  }
  const next = schemaToParameterRows(value)
  supported.value = next.supported
  rowDrafts.value = next.rows.map(item => ({
    ...item,
    _editorId: `parameter-row-${++rowSequence}`,
    _error: '',
  }))
  emit('validity-change', { valid: true, errors: [] })
}, { deep: true, immediate: true })
</script>

<template>
  <section class="schema-editor">
    <header class="schema-editor__header">
      <div><strong>{{ label }}</strong><span>{{ $t('用业务字段描述调用时需要提供或返回的信息') }}</span></div>
      <a-segmented
        v-if="allowSingleValue"
        size="small"
        :value="singleValue ? 'single' : 'object'"
        :disabled="disabled"
        :options="[{ label: $t('多个字段'), value: 'object' }, { label: $t('单个结果'), value: 'single' }]"
        @change="setRootMode"
      />
    </header>

    <template v-if="singleValue">
      <div class="single-value-grid">
        <a-form-item :label="$t('结果类型')">
          <a-select :value="modelValue.type" :disabled="disabled" :options="typeOptions" @change="value => patchSingle({ type: value })" />
        </a-form-item>
        <a-form-item :label="$t('业务含义')">
          <a-input :value="modelValue.title" :disabled="disabled" :placeholder="$t('例如：含税金额')" @change="event => patchSingle({ title: event.target.value })" />
        </a-form-item>
        <a-form-item class="wide" :label="$t('说明')">
          <a-input :value="modelValue.description" :disabled="disabled" :placeholder="$t('说明结果代表什么')" @change="event => patchSingle({ description: event.target.value })" />
        </a-form-item>
      </div>
    </template>

    <a-alert
      v-else-if="!projection.supported"
      type="info"
      show-icon
      :message="$t('当前结构包含嵌套对象或数组')"
      :description="$t('为避免修改时丢失结构，请在“技术细节”中编辑原始 JSON。')"
    />

    <template v-else>
      <div class="parameter-table" role="table" :aria-label="$t('\u007b0\u007d参数表', [label])">
        <div class="parameter-table__head" role="row">
          <span>{{ $t('参数标识') }}</span><span>{{ $t('业务含义') }}</span><span>{{ $t('类型') }}</span><span>{{ $t('必填') }}</span><span class="action-column">{{ $t('操作') }}</span>
        </div>
        <div v-for="(row, index) in projection.rows" :key="row._editorId" class="parameter-row" role="row">
          <div class="row-key-field"><a-input :value="row.key" :status="row._error ? 'error' : ''" :disabled="disabled" :placeholder="$t('例如 amount')" @change="event => patchRow(index, { key: event.target.value })" /><span v-if="row._error">{{ row._error }}</span></div>
          <div class="meaning-fields">
            <a-input :value="row.title" :disabled="disabled" :placeholder="$t('例如 订单金额')" @change="event => patchRow(index, { title: event.target.value })" />
            <a-input :value="row.description" :disabled="disabled" :placeholder="$t('补充说明（可选）')" @change="event => patchRow(index, { description: event.target.value })" />
          </div>
          <a-select :value="row.type" :disabled="disabled" :options="typeOptions" @change="value => patchRow(index, { type: value })" />
          <a-checkbox :checked="row.required" :disabled="disabled" @change="event => patchRow(index, { required: event.target.checked })" />
          <a-tooltip :title="$t('删除参数')"><a-button shape="circle" size="small" danger :disabled="disabled" :aria-label="$t('删除参数')" @click="removeRow(index)"><DeleteOutlined /></a-button></a-tooltip>
        </div>
      </div>
      <a-button v-if="!disabled" size="small" class="add-parameter" @click="addRow"><PlusOutlined />{{ $t('添加参数') }}</a-button>
      <a-empty v-if="!projection.rows.length" :image="false" :description="$t('暂未配置参数')" />
    </template>
  </section>
</template>

<style scoped>
.schema-editor { display: grid; gap: 10px; padding: 12px 0; border-top: 1px solid #e5e7eb; }
.schema-editor__header { display: flex; align-items: flex-start; justify-content: space-between; gap: 12px; }
.schema-editor__header > div { min-width: 0; display: grid; gap: 2px; }
.schema-editor__header strong { color: #1f2937; font-size: 13px; }
.schema-editor__header span { color: #667085; font-size: 11px; line-height: 16px; }
.parameter-table { overflow-x: auto; border: 1px solid #e1e6ee; border-radius: 6px; }
.parameter-table__head, .parameter-row { min-width: 650px; display: grid; grid-template-columns: 150px minmax(220px, 1fr) 110px 52px 44px; gap: 8px; align-items: center; padding: 8px; }
.parameter-table__head { background: #f7f8fa; color: #667085; font-size: 11px; font-weight: 600; }
.parameter-row { border-top: 1px solid #edf0f4; }
.row-key-field { min-width: 0; display: grid; gap: 3px; }.row-key-field span { color: #d92d20; font-size: 9px; line-height: 13px; }
.meaning-fields { min-width: 0; display: grid; gap: 5px; }
.action-column { text-align: center; }
.parameter-row :deep(.ant-checkbox-wrapper) { justify-content: center; }
.add-parameter { justify-self: start; }
.single-value-grid { display: grid; grid-template-columns: 150px minmax(0, 1fr); gap: 0 12px; }
.single-value-grid .wide { grid-column: 1 / -1; }
.single-value-grid :deep(.ant-form-item) { margin-bottom: 0; }
@media (max-width: 680px) { .schema-editor__header { flex-direction: column; }.single-value-grid { grid-template-columns: 1fr; }.single-value-grid .wide { grid-column: auto; } }
</style>
