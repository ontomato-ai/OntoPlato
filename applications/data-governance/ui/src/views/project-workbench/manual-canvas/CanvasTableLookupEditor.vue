<script setup>
import { computed, ref } from 'vue'
import { buildTableLookup, findLookupTable, lookupTableKey, supportsCompositeLookup } from './tableLookup.js'

const props = defineProps({
  tables: { type: Array, required: true },
  lookup: { type: Object, default: null },
  context: { type: String, default: '' },
  compound: Boolean,
  sourceFields: { type: Array, default: () => [] },
})
const emit = defineEmits(['apply', 'close'])

const initialTable = findLookupTable(props.lookup, props.tables)
const datasourceId = ref(Number(props.lookup?.datasource_id) || undefined)
const tableKey = ref(initialTable ? lookupTableKey(initialTable) : undefined)
const composite = computed(() => props.sourceFields.length > 1)
const matchField = ref(props.lookup?.match_field || undefined)
const matchFields = ref([...(props.lookup?.match_fields || [])])
const returnField = ref(props.lookup?.return_field || undefined)
const eligibleTables = computed(() => composite.value ? props.tables.filter(supportsCompositeLookup) : props.tables)
const sourceOptions = computed(() => [...new Map(eligibleTables.value.map(table => [table.datasourceId, {
  value: table.datasourceId,
  label: table.datasourceName || `数据来源 ${table.datasourceId}`,
}])).values()])
const sourceTables = computed(() => eligibleTables.value.filter(table => table.datasourceId === datasourceId.value))
const tableOptions = computed(() => sourceTables.value.map(table => ({
  value: lookupTableKey(table),
  label: [table.schemaName, table.tableName].filter(Boolean).join('.') + (table.alias ? `（${table.alias}）` : ''),
})))
const currentTable = computed(() => sourceTables.value.find(table => lookupTableKey(table) === tableKey.value))
const fieldOptions = computed(() => (currentTable.value?.fields || []).map(field => ({
  value: field.name,
  label: field.alias ? `${field.name}（${field.alias}）` : field.name,
})))
const descriptor = computed(() => buildTableLookup(currentTable.value,
  composite.value ? props.sourceFields.map((_, index) => matchFields.value[index]) : matchField.value,
  returnField.value))

function changeSource(value) {
  datasourceId.value = value
  changeTable(undefined)
}

function changeTable(value) {
  tableKey.value = value
  matchField.value = undefined
  matchFields.value = []
  returnField.value = undefined
}

function apply() {
  if (descriptor.value) emit('apply', descriptor.value)
}
</script>

<template>
  <a-modal
    :open="true" title="配置查找表" :ok-text="compound ? '应用到步骤' : '应用到画布'" cancel-text="取消"
    :mask-closable="false" :ok-button-props="{ disabled: !descriptor }"
    @ok="apply" @cancel="emit('close')"
  >
    <p v-if="composite">逐项选择对应的查找列。查找表支持 PostgreSQL 和已导入的结构化文件。</p>
    <p v-else-if="compound">使用本步骤的输入值匹配查找表，将返回字段的值作为本步骤结果。同一个匹配值应只对应一个返回值。</p>
    <p v-else>用{{ context ? `「${context}」中的源字段值` : '当前源字段的值' }}匹配查找表，取返回字段写入目标属性。同一个匹配值应只对应一个返回值。</p>
    <a-alert v-if="!sourceOptions.length" type="info" show-icon message="当前项目没有可选的查找表。请检查数据来源是否已接入并完成表结构识别。" />
    <a-alert v-else-if="lookup && !initialTable" type="warning" show-icon message="原查找表无法从当前项目表结构唯一定位，请重新选择。" />
    <a-form name="canvas_lookup" layout="vertical" class="lookup-form">
      <a-form-item label="查找数据来源" name="source">
        <a-select :value="datasourceId" :options="sourceOptions" show-search option-filter-prop="label" placeholder="选择当前项目的数据来源" @change="changeSource" />
      </a-form-item>
      <a-form-item label="查找表" name="table">
        <a-select :value="tableKey" :options="tableOptions" :disabled="!datasourceId" show-search option-filter-prop="label" placeholder="选择表或视图" @change="changeTable" />
      </a-form-item>
      <template v-if="composite">
        <a-form-item v-for="(source, index) in sourceFields" :key="source.field_name" :label="`${source.field_name} 对应的查找列`">
          <a-select v-model:value="matchFields[index]" :options="fieldOptions.filter(({ value }) => value === matchFields[index] || !matchFields.includes(value))" :disabled="!currentTable" show-search option-filter-prop="label" />
        </a-form-item>
      </template>
      <a-form-item v-else label="匹配字段" name="match">
        <a-select v-model:value="matchField" :options="fieldOptions" :disabled="!currentTable" show-search option-filter-prop="label" placeholder="与源字段值比较的列" />
      </a-form-item>
      <a-form-item label="返回字段" name="return">
        <a-select v-model:value="returnField" :options="fieldOptions" :disabled="!currentTable" show-search option-filter-prop="label" placeholder="匹配后写入目标属性的列" />
      </a-form-item>
    </a-form>
  </a-modal>
</template>

<style scoped>
.lookup-form { margin-top: 16px; }
.lookup-form :deep(.ant-form-item) { margin-bottom: 12px; }
</style>
