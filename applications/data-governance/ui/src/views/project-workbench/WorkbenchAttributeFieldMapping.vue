<script setup>
// 属性维度的字段映射编辑器（本体属性为中心）。
//
// 复用面（务必保持归一化，不要另起一套）：
//   · 组装：batchFieldMappingBuilder.buildFieldMappingDefinitions —— 与手动建模工作台同一个函数
//   · 保存：api.ontology.saveMappingDefinitions（PUT mapping-definitions）—— 同一个接口；
//           后端保存后会自动编译可执行映射规则并对中高风险规则跑一次样例试跑，
//           所以这里**不需要**再调编译接口。
//   · 映射方式清单：batchFieldMappingBuilder.fieldMappingModeOptions —— 与手动建模同一份下拉。
import { computed, reactive, ref, watch } from 'vue'
import {
  attributeEditorUnsupportedModes,
  buildFieldMappingDefinitions,
  fieldMappingModeDescriptions,
  fieldMappingModeOptions,
  multiSourceMappingModes,
} from './batchFieldMappingBuilder.js'
import { t } from '@/i18n'
import WorkbenchAttributeKeyedLookup from './WorkbenchAttributeKeyedLookup.vue'
import { readAttributeKeyedLookup } from './attributeKeyedLookup.js'

const props = defineProps({
  projectId: { type: [String, Number], default: '' },
  ontologyId: { type: [String, Number], default: '' },
  className: { type: String, default: '' },
  attributeName: { type: String, default: '' },
  attributeLabel: { type: String, default: '' },
  attributeType: { type: String, default: '' },
  sourceSchemaTables: { type: Array, default: () => [] },
  existingMappings: { type: Array, default: () => [] },
  allowKeyedLookup: Boolean,
  objectSource: { type: Object, default: () => ({}) },
  // 属性自身声明的来源（来源字段上下文）：映射定义里取不到来源时用它兜底，
  // 保证打开编辑器就能看到当前绑定，而不是空着让人重选。
  defaultSourceTable: { type: String, default: '' },
  defaultSourceField: { type: String, default: '' },
})

const emit = defineEmits(['saved'])

const modeOptions = fieldMappingModeOptions
const mode = ref('direct')
const savedKeyedLookup = computed(() => readAttributeKeyedLookup(props.existingMappings))
const isKeyedLookup = computed(() => mode.value === 'attribute_keyed_lookup')
const driverSource = computed(() => {
  const rule = props.objectSource.identity_rule || {}
  const refs = props.objectSource.source_refs || []
  const declaredTable = rule.primary_source_table || rule.table_name || props.objectSource.source_table
  const declaredDatasource = rule.datasource_id || rule.data_source_id
  const matchingRefs = refs.filter(ref => ref
    && (!declaredTable || [ref.table_name, ref.table, ref.table_ref].includes(declaredTable))
    && (!declaredDatasource || Number(ref.datasource_id || ref.data_source_id) === Number(declaredDatasource)))
  const primaryRefs = matchingRefs.filter(ref => ref.role === 'primary')
  const primary = (primaryRefs.length === 1 ? primaryRefs[0] : matchingRefs.length === 1 ? matchingRefs[0] : {})
  return {
    datasource_id: declaredDatasource || primary.datasource_id || primary.data_source_id,
    table_name: rule.table_ref || primary.table_ref || declaredTable || primary.table_name || primary.table,
    schema_name: rule.source_schema || rule.schema_name || primary.schema_name,
  }
})
const datasourceKey = ref('')
// 以属性为中心时无法表达的方式：禁用 + 说明原因与去处（不能让用户以为配了就会生效）
const unsupportedModes = attributeEditorUnsupportedModes
const selectableModeOptions = computed(() => {
  const keyedOption = { value: 'attribute_keyed_lookup', label: t('按键查找') }
  // 已有按键查找由受控端点负责修改，避免通用字段映射保存再写入一个竞争规则。
  if (savedKeyedLookup.value) return [keyedOption]
  const options = modeOptions.map(option => {
    const reason = unsupportedModes[option.value]
    return {
      value: option.value,
      label: reason ? t('{0}（本页不可用）', [option.label]) : option.label,
      disabled: Boolean(reason),
    }
  })
  if (props.allowKeyedLookup) options.splice(1, 0, keyedOption)
  return options
})
const currentModeReason = computed(() => unsupportedModes[mode.value] || '')
const currentModeDescription = computed(() => fieldMappingModeDescriptions[mode.value] || '')
const primaryTableKey = ref('')
const primaryFieldKey = ref('')
const extraFieldKeys = ref([])
const saving = ref(false)
const primaryFieldTypeLabel = computed(() => {
  const table = primaryTable.value
  const field = table?.fields.find(item => item.key === primaryFieldKey.value)
  return field?.fieldType || ''
})

const params = reactive({
  separator: '',
  expression: '',
  description: '',
  pattern: '',
  group: 0,
  jsonPath: '',
  asJson: false,
  defaultValue: '',
  inputFormat: '',
  outputFormat: '',
  emptyValues: '',
  ignoreReason: '',
  llmInstruction: '',
})

const enumRows = ref([{ sourceValue: '', targetValue: '' }])
// 文本结构化在本页只服务于「当前属性」：抽取说明即该属性的抽取指令，
// 输出属性不再让用户手填（多输出 = 多属性，属于手动建模工作台的批量场景）。
// 回填期间置位：避免「先设表 → 再设字段」过程中把追加字段清掉
let prefilling = false

const allTables = computed(() => (props.sourceSchemaTables || []).map((table, tableIndex) => {
  const tableName = table.tableName || table.table_name || table.key || ''
  const datasourceId = table.datasourceId ?? table.data_source_id ?? table.datasource_id ?? null
  const datasourceName = table.datasourceName || table.datasource_name || '未知数据来源'
  return {
    key: `${datasourceId ?? ''}::${tableName}` || `table-${tableIndex}`,
    tableName,
    // 表的中文名（表注释/业务别名）：拉不到时退回落表名，保证下拉里始终有可读信息
    tableLabel: table.tableAlias || table.table_alias || table.tableComment || table.comment || tableName,
    datasourceId,
    datasourceKey: `${datasourceId ?? ''}::${datasourceName}`,
    datasourceName,
    datasourceType: table.datasourceType || table.datasource_type || '',
    // 来源对象种类（view/sql_dataset/document_dataset…）：视图与逻辑数据集不是物理表，
    // 下拉里必须标出来，否则用户会按物理表的口径理解数据来源。
    sourceObjectKind: table.sourceObjectKind || table.source_object_kind || '',
    fields: (table.fields || []).map((field, fieldIndex) => {
      const fieldName = field.fieldName || field.field_name || field.key || ''
      return {
        key: `${datasourceId ?? ''}::${tableName}::${fieldName}` || `field-${tableIndex}-${fieldIndex}`,
        fieldName,
        // 字段中文含义（字段注释/业务别名）
        fieldAlias: field.fieldAlias || field.field_alias || field.alias || field.comment || '',
        fieldType: field.fieldType || field.field_type || field.type || '',
        valueHint: formatFieldValueHint(field),
      }
    }).filter(item => item.fieldName),
  }
}).filter(table => table.tableName))

/** 字段取值提示：枚举值优先，其次受控采样，让用户能判断这个字段是什么。 */
function formatFieldValueHint(field = {}) {
  const enumValues = Array.isArray(field.enumValues) && field.enumValues.length
    ? field.enumValues
    : (Array.isArray(field.enum_values) ? field.enum_values : [])
  if (enumValues.length) {
    const text = enumValues.slice(0, 4).map(item => (
      item && typeof item === 'object' ? (item.value ?? item.label ?? '') : item
    )).filter(value => String(value ?? '') !== '').join('/')
    if (text) return t('枚举 {0}{1}', [text, enumValues.length > 4 ? '…' : ''])
  }
  const samples = Array.isArray(field.sampleValues) && field.sampleValues.length
    ? field.sampleValues
    : (Array.isArray(field.sample_values) ? field.sample_values : [])
  const single = samples.length ? samples : [field.sampleValue ?? field.sample_value]
  const text = single.filter(value => value !== undefined && value !== null && String(value).trim() !== '')
    .slice(0, 2).map(value => String(value).slice(0, 12)).join('、')
  return text ? t('例 {0}', [text]) : ''
}

const datasourceOptions = computed(() => {
  const seen = new Map()
  for (const table of allTables.value) {
    if (!seen.has(table.datasourceKey)) {
      seen.set(table.datasourceKey, {
        value: table.datasourceKey,
        label: table.datasourceType ? `${table.datasourceName}（${table.datasourceType}）` : table.datasourceName,
      })
    }
  }
  return Array.from(seen.values())
})

// 先选数据来源，再选表：同一项目下不同数据来源可能同名表，不选数据来源会选错
const tables = computed(() => (
  datasourceKey.value
    ? allTables.value.filter(table => table.datasourceKey === datasourceKey.value)
    : allTables.value
))

/** 来源对象种类的中文标签（与来源树同一口径；空/table 不加后缀）。 */
function formatSourceObjectKindLabel(kind = '') {
  const key = String(kind || '').trim().toLowerCase()
  if (key === 'view') return t('视图')
  if (key === 'materialized_view') return t('物化视图')
  if (key === 'sql_dataset') return t('SQL 数据集')
  if (key === 'document_dataset') return t('文档数据集')
  if (key === 'foreign_table') return t('外部表')
  return ''
}

const tableOptions = computed(() => tables.value.map(table => {
  const base = table.tableLabel && table.tableLabel !== table.tableName
    ? `${table.tableLabel}（${table.tableName}）`
    : table.tableName
  const kindLabel = formatSourceObjectKindLabel(table.sourceObjectKind)
  return { value: table.key, label: kindLabel ? `${base} · ${kindLabel}` : base }
}))
const primaryTable = computed(() => tables.value.find(table => table.key === primaryTableKey.value) || null)
const fieldOptions = computed(() => (primaryTable.value?.fields || []).map(field => ({
  value: field.key,
  label: formatFieldOptionLabel(field),
})))
const extraFieldOptions = computed(() => (primaryTable.value?.fields || [])
  .filter(field => field.key !== primaryFieldKey.value)
  .map(field => ({ value: field.key, label: formatFieldOptionLabel(field) })))

/** 字段下拉：中文含义 + 英文名 + 类型 + 取值提示，避免"不知道这个字段是什么意思"。 */
function formatFieldOptionLabel(field = {}) {
  const parts = []
  if (field.fieldAlias && field.fieldAlias !== field.fieldName) parts.push(field.fieldAlias)
  parts.push(field.fieldName)
  if (field.fieldType) parts.push(field.fieldType)
  let label = parts.join(' · ')
  if (field.valueHint) label += `（${field.valueHint}）`
  return label
}

const needsMultipleSources = computed(() => multiSourceMappingModes.includes(mode.value))
const needsTarget = computed(() => !['ignore', 'split'].includes(mode.value))
const isEnumLike = computed(() => ['enum_map', 'lookup_map'].includes(mode.value))

function resolveSource(tableKey, fieldKey) {
  const table = tables.value.find(item => item.key === tableKey)
  const field = table?.fields.find(item => item.key === fieldKey)
  if (!table || !field) return null
  return {
    datasource_id: table.datasourceId,
    table_name: table.tableName,
    field_name: field.fieldName,
  }
}

const selectedSources = computed(() => {
  const primary = resolveSource(primaryTableKey.value, primaryFieldKey.value)
  const extras = extraFieldKeys.value
    .map(key => resolveSource(primaryTableKey.value, key))
    .filter(Boolean)
  return [primary, ...extras].filter(Boolean)
})

const canSave = computed(() => {
  if (!props.projectId || !props.ontologyId || !props.className || !props.attributeName) return false
  if (!selectedSources.value.length) return false
  if (mode.value === 'merge' && selectedSources.value.length < 2) return false
  if (mode.value === 'expression' && !String(params.expression || '').trim()) return false
  if (mode.value === 'regex_extract' && !String(params.pattern || '').trim()) return false
  // JSON 取值没有路径就编译不出可执行规则（后端会拒绝），这里先拦住，不让用户存一个跑不了的映射
  if (mode.value === 'json_extract' && !String(params.jsonPath || '').trim()) return false
  if (mode.value === 'ignore' && !String(params.ignoreReason || '').trim()) return false
  if (mode.value === 'llm_structuring' && !String(params.llmInstruction || '').trim()) return false
  if (isEnumLike.value) {
    return enumRows.value.some(row => String(row.sourceValue ?? '').trim())
  }
  return true
})

function targetPayload() {
  return { class_name: props.className, attribute_name: props.attributeName }
}

function buildDefinitions() {
  const sources = selectedSources.value
  const enumObject = {}
  for (const row of enumRows.value) {
    const sourceValue = String(row.sourceValue ?? '').trim()
    if (sourceValue) enumObject[sourceValue] = String(row.targetValue ?? '').trim()
  }
  return buildFieldMappingDefinitions({
    mode: mode.value,
    sources,
    source: sources[0],
    target: needsTarget.value ? targetPayload() : null,
    targets: needsTarget.value ? [] : [targetPayload()],
    separator: params.separator,
    enumMappings: enumObject,
    lookup: isEnumLike.value ? { mapping: enumObject } : {},
    expression: params.expression,
    description: params.description,
    pattern: params.pattern,
    group: params.group,
    jsonPath: params.jsonPath,
    asJson: params.asJson,
    default: params.defaultValue,
    inputFormat: params.inputFormat,
    outputFormat: params.outputFormat,
    emptyValues: params.emptyValues,
    reason: params.ignoreReason,
    llmExtractionProfile: mode.value === 'llm_structuring'
      ? {
        // 以属性为中心时「文本结构化」的输出就固定为当前属性本身：
        // 一个源字段（如对话原文）抽出一个值填进这个属性，不在本页生成别的属性。
        // 需要一次抽取多个属性时走手动建模工作台的批量配置。
        output_contract: {
          target_class: props.className,
          fields: [{
            attribute_name: props.attributeName,
            extraction_instruction: String(params.llmInstruction || '').trim(),
          }],
        },
        extraction_policy: { instruction: String(params.llmInstruction || '').trim() },
      }
      : null,
  })
}

// 本页不再自带保存（避免与弹框底部「保存」重复）：由属性弹框统一提交。
// 对外只暴露"把当前配置组装成定义"，以及"有没有待提交内容"，供弹框与父组件使用。
function pendingDefinitions() {
  if (isKeyedLookup.value || savedKeyedLookup.value || currentModeReason.value || !canSave.value) return []
  const definitions = buildDefinitions()
  return definitions.filter(item => item && item.semantic_mapping?.mapping_type)
}

defineExpose({
  pendingDefinitions,
  /** 用户是不是已经在弹框里选好了来源表 + 来源字段（属性弹框用它判断"要不要显示能否写入的标注"）。 */
  hasSourceSelection: () => !isKeyedLookup.value && Boolean(primaryTableKey.value && primaryFieldKey.value),
})

watch(savedKeyedLookup, lookup => {
  if (lookup) mode.value = 'attribute_keyed_lookup'
}, { immediate: true })

function applySourceSelection(tableName, fieldName, datasourceId = null) {
  if (!tableName) return false
  const matched = allTables.value.find(table => table.tableName === tableName
    && (datasourceId === null || String(table.datasourceId) === String(datasourceId)))
    || allTables.value.find(table => table.tableName === tableName)
  if (!matched) return false
  // 先切数据来源，再选表与字段（表可能属于当前未选中的数据来源）
  datasourceKey.value = matched.datasourceKey
  primaryTableKey.value = matched.key
  const field = matched.fields.find(item => item.fieldName === fieldName)
  primaryFieldKey.value = field?.key || matched.fields[0]?.key || ''
  return true
}

// 已有映射回填：让用户在属性弹框里看到当前映射并直接改
function prefillFromMappings() {
  const rows = Array.isArray(props.existingMappings) ? props.existingMappings : []
  if (!rows.length) {
    // 没有映射定义时，仍按属性自身声明的来源预选（有就显示，没有就留给用户选）
    applySourceSelection(props.defaultSourceTable, props.defaultSourceField)
    return
  }
  const first = rows[0]
  const semantic = first.semantic_mapping && typeof first.semantic_mapping === 'object' ? first.semantic_mapping : {}
  const raw = first.rawDefinition && typeof first.rawDefinition === 'object' ? first.rawDefinition : {}
  const currentMode = String(semantic.mapping_type || raw.mapping_type || first.mappingType || '').trim()
  if (modeOptions.some(option => option.value === currentMode)) mode.value = currentMode
  const sourceFields = Array.isArray(first.source_fields) && first.source_fields.length
    ? first.source_fields
    : (Array.isArray(semantic.source_fields) ? semantic.source_fields : [])
  const firstSource = sourceFields[0] || {}
  const tableName = firstSource.table_name || firstSource.tableName || first.source?.table_name || raw.source?.table_name || ''
  const fieldName = firstSource.field_name || firstSource.fieldName || first.source?.field_name || raw.source?.field_name || ''
  const datasourceId = firstSource.datasource_id ?? firstSource.datasourceId ?? first.source?.datasource_id ?? null
  const applied = applySourceSelection(tableName, fieldName, datasourceId)
  if (!applied) {
    // 映射定义里没带来源（历史数据/仅语义），退回属性自身声明的来源
    applySourceSelection(props.defaultSourceTable, props.defaultSourceField)
  }
  // 多源映射（合并/拼接/兜底）把其余来源字段回填到追加选择里
  const matchedTable = tables.value.find(table => table.key === primaryTableKey.value) || null
  const extraNames = sourceFields.slice(1)
    .map(item => item.field_name || item.fieldName || '')
    .filter(Boolean)
  if (extraNames.length && matchedTable) {
    extraFieldKeys.value = matchedTable.fields
      .filter(field => extraNames.includes(field.fieldName))
      .map(field => field.key)
  }
  if (semantic.separator) params.separator = String(semantic.separator)
  if (semantic.expression) params.expression = String(semantic.expression)
  if (semantic.pattern) params.pattern = String(semantic.pattern)
  if (semantic.json_path) params.jsonPath = String(semantic.json_path)
  if (semantic.default !== undefined && semantic.default !== null) params.defaultValue = String(semantic.default)
  if (semantic.input_format) params.inputFormat = String(semantic.input_format)
  if (semantic.output_format) params.outputFormat = String(semantic.output_format)
  const enumMappings = semantic.enum_mappings || (semantic.lookup && semantic.lookup.mapping) || null
  if (enumMappings && typeof enumMappings === 'object') {
    enumRows.value = Object.entries(enumMappings).map(([sourceValue, targetValue]) => ({
      sourceValue,
      targetValue: String(targetValue ?? ''),
    }))
  }
}

// 依赖两张表：已有映射与来源 Schema。**必须等 Schema 到位再回填**，否则会先按第一张表兜底
// （真机踩到：源表被回填成 af_reason 而不是映射里真正记的 af_customer_service_session）。
watch([() => props.existingMappings, tables], () => {
  prefilling = true
  try {
    ensureDefaultSelection()
    prefillFromMappings()
  } finally {
    prefilling = false
  }
}, { immediate: true, deep: true })

function ensureDefaultSelection() {
  if (!datasourceKey.value && datasourceOptions.value.length) {
    datasourceKey.value = datasourceOptions.value[0].value
  }
  if (primaryTableKey.value) return
  if (!tables.value.length) return
  primaryTableKey.value = tables.value[0].key
}

// 手动切换数据来源时，表与字段跟着重置到该数据来源的第一张表
watch(datasourceKey, () => {
  if (prefilling) return
  const first = tables.value[0] || null
  primaryTableKey.value = first?.key || ''
  primaryFieldKey.value = first?.fields[0]?.key || ''
  extraFieldKeys.value = []
})

watch(primaryTableKey, () => {
  const fields = primaryTable.value?.fields || []
  if (!fields.some(field => field.key === primaryFieldKey.value)) {
    primaryFieldKey.value = fields[0]?.key || ''
  }
  // 回填过程会先设表再设字段/追加字段，这期间不要清空追加选择
  if (!prefilling) extraFieldKeys.value = []
})
</script>

<template>
  <div class="attr-mapping">
    <a-alert
      v-if="!tables.length"
      type="warning"
      show-icon
      :message="$t('当前项目没有可用的来源表')"
      :description="$t('请先在「数据来源」接入并完成结构识别，再回来绑定来源字段。')"
    />

    <template v-else>
      <div class="attr-mapping-row">
        <label class="attr-mapping-field">
          <span>{{ $t('映射方式') }}</span>
          <a-select v-model:value="mode" :options="selectableModeOptions" />
        </label>
        <template v-if="!isKeyedLookup">
        <label class="attr-mapping-field">
          <span>{{ $t('数据来源') }}</span>
          <a-select v-model:value="datasourceKey" :options="datasourceOptions" :placeholder="$t('选择数据来源')" show-search />
        </label>
        <label class="attr-mapping-field">
          <span>{{ $t('源表') }}</span>
          <a-select v-model:value="primaryTableKey" :options="tableOptions" :placeholder="$t('选择源表')" show-search />
        </label>
        <label class="attr-mapping-field">
          <span>{{ $t('源字段') }}</span>
          <a-select v-model:value="primaryFieldKey" :options="fieldOptions" :placeholder="$t('选择源字段')" show-search />
        </label>
        </template>
      </div>

      <WorkbenchAttributeKeyedLookup
        v-if="isKeyedLookup"
        :project-id="projectId"
        :ontology-id="ontologyId"
        :entity-key="className"
        :attribute-key="attributeName"
        :source-schema-tables="sourceSchemaTables"
        :driver-source="driverSource"
        :initial-lookup="savedKeyedLookup"
        :has-existing-mapping="Boolean(existingMappings.length)"
        @saved="emit('saved', $event)"
      />
      <template v-else>
      <!-- 方式说明：告诉用户这个方式做什么；本页不支持的方式明确给原因与去处 -->
      <a-alert
        v-if="currentModeReason"
        type="warning"
        show-icon
        class="attr-mapping-mode-hint"
        :message="$t('「\u007b0\u007d」不在本页配置', [modeOptions.find(item => item.value === mode)?.label || mode])"
        :description="currentModeReason"
      />
      <p v-else-if="currentModeDescription" class="attr-mapping-mode-hint attr-mapping-mode-hint--plain">
        {{ currentModeDescription }}
      </p>

      <p v-if="mode === 'type_cast'" class="attr-mapping-mode-hint attr-mapping-hint-extra"> {{ $t('转换方向：源字段') }} <code>{{ primaryFieldTypeLabel || $t('未知类型') }}</code> {{ $t('→ 属性') }} <code>{{ attributeType || $t('未指定类型') }}</code>{{ $t('。 平台按目标属性类型做确定性转换；源值不是合法数字/日期时会按该字段的处置规则报错或留空，不会静默丢弃。') }} </p>
      <p v-if="mode === 'coalesce'" class="attr-mapping-mode-hint attr-mapping-hint-extra"> {{ $t('「追加源字段」在这里表示**取值优先级**：按你选择的先后顺序取第一个非空值，最后可再给一个兜底默认值。') }} </p>
      <p v-if="mode === 'expression'" class="attr-mapping-mode-hint attr-mapping-hint-extra"> {{ $t('表达式由平台规则引擎在同一目标属性上求值（与手动建模工作台同一套实现），可用') }} <code>{source}</code> {{ $t('引用当前源字段值， 例如') }} <code>upper({source})</code>、<code>{source} * 100</code>{{ $t('。复杂到需要多步时，请到手动建模画布的属性浮框里配置。') }} </p>

      <p v-if="mode === 'json_extract'" class="attr-mapping-mode-hint attr-mapping-hint-extra"> {{ $t('路径写法与同步侧完全一致（同一套算子）：') }} <code>$.a.b</code>、<code>a.b</code>、<code>items[0].id</code>{{ $t('。源值不是合法 JSON 或路径不存在时按下方的缺省值处理，不会静默丢掉整行。') }} </p>

      <div v-if="needsMultipleSources" class="attr-mapping-row">
        <label class="attr-mapping-field attr-mapping-field--wide">
          <span>{{ $t('追加源字段（按选择顺序）') }}</span>
          <a-select
            v-model:value="extraFieldKeys"
            mode="multiple"
            :options="extraFieldOptions"
            :placeholder="$t('合并/拼接/兜底需要多个源字段')"
          />
        </label>
      </div>

      <div v-if="mode === 'merge' || mode === 'concat'" class="attr-mapping-row">
        <label class="attr-mapping-field">
          <span>{{ $t('拼接分隔符') }}</span>
          <a-input v-model:value="params.separator" :placeholder="$t('如 - 或 空格')" />
        </label>
      </div>

      <div v-if="mode === 'date_format'" class="attr-mapping-row">
        <label class="attr-mapping-field">
          <span>{{ $t('来源格式（可空）') }}</span>
          <a-input v-model:value="params.inputFormat" :placeholder="$t('如 yyyyMMdd')" />
        </label>
        <label class="attr-mapping-field">
          <span>{{ $t('目标格式（可空）') }}</span>
          <a-input v-model:value="params.outputFormat" :placeholder="$t('如 yyyy-MM-dd')" />
        </label>
      </div>

      <div v-if="mode === 'null_normalize'" class="attr-mapping-row">
        <label class="attr-mapping-field attr-mapping-field--wide">
          <span>{{ $t('视为空值的字面量（逗号分隔）') }}</span>
          <a-input v-model:value="params.emptyValues" :placeholder="$t('如 NULL,/,N/A,-')" />
        </label>
      </div>

      <div v-if="mode === 'expression'" class="attr-mapping-row">
        <label class="attr-mapping-field attr-mapping-field--wide">
          <span>{{ $t('表达式') }}</span>
          <a-input v-model:value="params.expression" :placeholder="$t('如 amount * 100')" />
        </label>
        <label class="attr-mapping-field attr-mapping-field--wide">
          <span>{{ $t('转换说明（可空）') }}</span>
          <a-input v-model:value="params.description" :placeholder="$t('给同事实看的说明')" />
        </label>
      </div>

      <div v-if="mode === 'regex_extract'" class="attr-mapping-row">
        <label class="attr-mapping-field">
          <span>{{ $t('正则表达式') }}</span>
          <a-input v-model:value="params.pattern" :placeholder="$t('如 ([0-9]\u007b11\u007d)')" />
        </label>
        <label class="attr-mapping-field">
          <span>{{ $t('提取分组') }}</span>
          <a-select v-model:value="params.group">
            <a-select-option :value="0">{{ $t('完整匹配') }}</a-select-option>
            <a-select-option :value="1">{{ $t('第 1 个分组') }}</a-select-option>
            <a-select-option :value="2">{{ $t('第 2 个分组') }}</a-select-option>
            <a-select-option :value="3">{{ $t('第 3 个分组') }}</a-select-option>
          </a-select>
        </label>
        <label class="attr-mapping-field">
          <span>{{ $t('未匹配默认值（可空）') }}</span>
          <a-input v-model:value="params.defaultValue" :placeholder="$t('如 未知')" />
        </label>
      </div>

      <div v-if="mode === 'json_extract'" class="attr-mapping-row">
        <label class="attr-mapping-field">
          <span>{{ $t('JSON 路径（必填）') }}</span>
          <a-input v-model:value="params.jsonPath" :placeholder="$t('如 $.user.name 或 items[0].id')" />
        </label>
        <label class="attr-mapping-field">
          <span>{{ $t('取值对象/数组时序列化为 JSON 文本') }}</span>
          <a-switch v-model:checked="params.asJson" />
        </label>
        <label class="attr-mapping-field">
          <span>{{ $t('取不到时的缺省值（可空）') }}</span>
          <a-input v-model:value="params.defaultValue" :placeholder="$t('如 未知')" />
        </label>
      </div>

      <div v-if="isEnumLike" class="attr-mapping-block">
        <div class="attr-mapping-block-title">
          {{ $t('\u007b0\u007d：源值 → 目标值', [mode === 'enum_map' ? $t('枚举映射') : $t('查表映射')]) }} </div>
        <div v-for="(row, index) in enumRows" :key="index" class="attr-mapping-enum-row">
          <a-input v-model:value="row.sourceValue" :placeholder="$t('源值')" />
          <span>→</span>
          <a-input v-model:value="row.targetValue" :placeholder="$t('目标值')" />
          <a-button type="link" danger :disabled="enumRows.length === 1" @click="enumRows.splice(index, 1)">{{ $t('删除') }}</a-button>
        </div>
        <a-button size="small" @click="enumRows.push({ sourceValue: '', targetValue: '' })">{{ $t('+ 添加映射') }}</a-button>
      </div>

      <div v-if="mode === 'ignore'" class="attr-mapping-row">
        <label class="attr-mapping-field attr-mapping-field--wide">
          <span>{{ $t('忽略原因（必填，会留痕）') }}</span>
          <a-input v-model:value="params.ignoreReason" :placeholder="$t('如 技术字段，不建模')" />
        </label>
      </div>

      <!-- 文本结构化在本页不可选（见 batchFieldMappingBuilder.attributeEditorUnsupportedModes）：
           后端 SemanticExtractionProfile 需要建模阶段的证据字段，简易表单存不进去。
           这里保留「输出固定为当前属性」的单输出形态，供将来放开时直接用。 -->
      <div v-if="mode === 'llm_structuring'" class="attr-mapping-block">
        <div class="attr-mapping-block-title">{{ $t('文本结构化：从源字段抽取本属性的值') }}</div>
        <p class="attr-mapping-hint attr-mapping-hint--block"> {{ $t('输出属性固定为当前属性') }} <code>{{ attributeName }}</code> {{ $t('（\u007b0\u007d）；需要一次抽取多个属性时请到「手动建模工作台 → 字段映射」批量配置。', [attributeLabel || attributeName]) }} </p>
        <label class="attr-mapping-field attr-mapping-field--wide">
          <span>{{ $t('抽取要求') }}</span>
          <a-textarea
            v-model:value="params.llmInstruction"
            :auto-size="{ minRows: 2, maxRows: 4 }"
            :placeholder="$t('如 从对话原文中抽取客户诉求与情绪')"
          />
        </label>
      </div>

      <!-- 用户 2026-10-10：这里原先还有「重置为本属性当前映射」+ 一段"共 N 条待提交映射…"的长说明，
           在读属性弹框里看不懂、也冗余（保存语义由弹框底部的「保存」承担），一并去掉。
           通用映射仍随属性一并保存。 -->
      </template>
    </template>
  </div>
</template>

<style scoped>
.attr-mapping { display: flex; flex-direction: column; gap: 12px; }

.attr-mapping-row { display: flex; flex-wrap: wrap; gap: 12px; }
.attr-mapping-field { display: flex; flex-direction: column; gap: 4px; flex: 1 1 180px; min-width: 0; }
.attr-mapping-field--wide { flex: 1 1 320px; }
.attr-mapping-field > span { color: #64748b; font-size: 12px; }

.attr-mapping-block {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 10px 12px;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
}

.attr-mapping-block-title { color: #374151; font-size: 12px; font-weight: 600; }
.attr-mapping-enum-row { display: flex; align-items: center; gap: 8px; }
.attr-mapping-enum-row > span { color: #94a3b8; }

.attr-mapping-hint { color: #94a3b8; font-size: 12px; line-height: 1.5; }

/* ── 方式说明（"这个方式做什么"）也是**解释性文字**，统一淡化 ─────────────────
   用户 2026-10-14：「像这些提示语，不应该是黑色的正常的字体，需要淡化」。
   量测：`.attr-mapping-mode-hint` / `--plain` / `.attr-mapping-hint-extra` 这几个类
   **本来一条样式都没有**（只有 `.attr-mapping-hint` 有），所以它们一直按正文色渲染。
   注意：`.attr-mapping-mode-hint` 也挂在 `a-alert`（"本页不支持该方式"）上，
   那个要保留告警配色 ⇒ 这里只给两个 `<p>` 变体上色，不动 alert。 */
.attr-mapping-mode-hint--plain,
.attr-mapping-hint-extra {
  margin: 6px 0 0;
  color: #94a3b8;
  font-size: 12px;
  line-height: 1.55;
}

/* 说明里的 `code`（字段名/类型/写法示例）比正文再亮一点点，免得和灰字糊在一起 */
.attr-mapping-hint code,
.attr-mapping-hint-extra code,
.attr-mapping-mode-hint--plain code {
  padding: 0 4px;
  border-radius: 4px;
  background: #f1f5f9;
  color: #64748b;
  font-size: 11.5px;
}
</style>
