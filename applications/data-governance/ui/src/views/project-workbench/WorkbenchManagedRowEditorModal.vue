<script setup>
import { reactive, ref, watch } from 'vue'
import {
  normalizeManagedRowEditorValue,
  shouldUseBooleanSwitch,
} from './managedRowEditorValue'
import { t } from '@/i18n'

const props = defineProps({
  columns: { default: () => [], type: Array },
  error: { default: '', type: String },
  mode: { default: 'create', type: String },
  open: { default: false, type: Boolean },
  row: { default: null, type: Object },
  saving: { default: false, type: Boolean },
})

const emit = defineEmits(['update:open', 'submit'])
const formValues = reactive({})
const fieldErrors = ref({})

function normalizeValue(column, value) {
  return normalizeManagedRowEditorValue(column, value)
}

function usesBooleanSwitch(value) {
  return shouldUseBooleanSwitch(value)
}

function syncForm() {
  const source = props.mode === 'edit' ? (props.row?.row_data || {}) : {}
  for (const key of Object.keys(formValues)) delete formValues[key]
  for (const column of props.columns) formValues[column.key] = normalizeValue(column, source[column.key])
  fieldErrors.value = {}
}

function isEmpty(value) {
  return value === null || value === undefined || (typeof value === 'string' && !value.trim())
}

function submit() {
  const nextErrors = {}
  const values = {}
  for (const column of props.columns) {
    let value = formValues[column.key]
    if (column.required && isEmpty(value)) {
      nextErrors[column.key] = t('该字段不能为空')
      continue
    }
    if (column.kind === 'json' && !isEmpty(value) && typeof value === 'string') {
      try {
        value = JSON.parse(value)
      } catch {
        nextErrors[column.key] = t('请输入合法 JSON')
        continue
      }
    }
    values[column.key] = value
  }
  fieldErrors.value = nextErrors
  if (Object.keys(nextErrors).length) return
  emit('submit', values)
}

function close() {
  if (!props.saving) emit('update:open', false)
}

watch(
  () => [props.open, props.mode, props.row, props.columns],
  () => {
    if (props.open) syncForm()
  },
  { deep: true, immediate: true },
)
</script>

<template>
  <a-modal
    :open="open"
    :title="mode === 'edit' ? $t('编辑托管数据行') : $t('新增托管数据行')"
    :confirm-loading="saving"
    :ok-text="mode === 'edit' ? $t('保存修改') : $t('新增行')"
    :cancel-text="$t('取消')"
    width="680px"
    destroy-on-close
    @ok="submit"
    @cancel="close"
  >
    <a-alert
      v-if="error"
      type="error"
      show-icon
      :message="error"
      class="managed-row-editor__error"
    />
    <a-form
      layout="vertical"
      class="managed-row-editor__form"
    >
      <a-form-item
        v-for="column in columns"
        :key="column.key"
        :label="column.label"
        :required="column.required"
        :validate-status="fieldErrors[column.key] ? 'error' : undefined"
        :help="fieldErrors[column.key]"
      >
        <a-switch
          v-if="column.kind === 'boolean' && usesBooleanSwitch(formValues[column.key])"
          v-model:checked="formValues[column.key]"
        />
        <a-input
          v-else-if="column.kind === 'boolean'"
          v-model:value="formValues[column.key]"
          class="managed-row-editor__control"
          :placeholder="$t('请输入 true/false、是/否或 0/1')"
        />
        <a-input-number
          v-else-if="column.kind === 'number'"
          v-model:value="formValues[column.key]"
          class="managed-row-editor__control"
          :controls="false"
          :placeholder="column.label"
        />
        <a-textarea
          v-else-if="column.kind === 'json'"
          v-model:value="formValues[column.key]"
          class="managed-row-editor__control"
          :auto-size="{ minRows: column.kind === 'json' ? 3 : 2, maxRows: 8 }"
          :placeholder="column.kind === 'json' ? $t('请输入合法 JSON') : column.label"
        />
        <a-input
          v-else
          v-model:value="formValues[column.key]"
          class="managed-row-editor__control"
          :placeholder="column.label"
        />
      </a-form-item>
    </a-form>
  </a-modal>
</template>

<style scoped>
.managed-row-editor__error { margin-bottom: 14px; }
.managed-row-editor__form { max-height: min(62vh, 620px); overflow-y: auto; padding-right: 6px; }
.managed-row-editor__control { width: 100%; }
</style>
