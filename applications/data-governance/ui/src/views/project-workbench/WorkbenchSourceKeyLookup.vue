<script setup>
import { computed, ref, watch } from 'vue'
import api from '@/api'
import { t } from '@/i18n'

const props = defineProps({
  projectId: { type: Number, required: true },
  table: { type: Object, required: true },
})

const column = ref('')
const input = ref('')
const loading = ref(false)
const error = ref('')
const result = ref(null)
let requestGeneration = 0

const fieldOptions = computed(() => {
  const fields = new Map()
  for (const field of [...(props.table.detail?.fields || []), ...(props.table.fields || [])]) {
    const name = field.name || field.fieldName
    if (!name || fields.has(name)) continue
    const alias = field.alias || field.fieldAlias
    fields.set(name, { value: name, label: alias && alias !== name ? `${alias} (${name})` : name })
  }
  return [...fields.values()]
})
const values = computed(() => [...new Set(input.value.split(/\r\n|\n|\r/).filter(line => line.trim()))])
const validation = computed(() => {
  if (values.value.length > 50) return t('一次最多查找 50 个不同的键值。')
  if (values.value.some(value => Array.from(value).length > 512)) return t('每个键值最多 512 个字符。')
  return ''
})
const coverageMessage = computed(() => {
  const coverage = result.value?.coverage
  if (coverage?.complete === true) return t('已完成所有输入键值的核验。')
  return t('覆盖有限。请按各键值的核验结果判断。')
})
const statusLabel = {
  matched: t('已匹配'),
  multiple_matches: t('多条匹配'),
  not_found: t('未找到'),
  not_verified: t('未核验'),
}
const statusColor = { matched: 'green', multiple_matches: 'orange', not_verified: 'gold' }
const resultColumns = [
  { title: t('键值'), key: 'key', width: 140 },
  { title: t('结果'), key: 'status', width: 160 },
  { title: t('匹配行示例'), key: 'rows' },
]

watch([column, input], () => {
  requestGeneration += 1
  result.value = null
  error.value = ''
  loading.value = false
})

async function lookup() {
  if (!column.value || !values.value.length || validation.value || loading.value) return
  const generation = ++requestGeneration
  const projected = [column.value, ...fieldOptions.value.map(field => field.value).filter(name => name !== column.value)].slice(0, 8)
  const query = {
    table_name: props.table.tableName,
    table_ref: props.table.tableRef || undefined,
    schema_name: props.table.schemaName || undefined,
    key_lookup: { column: column.value, values: values.value },
    columns: projected,
  }
  loading.value = true
  error.value = ''
  try {
    const response = await api.dataAccess.lookupPreviewKeys(props.table.datasourceId, props.projectId, query)
    if (generation !== requestGeneration) return
    const payload = response
    if (payload?.operation !== 'key_lookup' || !Array.isArray(payload.results)) {
      throw new Error(t('未收到有效的键值查询结果。'))
    }
    result.value = payload
  } catch (err) {
    if (generation === requestGeneration) error.value = err?.message || t('键值查询失败')
  } finally {
    if (generation === requestGeneration) loading.value = false
  }
}

function displayValue(value) {
  if (value === null || value === undefined) return '—'
  return typeof value === 'object' ? JSON.stringify(value) : String(value)
}
</script>

<template>
  <section class="key-lookup">
    <form class="key-lookup-form" @submit.prevent="lookup">
      <label>
        <span>{{ $t('键字段') }}</span>
        <a-select
          v-model:value="column"
          class="key-lookup-column"
          show-search
          option-filter-prop="label"
          :options="fieldOptions"
          :placeholder="$t('选择键字段')"
        />
      </label>
      <div v-if="!fieldOptions.length" class="key-lookup-hint">{{ $t('当前表还没有可选择的字段。') }}</div>
      <label>
        <span>{{ $t('键值') }}</span>
        <a-textarea v-model:value="input" :rows="4" :placeholder="$t('每行一个键值，最多 50 个。')" />
      </label>
      <div v-if="validation" role="alert" class="key-lookup-error">{{ validation }}</div>
      <div>
        <a-button type="primary" html-type="submit" :disabled="!column || !values.length || Boolean(validation)" :loading="loading">
          {{ $t('查找') }}
        </a-button>
      </div>
    </form>

    <a-alert v-if="error" type="error" show-icon :message="error" />
    <template v-if="result">
      <a-alert :type="result.coverage?.complete ? 'success' : 'warning'" show-icon :message="coverageMessage">
        <template v-if="!result.coverage?.complete && result.next_action" #description>{{ result.next_action }}</template>
      </a-alert>
      <a-table
        :columns="resultColumns"
        :data-source="result.results"
        :pagination="false"
        :row-key="row => String(row.key)"
        :loading="loading"
        size="small"
        table-layout="fixed"
      >
        <template #bodyCell="{ column: resultColumn, record }">
          <span v-if="resultColumn.key === 'key'" class="key-lookup-value" :title="displayValue(record.key)">
            {{ displayValue(record.key) }}
          </span>
          <template v-else-if="resultColumn.key === 'status'">
            <a-tag :color="statusColor[record.status]">{{ statusLabel[record.status] || $t('未核验') }}</a-tag>
            <div v-if="record.observed_matches > 0" class="key-lookup-hint">
              {{ record.match_count_complete ? $t('{0} 条', [record.observed_matches]) : $t('至少 {0} 条', [record.observed_matches]) }}
            </div>
          </template>
          <template v-else>
            <div v-for="(row, index) in record.rows" :key="index" class="key-lookup-examples">
              <div v-for="(value, key) in row" :key="key" class="key-lookup-value" :title="displayValue(value)">
                <strong>{{ key }}</strong><span> · {{ displayValue(value) }}</span>
              </div>
            </div>
            <span v-if="!record.rows?.length">—</span>
          </template>
        </template>
      </a-table>
    </template>
  </section>
</template>

<style scoped>
.key-lookup, .key-lookup-form, .key-lookup-form label { display: grid; gap: 8px; min-width: 0; }
.key-lookup { gap: 12px; margin-top: 12px; }
.key-lookup-column { width: min(360px, 100%); }
.key-lookup-hint { color: #64748b; font-size: 12px; }
.key-lookup-error { color: #b91c1c; }
.key-lookup-value { display: block; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.key-lookup-examples + .key-lookup-examples { margin-top: 6px; padding-top: 6px; border-top: 1px solid #e2e8f0; }
</style>
