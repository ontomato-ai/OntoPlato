<script setup>
import { computed, ref, watch } from 'vue'
import { message } from 'ant-design-vue'
import api from '@/api'
import { t } from '@/i18n'
import { buildSourceTableOptions, datasourceId, fieldOptionsOf, tableName } from '@/views/ontology-modeling/components/objectIdentityShared.js'
import { buildAttributeKeyedLookupRequest, MAX_ATTRIBUTE_LOOKUP_KEYS } from './attributeKeyedLookup.js'

const props = defineProps({
  projectId: { type: [String, Number], required: true },
  ontologyId: { type: [String, Number], required: true },
  entityKey: { type: String, required: true },
  attributeKey: { type: String, required: true },
  sourceSchemaTables: { type: Array, default: () => [] },
  driverSource: { type: Object, default: () => ({}) },
  initialLookup: { type: Object, default: null },
  hasExistingMapping: Boolean,
})
const emit = defineEmits(['saved'])

const cardinality = ref(props.initialLookup?.cardinality || 'one')
const lookupTableKey = ref('')
const pairs = ref((props.initialLookup?.driver_fields || ['']).map((driverField, index) => ({
  driverField, matchField: props.initialLookup?.match_fields?.[index] || '',
})))
const returnField = ref(props.initialLookup?.return_field || '')
const preview = ref(null)
const errorText = ref('')
const previewing = ref(false)
const applying = ref(false)

const tableRef = table => table.tableRef || table.table_ref || tableName(table)
const tableOptions = computed(() => buildSourceTableOptions(props.sourceSchemaTables, t)
  .filter(({ table }) => datasourceId(table) > 0))
const selectedLookupTable = computed(() => tableOptions.value.find(option => option.value === lookupTableKey.value)?.table)
const lookupFields = computed(() => fieldOptionsOf(selectedLookupTable.value))
const driverTable = computed(() => {
  const { table_name: name, datasource_id: id, schema_name: schema } = props.driverSource
  if (!name) return null
  const options = tableOptions.value.filter(({ table }) => (
    (!id || Number(id) === datasourceId(table))
    && (!schema || schema === (table.schemaName || table.schema_name))
    && [tableRef(table), tableName(table)].includes(name)
  ))
  return options.length === 1 ? options[0] : null
})
const driverFields = computed(() => fieldOptionsOf(driverTable.value?.table))

// 已保存的表标识可能是 Schema 限定名；数据来源必须完全相同，且不猜同名表。
watch(tableOptions, options => {
  const initial = props.initialLookup
  if (!initial || lookupTableKey.value) return
  const matching = options.filter(({ table }) => (
    Number(initial.datasource_id) === datasourceId(table) && [tableRef(table), tableName(table)].includes(initial.table)
  ))
  if (matching.length === 1) lookupTableKey.value = matching[0].value
}, { immediate: true })

const payload = computed(() => {
  const table = selectedLookupTable.value
  if (!props.projectId || !props.ontologyId || !table
    || !lookupFields.value.some(option => option.value === returnField.value)
    || pairs.value.some(pair => !driverFields.value.some(option => option.value === pair.driverField)
      || !lookupFields.value.some(option => option.value === pair.matchField))) return null
  return buildAttributeKeyedLookupRequest({
    entityKey: props.entityKey, attributeKey: props.attributeKey, cardinality: cardinality.value,
    driverFields: pairs.value.map(pair => pair.driverField), matchFields: pairs.value.map(pair => pair.matchField),
    datasourceId: datasourceId(table), tableName: tableName(table), returnField: returnField.value,
  })
})
const payloadKey = computed(() => JSON.stringify(payload.value))
let formVersion = 0
watch(payloadKey, () => {
  formVersion++
  preview.value = null
  errorText.value = ''
}, { flush: 'sync' })

function changeLookupTable(value) {
  if (lookupTableKey.value === value) return
  lookupTableKey.value = value
  for (const pair of pairs.value) pair.matchField = ''
  returnField.value = ''
}

function errorMessage(error, fallback) {
  const detail = error?.response?.data?.detail
  return detail?.message || (typeof detail === 'string' ? detail : '') || error?.message || fallback
}

async function previewLookup() {
  if (!payload.value || previewing.value || applying.value) return
  const version = formVersion
  preview.value = null
  errorText.value = ''
  previewing.value = true
  try {
    const response = await api.ontology.previewAttributeKeyedLookup(props.projectId, props.ontologyId, payload.value)
    if (version === formVersion) preview.value = response
  } catch (error) {
    if (version === formVersion) errorText.value = errorMessage(error, t('按键查找预览失败'))
  } finally {
    previewing.value = false
  }
}

const canApply = computed(() => Boolean(payload.value && preview.value?.ready && preview.value?.fingerprint))
async function applyLookup() {
  if (!canApply.value || applying.value) return
  applying.value = true
  errorText.value = ''
  try {
    const response = await api.ontology.applyAttributeKeyedLookup(props.projectId, props.ontologyId, {
      ...payload.value, expected_fingerprint: preview.value.fingerprint,
    })
    preview.value = null
    message.success(t('已保存按键查找'))
    emit('saved', response)
  } catch (error) {
    preview.value = null
    errorText.value = errorMessage(error, t('保存失败，请重新预览后再试'))
  } finally {
    applying.value = false
  }
}

const stats = [
  ['sampled_buildings', '抽样记录'], ['matched_buildings', '已匹配'], ['unmatched_buildings', '未匹配'],
  ['multiple_value_buildings', '命中多个值'], ['duplicate_value_rows', '重复值行'],
]
const displayValue = value => value == null ? '—' : typeof value === 'string' ? value : JSON.stringify(value)
</script>

<template>
  <section class="keyed-lookup">
    <a-alert
      v-if="!driverTable"
      show-icon type="warning"
      :message="$t('无法唯一确定对象的主来源表')"
      :description="$t('请先到对象的数据来源与身份中核对主来源表。')"
    />
    <p v-else class="keyed-lookup-note">{{ $t('对象主来源表') }} · {{ driverTable.label }}</p>

    <div class="keyed-lookup-grid">
      <label>
        <span>{{ $t('查找表') }}</span>
        <a-select
          :value="lookupTableKey || undefined" :options="tableOptions" :disabled="applying"
          :placeholder="$t('选择用于查找的数据来源和表')" option-filter-prop="label" show-search
          @change="changeLookupTable"
        />
      </label>
      <label>
        <span>{{ $t('返回字段') }}</span>
        <a-select v-model:value="returnField" :options="lookupFields" :disabled="!selectedLookupTable || applying" option-filter-prop="label" show-search />
      </label>
      <label>
        <span>{{ $t('返回方式') }}</span>
        <a-select v-model:value="cardinality" :disabled="applying">
          <a-select-option value="one">{{ $t('单值') }}</a-select-option>
          <a-select-option value="many">{{ $t('多值列表') }}</a-select-option>
        </a-select>
      </label>
    </div>

    <div v-for="(pair, index) in pairs" :key="index" class="keyed-lookup-pair">
      <label>
        <span>{{ $t('主来源字段') }}</span>
        <a-select v-model:value="pair.driverField" :options="driverFields" :disabled="!driverTable || applying" option-filter-prop="label" show-search />
      </label>
      <label>
        <span>{{ $t('查找表匹配字段') }}</span>
        <a-select v-model:value="pair.matchField" :options="lookupFields" :disabled="!selectedLookupTable || applying" option-filter-prop="label" show-search />
      </label>
      <a-button :disabled="pairs.length === 1 || applying" @click="pairs.splice(index, 1)">{{ $t('移除') }}</a-button>
    </div>
    <div class="keyed-lookup-actions">
      <a-button :disabled="applying || pairs.length >= Math.min(MAX_ATTRIBUTE_LOOKUP_KEYS, driverFields.length, lookupFields.length)" @click="pairs.push({ driverField: '', matchField: '' })">{{ $t('添加匹配条件') }}</a-button>
      <a-button :loading="previewing" :disabled="!payload || applying" @click="previewLookup">{{ $t('预览查找结果') }}</a-button>
      <a-button type="primary" :loading="applying" :disabled="!canApply || previewing" @click="applyLookup">{{ $t('保存按键查找') }}</a-button>
    </div>
    <p v-if="hasExistingMapping" class="keyed-lookup-note">{{ $t('保存按键查找会替换当前属性的字段映射。') }}</p>
    <a-alert v-if="errorText" show-icon type="error" :message="errorText" />

    <div v-if="preview" class="keyed-lookup-result" aria-live="polite">
      <strong>{{ $t('样本结果') }}</strong>
      <div class="keyed-lookup-stats">
        <span v-for="[key, label] in stats" v-show="preview.stats?.[key] != null" :key="key">{{ $t(label) }} <strong>{{ preview.stats?.[key] }}</strong></span>
      </div>
      <a-alert v-if="!preview.ready" show-icon type="warning" :message="$t('当前配置未通过校验，无法保存')" />
      <ul v-if="preview.issues?.length || preview.target_support?.length" class="keyed-lookup-findings">
        <li v-for="(issue, index) in preview.issues" :key="`issue-${index}`">{{ issue.message || issue.code || issue }}</li>
        <li v-for="(item, index) in preview.target_support" :key="`target-${index}`">
          <strong>{{ item.target_type }}</strong> · {{ item.supported ? $t('支持') : $t('不支持') }}<span v-if="item.message"> · {{ item.message }}</span>
        </li>
      </ul>
      <table v-if="preview.samples?.length" class="keyed-lookup-samples">
        <thead><tr><th>{{ $t('匹配键') }}</th><th>{{ $t('返回值') }}</th><th>{{ $t('匹配数') }}</th></tr></thead>
        <tbody>
          <tr v-for="(sample, index) in preview.samples" :key="index">
            <td>{{ displayValue(sample.keys) }}</td><td>{{ displayValue(sample.value) }}</td><td>{{ sample.match_count }}</td>
          </tr>
        </tbody>
      </table>
    </div>
  </section>
</template>

<style scoped>
.keyed-lookup { display: grid; gap: 8px; }
.keyed-lookup-grid { display: grid; grid-template-columns: minmax(0, 2fr) repeat(2, minmax(0, 1fr)); gap: 8px; }
.keyed-lookup-pair { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)) auto; gap: 8px; align-items: end; }
.keyed-lookup label { display: grid; gap: 4px; min-width: 0; }
.keyed-lookup-actions, .keyed-lookup-stats { display: flex; gap: 8px 12px; flex-wrap: wrap; }
.keyed-lookup-note { margin: 0; color: var(--text-secondary, #64748b); font-size: 12px; }
.keyed-lookup-result { display: grid; gap: 8px; padding: 10px; border-radius: 8px; background: var(--bg-secondary, #f8fafc); }
.keyed-lookup-findings { margin: 0; padding-inline-start: 20px; }
.keyed-lookup-samples { width: 100%; table-layout: fixed; border-collapse: collapse; }
.keyed-lookup-samples th, .keyed-lookup-samples td { padding: 4px 8px; text-align: start; overflow-wrap: anywhere; }
.keyed-lookup-samples th:last-child { width: 72px; }
@media (max-width: 600px) {
  .keyed-lookup-grid { grid-template-columns: minmax(0, 1fr); }
}
</style>
