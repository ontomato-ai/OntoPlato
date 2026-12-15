<template>
  <div class="inspector-mapping-flow">
    <div
      v-if="rows.length"
      class="mapping-flow-filters"
      :aria-label="$t('字段映射快捷筛选')"
    >
      <button
        v-for="option in mappingFilterOptions"
        :key="option.key"
        type="button"
        :class="{ active: activeFilter === option.key }"
        @click="activeFilter = option.key"
      >
        <span>{{ option.label }}</span>
        <i>{{ countRowsByFilter(option.key) }}</i>
      </button>
    </div>

    <div
      v-for="row in filteredRows"
      :key="row.mappingId || row.rawDefinitionId || row.name"
      class="mapping-flow-card"
    >
      <div class="mapping-flow-card-head">
        <div class="mapping-flow-title">
          <i
            class="mapping-flow-kind-chip"
            :class="`mapping-flow-kind-chip--${resolveMappingKind(row)}`"
          >
            {{ resolveMappingKindTitle(row) }}
          </i>
        </div>
        <div class="mapping-flow-actions">
          <!-- 2026-11-07：删除这条字段映射。此前平台没有删除入口，撤销错误映射只能覆盖成
               「忽略源字段」或删属性，AI/用户的操作都不闭环。 -->
          <a-tooltip :title="$t('删除这条映射')">
            <button
              type="button"
              class="mapping-flow-danger"
              :aria-label="$t('删除这条映射')"
              @click="$emit('delete-mapping', row)"
            >
              <DeleteOutlined />
            </button>
          </a-tooltip>
        </div>
      </div>

      <div class="mapping-flow-path mapping-flow-compact-line">
        <div class="mapping-flow-field mapping-flow-field--source">
          <span>{{ isCreatedMapping(row) ? $t('来源') : $t('来源字段') }}</span>
          <strong>{{ compactSourceText(row) }}</strong>
          <em
            v-if="sourceFieldsForRow(row).length > 1"
            class="mapping-flow-field-count"
          >
            {{ $t('\u007b0\u007d 个字段', [sourceFieldsForRow(row).length]) }} </em>
        </div>
        <span>{{ resolveArrowLabel(row) }}</span>
        <div class="mapping-flow-field mapping-flow-field--target">
          <span>{{ $t('本体属性') }}</span>
          <strong>{{ compactTargetText(row) }}</strong>
          <em
            v-if="targetFieldsForRow(row).length > 1"
            class="mapping-flow-field-count"
          >
            {{ $t('\u007b0\u007d 个属性', [targetFieldsForRow(row).length]) }} </em>
        </div>
      </div>

      <div
        v-if="sourceFieldsForRow(row).length > 1"
        class="mapping-flow-source-list"
      >
        <span
          v-for="field in sourceFieldsForRow(row).slice(0, 3)"
          :key="field.key"
        >
          {{ field.title }}
        </span>
      </div>

      <div class="mapping-flow-rule-line">
        <span>{{ $t('规则') }}</span>
        <p>{{ resolveTransformSummary(row) }}</p>
      </div>

    </div>

    <p
      v-if="!filteredRows.length"
      class="inspector-note"
    >
      {{ rows.length ? $t('当前筛选下暂无字段映射。') : $t('暂无映射明细') }}
    </p>
  </div>
</template>

<script setup>
import { computed, ref } from 'vue'
import { DeleteOutlined } from '@ant-design/icons-vue'
import {
  isInternalMappingRuleToken,
  mappingTypeDisplayLabel,
  resolveMappingPresentation,
} from './workbenchMappingUtils'
import { t } from '@/i18n'

const props = defineProps({
  rows: {
    type: Array,
    default: () => [],
  },
  objectName: {
    type: String,
    default: '',
  },
})

defineEmits(['delete-mapping'])

const activeFilter = ref('all')
const mappingFilterOptions = [
  { key: 'all', label: t('全部') },
  { key: 'unmapped', label: t('未映射') },
  { key: 'identity', label: t('身份规则') },
  { key: 'missing-rule', label: t('规则缺失') },
]

const filteredRows = computed(() => props.rows.filter(row => matchesFilter(row, activeFilter.value)))

function resolveMappingKind(row = {}) {
  const presentation = resolveRowMappingPresentation(row)
  if (presentation.isIdentity) return 'identity'
  const type = presentation.mappingType
  if (['field_ignore', 'field_delete'].includes(type) || presentation.statusKey === 'ignored') return 'ignored'
  if (['merge', 'merged', 'concat', 'combine', 'many_to_one'].includes(type)) return 'merge'
  if (['split', 'one_to_many'].includes(type)) return 'split'
  if (['llm_structuring', 'text_structuring'].includes(type)) return 'llm'
  if (['created', 'compute', 'new'].includes(type) || isCreatedSource(row)) return 'created'
  return 'direct'
}

function resolveRowMappingPresentation(row = {}) {
  return row.mappingPresentation
    || row.rawDefinition?.mappingPresentation
    || resolveMappingPresentation(
      row.rawDefinition || row,
      row,
    )
}

function isMergeMapping(row = {}) {
  return resolveMappingKind(row) === 'merge'
}

function isSplitMapping(row = {}) {
  return resolveMappingKind(row) === 'split'
}

function isCreatedMapping(row = {}) {
  return resolveMappingKind(row) === 'created'
}

function resolveMappingKindTitle(row = {}) {
  if (isMergeMapping(row)) return t('多源合并')
  if (isSplitMapping(row)) return t('字段拆分')
  if (resolveMappingKind(row) === 'llm') return t('文本结构化')
  if (isCreatedMapping(row)) return t('新建属性')
  if (resolveMappingKind(row) === 'identity') return t('身份规则')
  if (resolveMappingKind(row) === 'ignored') return t('忽略字段')
  return resolveRowMappingPresentation(row).mappingTypeLabel || t('直接映射')
}

function resolveArrowLabel(row = {}) {
  if (isMergeMapping(row)) return t('合并')
  if (isSplitMapping(row)) return t('拆分')
  if (resolveMappingKind(row) === 'llm') return t('抽取')
  if (isCreatedMapping(row)) return t('新建')
  if (resolveMappingKind(row) === 'identity') return t('生成主键')
  if (resolveMappingKind(row) === 'ignored') return t('忽略')
  return t('映射')
}

function sourceFieldsForRow(row = {}) {
  const rawFields = row.sourceFields?.length
    ? row.sourceFields
    : (row.rawDefinition?.source_fields?.length ? row.rawDefinition.source_fields : [row.rawDefinition?.source || row.source].filter(Boolean))
  const fields = rawFields
    .map((field, index) => normalizeSourceField(field, index))
    .filter(field => field.title && field.title !== '__created__')
  if (fields.length) return fields
  const source = resolveSourceLabel(row)
  return source && source !== '未绑定来源字段'
    ? [{ key: `source-label-${row.name || source}`, title: source, subtitle: t('来源字段') }]
    : [{ key: `source-empty-${row.name || 'empty'}`, title: t('未绑定来源字段'), subtitle: t('需要补齐来源或标记为新建属性') }]
}

function targetFieldsForRow(row = {}) {
  const raw = row.rawDefinition || {}
  const targets = Array.isArray(row.targetFields) && row.targetFields.length
    ? row.targetFields
    : (Array.isArray(raw.target_fields) && raw.target_fields.length ? raw.target_fields : [raw.target || row].filter(Boolean))
  return targets.map((target, index) => normalizeTargetField(target, row, index)).filter(field => field.title)
}

function compactSourceText(row = {}) {
  if (isCreatedMapping(row)) return t('无源字段')
  return compactFieldText(sourceFieldsForRow(row))
}

function compactTargetText(row = {}) {
  return compactFieldText(targetFieldsForRow(row))
}

function compactFieldText(fields = []) {
  const visibleFields = fields.filter(field => field.title)
  if (!visibleFields.length) return '-'
  const first = visibleFields[0].title
  return visibleFields.length > 1 ? t('{0} 等 {1} 项', [first, visibleFields.length]) : first
}

function normalizeSourceField(field = {}, index = 0) {
  if (typeof field === 'string') {
    return { key: `${field}-${index}`, title: field, subtitle: t('来源字段') }
  }
  const datasourceName = field.datasourceName || field.datasource_name || ''
  const tableName = field.tableName || field.table_name || field.source_table || ''
  const fieldName = field.fieldName || field.field_name || field.source_field || field.column_name || field.name || ''
  const fieldAlias = field.fieldAlias || field.field_comment || field.comment || field.alias || ''
  return {
    key: `${datasourceName}-${tableName}-${fieldName}-${index}`,
    title: fieldAlias ? `${fieldAlias}（${fieldName}）` : fieldName,
    subtitle: [datasourceName, tableName].filter(Boolean).join(' / ') || t('来源字段'),
  }
}

function normalizeTargetField(target = {}, row = {}, index = 0) {
  const className = target.targetClass || target.class_name || row.targetClass || ''
  const attrName = target.targetAttr || target.attribute_name || row.targetAttribute || row.name || ''
  const attrAlias = target.targetAlias || target.attribute_alias || row.attributeAlias || row.alias || ''
  const title = attrAlias ? `${attrAlias}（${attrName}）` : attrName
  return {
    key: `${className}-${attrName}-${index}`,
    title: title || row.targetLabel || `${props.objectName}.${row.alias || row.name}`,
    subtitle: className || props.objectName || t('本体属性'),
  }
}

function resolveSourceLabel(row = {}) {
  return row.sourceLabel || (row.ontology && row.ontology !== '新建属性/未绑定源字段' ? row.ontology : t('未绑定来源字段'))
}

function isCreatedSource(row = {}) {
  const source = String(row.ontology || row.sourceLabel || '')
  return source.includes('新建属性') || source.includes('未绑定源字段')
}

function isUnmappedRow(row = {}) {
  const status = String(row.status || '')
  const ontology = String(row.ontology || '')
  return status.includes('未映射')
    || status.includes('待补')
    || ontology === '新建属性/未绑定源字段'
    || !row.targetLabel && !row.ontology
}

function isInternalMappingToken(value) {
  return isInternalMappingRuleToken(value)
}

function mappingTypeText(value) {
  return mappingTypeDisplayLabel(value, '')
}

function resolveRuleText(row = {}) {
  const presentation = resolveRowMappingPresentation(row)
  if (presentation.statusKey === 'ignored') return t('已标记忽略')
  if (presentation.statusKey === 'missing' || presentation.statusKey === 'incomplete') {
    return presentation.statusLabel
  }
  const candidates = [
    row.executionRule,
    row.mappingRules,
    row.detail,
    row.mappingType,
    row.operationLabel,
  ]
  const value = candidates.find(item => String(item || '').trim())
  if (isInternalMappingToken(value)) return mappingTypeText(value)
  if (String(value || '').trim()) return value
  if (isUnmappedRow(row)) return t('暂无规则，需要补齐映射目标或标记为不参与建模。')
  return mappingTypeText(presentation.mappingType) || t('直接映射')
}

function resolveTransformSummary(row = {}) {
  const presentation = resolveRowMappingPresentation(row)
  if (presentation.statusKey === 'ignored') {
    return t('该来源字段已明确标记为忽略，不进入可执行映射规则。')
  }
  if (presentation.statusKey === 'missing' || presentation.statusKey === 'incomplete') {
    return presentation.statusLabel
  }
  const raw = row.rawDefinition || {}
  const semantic = raw.semantic_mapping || {}
  const description = row.executionRule || row.mappingRules || raw.rule_summary || semantic.transform_description || row.detail || ''
  if (description) return description
  return resolveRuleText(row)
}

function resolveRuleStatus(row = {}) {
  const presentation = resolveRowMappingPresentation(row)
  if (isUnmappedRow(row) && !presentation.hasMapping) return t('规则缺失')
  return presentation.statusLabel
}

function matchesFilter(row = {}, key = 'all') {
  if (key === 'all') return true
  if (key === 'unmapped') return isUnmappedRow(row)
  const presentation = resolveRowMappingPresentation(row)
  if (key === 'identity') return presentation.isIdentity
  if (key === 'missing-rule') return ['missing', 'incomplete'].includes(presentation.statusKey)
  return true
}

function countRowsByFilter(key) {
  return props.rows.filter(row => matchesFilter(row, key)).length
}
</script>

<style scoped>
.inspector-mapping-flow {
  display: flex;
  flex-direction: column;
  gap: 8px;
  margin-top: 10px;
}

.mapping-flow-filters {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-bottom: 2px;
}

.mapping-flow-filters button {
  height: 24px;
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 0 8px;
  border: 1px solid #e2e8f0;
  border-radius: 999px;
  background: #fff;
  color: #64748b;
  cursor: pointer;
  font-size: 12px;
  line-height: 22px;
}

.mapping-flow-filters button.active,
.mapping-flow-filters button:hover {
  border-color: #c7d2fe;
  background: #eef2ff;
  color: #4f46e5;
}

.mapping-flow-filters i {
  min-width: 16px;
  height: 16px;
  padding: 0 5px;
  border-radius: 999px;
  background: rgba(100, 116, 139, .12);
  color: inherit;
  font-size: 10px;
  font-style: normal;
  font-weight: 700;
  line-height: 16px;
  text-align: center;
}

.mapping-flow-card {
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 11px 12px;
  border: 1px solid #e2e8f0;
  border-radius: 9px;
  background: #fff;
}

.mapping-flow-card-head {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 10px;
}

.mapping-flow-title {
  min-width: 0;
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
}

.mapping-flow-kind-chip {
  flex: none;
  max-width: 112px;
  padding: 1px 8px;
  border-radius: 999px;
  background: #f1f5f9;
  color: #475569;
  font-size: 11px;
  font-style: normal;
  font-weight: 700;
  line-height: 18px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.mapping-flow-kind-chip--merge {
  background: #e0f2fe;
  color: #0369a1;
}

.mapping-flow-kind-chip--split {
  background: #f3e8ff;
  color: #7e22ce;
}

.mapping-flow-kind-chip--created {
  background: #fef3c7;
  color: #92400e;
}

.mapping-flow-kind-chip--identity {
  background: #dcfce7;
  color: #047857;
}

.mapping-flow-kind-chip--direct {
  background: #eef2ff;
  color: #4f46e5;
}

.mapping-flow-kind-chip--llm {
  background: #ecfeff;
  color: #0e7490;
}

.mapping-flow-kind-chip--ignored {
  background: #f1f5f9;
  color: #64748b;
}

.mapping-flow-actions {
  flex: none;
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 2px;
  border: 1px solid #eef2f7;
  border-radius: 8px;
  background: #f8fafc;
}

.mapping-flow-actions button {
  width: 26px;
  height: 26px;
  display: inline-grid;
  place-items: center;
  border: 0;
  border-radius: 6px;
  background: transparent;
  color: #64748b;
  cursor: pointer;
}

.mapping-flow-actions button:hover {
  background: #eef2ff;
  color: #4f46e5;
}

.mapping-flow-actions .mapping-flow-danger:hover {
  background: #fef2f2;
  color: #dc2626;
}

.mapping-flow-actions svg {
  width: 15px;
  height: 15px;
}

.mapping-flow-path {
  min-width: 0;
  display: grid;
  grid-template-columns: minmax(0, 1fr) 42px minmax(0, 1fr);
  gap: 8px;
  align-items: stretch;
}

.mapping-flow-field {
  min-width: 0;
  min-height: 46px;
  display: grid;
  align-content: center;
  gap: 3px;
  padding: 7px 9px;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  background: #fff;
}

.mapping-flow-field--source {
  background: #f8fafc;
}

.mapping-flow-field--target {
  background: #f8fbff;
}

.mapping-flow-field > span {
  color: #94a3b8;
  font-size: 10px;
  font-weight: 700;
  line-height: 14px;
}

.mapping-flow-field strong {
  min-width: 0;
  color: #0f172a;
  font-size: 12px;
  font-weight: 800;
  line-height: 16px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.mapping-flow-field-count {
  justify-self: start;
  padding: 0 6px;
  border-radius: 999px;
  background: #e0f2fe;
  color: #0369a1;
  font-size: 10px;
  font-style: normal;
  font-weight: 700;
  line-height: 16px;
}

.mapping-flow-compact-line > span {
  align-self: center;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-width: 38px;
  height: 22px;
  border-radius: 999px;
  background: #eef2ff;
  color: #4f46e5;
  font-size: 10px;
  font-weight: 800;
}

.mapping-flow-source-list {
  display: flex;
  flex-wrap: wrap;
  gap: 5px;
  min-width: 0;
}

.mapping-flow-source-list span {
  max-width: 100%;
  min-width: 0;
  padding: 1px 6px;
  border-radius: 999px;
  background: #f1f5f9;
  color: #475569;
  font-size: 10px;
  font-weight: 600;
  line-height: 17px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.mapping-flow-rule-line {
  min-width: 0;
  display: flex;
  align-items: baseline;
  gap: 6px;
}

.mapping-flow-rule-line span {
  flex: none;
  color: #64748b;
  font-size: 11px;
  line-height: 16px;
  white-space: nowrap;
}

.mapping-flow-rule-line p {
  min-width: 0;
  margin: 0;
  color: #334155;
  font-size: 11px;
  font-weight: 600;
  line-height: 16px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.inspector-note {
  margin: 0;
  color: #64748b;
  font-size: 12px;
  line-height: 20px;
}
</style>
