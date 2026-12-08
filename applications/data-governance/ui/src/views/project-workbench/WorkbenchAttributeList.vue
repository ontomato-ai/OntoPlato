<template>
  <div class="inspector-attribute-list">
    <div
      v-for="row in rows"
      :key="row.name"
      class="attribute-list-row"
    >
      <div class="attribute-list-main">
        <div class="attribute-list-title">
          <strong>{{ row.alias || row.name }}</strong>
          <span
            v-if="row.alias && row.alias !== row.name"
            class="attribute-list-code"
          >
            {{ row.name }}
          </span>
          <i class="attribute-list-type">{{ row.type || '-' }}</i>
        </div>
        <div class="attribute-list-mapping">
          <div class="attribute-list-source-line">
            <span class="attribute-list-source-label">{{ $t('来源字段') }}</span>
            <template v-if="sourceFieldTokens(row).length">
              <template
                v-for="field in sourceFieldTokens(row)"
                :key="`${field.tableName}-${field.fieldName}`"
              >
                <a-tooltip
                  :title="$t('\u007b0\u007d（点击查看该表）', [field.tableName])"
                  placement="top"
                >
                  <button
                    type="button"
                    class="attribute-list-source-token attribute-list-source-token--table"
                    @click="$emit('source-field-click', { row, tableName: field.tableName })"
                  >
                    {{ field.tableName }}
                  </button>
                </a-tooltip>
                <span class="attribute-list-source-dot">.</span>
                <a-tooltip :title="`${field.tableName}.${field.fieldName}`" placement="top">
                  <button
                    type="button"
                    class="attribute-list-source-token attribute-list-source-token--field"
                    @click="$emit('source-field-click', { row, tableName: field.tableName, fieldName: field.fieldName })"
                  >
                    {{ field.fieldName }}
                  </button>
                </a-tooltip>
              </template>
              <em
                v-if="sourceFieldHiddenCount(row)"
                class="attribute-list-source-more"
              >
                +{{ sourceFieldHiddenCount(row) }}
              </em>
            </template>
            <strong v-else class="attribute-list-source-empty">{{ compactSourceLabel(row) }}</strong>
          </div>
          <!-- 映射类型与规则状态统一另起一行（不再有时在右侧、有时换行），并按映射方式着色区分 -->
          <div class="attribute-list-rule-line">
            <i
              v-for="tag in ruleTags(row)"
              :key="tag.text"
              class="attribute-list-rule-tag"
              :class="[
                `attribute-list-rule-tag--${tag.kind}`,
                { 'attribute-list-rule-tag--warning': tag.warning, 'is-inherited': tag.inherited },
              ]"
            >
              {{ tag.text }}
            </i>
          </div>
        </div>
      </div>
      <div class="attribute-list-actions">
        <a-tooltip :title="$t('编辑属性')">
          <a-button
            size="small"
            shape="circle"
            @click="$emit('row-action', { key: 'edit-attribute', label: $t('编辑') }, row)"
          >
            <EditOutlined />
          </a-button>
        </a-tooltip>
        <a-tooltip :title="$t('删除属性')">
          <a-button
            size="small"
            shape="circle"
            danger
            @click="$emit('row-action', { key: 'delete-attribute', label: $t('删除') }, row)"
          >
            <DeleteOutlined />
          </a-button>
        </a-tooltip>
      </div>
    </div>
    <p
      v-if="!rows.length"
      class="inspector-note"
    > {{ $t('暂无属性') }} </p>
  </div>
</template>

<script setup>
import { DeleteOutlined, EditOutlined } from '@ant-design/icons-vue'
import {
  mappingTypeDisplayLabel,
  resolveMappingPresentation,
} from './workbenchMappingUtils'
import { t } from '@/i18n'

defineProps({
  rows: {
    type: Array,
    default: () => [],
  },
})

defineEmits(['row-action', 'source-field-click'])

function resolveMappingKind(row = {}) {
  const presentation = resolveRowMappingPresentation(row)
  if (presentation.isIdentity) return 'identity'
  const type = presentation.mappingType
  if (['field_ignore', 'field_delete'].includes(type) || presentation.statusKey === 'ignored') return 'ignored'
  if (['merge', 'merged', 'concat', 'combine', 'many_to_one'].includes(type)) return 'merge'
  if (['split', 'one_to_many'].includes(type)) return 'split'
  if (['created', 'compute', 'new'].includes(type) || compactSourceLabel(row) === '未绑定来源字段') return 'created'
  return type || 'direct'
}

function resolveRowMappingPresentation(row = {}) {
  return row.mappingPresentation
    || row.rawDefinition?.mappingPresentation
    || resolveMappingPresentation(row.rawDefinition || row, row)
}

function resolveMappingKindTitle(row = {}) {
  const kind = resolveMappingKind(row)
  const labels = {
    merge: t('多源合并'),
    split: t('字段拆分'),
    created: t('新建字段'),
    identity: t('身份规则'),
    direct: t('直接映射'),
    ignored: t('忽略字段'),
  }
  return labels[kind] || resolveRowMappingPresentation(row).mappingTypeLabel || mappingTypeDisplayLabel(row.mappingType, t('直接映射'))
}

function resolveRuleStatus(row = {}) {
  return resolveRowMappingPresentation(row).statusLabel
}

function ruleTags(row = {}) {
  const kind = resolveMappingKind(row)
  const kindTitle = resolveMappingKindTitle(row)
  const ruleStatus = resolveRuleStatus(row)
  // 第一个标签永远表示"映射方式"（按 kind 着色），第二个标签才是"规则状态"，
  // 这样同一种映射方式在不同行上位置一致，特殊方式（合并/拆分/结构化等）一眼能区分。
  const tags = []
  if (kindTitle) tags.push({ text: kindTitle, kind, warning: false })
  // 映射类型与规则状态相同时（如「直接映射」既是类型又是状态），只展示一次。
  if (ruleStatus && ruleStatus !== kindTitle) {
    tags.push({
      text: ruleStatus,
      kind: 'status',
      warning: ruleStatus.includes('缺失') || ruleStatus.includes('不完整') || ruleStatus.includes('未配置'),
    })
  }
  // 已锁定的属性也要在浮框里看得见（用户 2026-10-14：「已锁定的对象、属性、业务域…
  // 是否应该在画布、浮框中也有所显示？」）。文案与判定来自 `workbenchOntologyLocks.js`，
  // 与左侧资源树的「已锁定 / 随上级锁」同一份。
  if (row.locked) {
    tags.push({
      text: row.lockSummary || t('已锁定'),
      kind: 'locked',
      warning: false,
      // 随上级锁（域/对象）用浅灰、自身锁用靛蓝 —— 与树上的两颗胶囊一致
      inherited: Boolean(row.lockScope) && row.lockScope !== 'self',
    })
  }
  return tags
}

function compactSourceLabel(row = {}) {
  const source = String(row.sourceLabel || row.ontology || '').trim()
  if (!source || source === '新建属性/未绑定源字段') return t('未绑定来源字段')
  const parts = source.split(/[、,，]/).map(item => item.trim()).filter(Boolean)
  if (parts.length <= 1) return parts[0] || source
  return t('{0} 等 {1} 项', [parts[0], parts.length])
}

function normalizeSourceField(field = {}) {
  return {
    tableName: String(field.tableName || field.table_name || field.table || '').trim(),
    fieldName: String(field.fieldName || field.field_name || field.name || '').trim(),
  }
}

function uniqueSourceFields(fields = []) {
  const seen = new Set()
  return fields
    .map(normalizeSourceField)
    .filter(field => {
      if (!field.tableName || !field.fieldName) return false
      const key = `${field.tableName.toLowerCase()}::${field.fieldName.toLowerCase()}`
      if (seen.has(key)) return false
      seen.add(key)
      return true
    })
}

function collectSourceFields(row = {}) {
  const explicit = Array.isArray(row.sourceFields) ? row.sourceFields : []
  const fields = uniqueSourceFields(explicit)
  if (fields.length) return fields
  const source = String(row.sourceLabel || row.ontology || '').trim()
  if (!source || source === '新建属性/未绑定源字段') return []
  return uniqueSourceFields(source
    .split(/[、,，]/)
    .map(item => item.trim())
    .filter(Boolean)
    .map(item => {
      const [tableName, ...fieldParts] = item.split('.')
      return {
        tableName,
        fieldName: fieldParts.join('.'),
      }
    }))
}

function sourceFieldTokens(row = {}) {
  return collectSourceFields(row).slice(0, 1)
}

function sourceFieldHiddenCount(row = {}) {
  return Math.max(0, collectSourceFields(row).length - 1)
}
</script>

<style scoped>
.inspector-attribute-list {
  display: block;
  margin-top: 6px;
  border-top: 1px solid #e2e8f0;
}

.attribute-list-row {
  min-width: 0;
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto;
  gap: 8px;
  align-items: center;
  padding: 7px 4px;
  border: 0;
  border-bottom: 1px solid #e8edf3;
  border-radius: 0;
  background: transparent;
  transition: background-color .14s ease;
}

.attribute-list-row:hover {
  background: #f8fafc;
}

.attribute-list-main {
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.attribute-list-title {
  min-width: 0;
  display: flex;
  align-items: center;
  gap: 6px;
  overflow: hidden;
}

.attribute-list-type {
  flex: none;
  padding: 0 5px;
  border-radius: 4px;
  background: #f1f5f9;
  color: #64748b;
  font-size: 10px;
  font-style: normal;
  line-height: 17px;
}

.attribute-list-main strong {
  min-width: 0;
  color: #0f172a;
  font-size: 13px;
  font-weight: 600;
  line-height: 18px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.attribute-list-code {
  min-width: 0;
  overflow: hidden;
  color: #64748b;
  font-size: 11px;
  line-height: 16px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.attribute-list-mapping {
  min-width: 0;
  /* 来源字段与映射标签各占一行：位置固定，不会出现"有时在右、有时换行"的错位 */
  display: flex;
  flex-direction: column;
  align-items: stretch;
  gap: 3px;
  color: #64748b;
  font-size: 11px;
  line-height: 16px;
}

.attribute-list-source-line {
  display: flex;
  align-items: center;
  gap: 4px;
  /* 允许换行：来源表名不再被压掉看不见（不同表/多来源时换行显示完整表名） */
  flex-wrap: wrap;
  min-width: 0;
}

.attribute-list-source-label {
  flex: none;
  color: #94a3b8;
  font-size: 11px;
  line-height: 16px;
}

.attribute-list-source-empty {
  min-width: 0;
  color: #b45309;
  font-size: 11px;
  font-weight: 600;
  line-height: 16px;
}

.attribute-list-rule-line {
  display: flex;
  align-items: center;
  gap: 4px;
  flex-wrap: wrap;
}

.attribute-list-mapping span {
  flex: none;
  color: #94a3b8;
  font-size: 11px;
  line-height: 16px;
}

.attribute-list-source-token {
  min-width: 0;
  /* 表名/字段名完整展示（去掉了固定宽度截断与省略号），过长时由整行换行兜住 */
  max-width: 100%;
  padding: 0;
  border: 0;
  background: transparent;
  color: #475569;
  cursor: pointer;
  font-size: 11px;
  font-weight: 700;
  line-height: 16px;
  white-space: nowrap;
}

.attribute-list-source-token:hover {
  color: #4f46e5;
  text-decoration: underline;
  text-underline-offset: 2px;
}

.attribute-list-source-token--table {
  color: #334155;
}

.attribute-list-source-token--field {
  color: #4f46e5;
}

.attribute-list-source-dot,
.attribute-list-mapping em {
  color: #94a3b8;
  font-size: 11px;
  font-style: normal;
  line-height: 16px;
}

.attribute-list-source-more {
  flex: none;
  padding: 0 5px;
  border-radius: 999px;
  background: #f8fafc;
  color: #64748b !important;
  font-weight: 700;
}

.attribute-list-mapping strong {
  min-width: 0;
  max-width: 100%;
  color: #475569;
  font-size: 11px;
  font-weight: 600;
  line-height: 16px;
}

.attribute-list-mapping i,
.attribute-list-rule-tag {
  flex: none;
  padding: 1px 6px;
  border-radius: 999px;
  background: #eef2ff;
  color: #4f46e5;
  font-size: 10px;
  font-style: normal;
  font-weight: 700;
  line-height: 16px;
  white-space: nowrap;
}

/* ── 按映射方式着色：特殊映射方式一眼可区分（不再都是一样的灰蓝标签） ── */
.attribute-list-rule-tag--direct { background: #eef2ff; color: #4f46e5; }
.attribute-list-rule-tag--identity { background: #ecfdf5; color: #047857; }
.attribute-list-rule-tag--merge { background: #ecfeff; color: #0e7490; }
.attribute-list-rule-tag--split { background: #fff1f2; color: #be123c; }
.attribute-list-rule-tag--created { background: #f1f5f9; color: #475569; }
.attribute-list-rule-tag--ignored { background: #f8fafc; color: #94a3b8; }
.attribute-list-rule-tag--type_cast { background: #e0f2fe; color: #0369a1; }
.attribute-list-rule-tag--date_format { background: #f5f3ff; color: #6d28d9; }
.attribute-list-rule-tag--enum_map,
.attribute-list-rule-tag--enum_mapping,
.attribute-list-rule-tag--enum_merge { background: #fffbeb; color: #b45309; }
.attribute-list-rule-tag--lookup_map { background: #f0fdfa; color: #0f766e; }
.attribute-list-rule-tag--expression,
.attribute-list-rule-tag--compute { background: #fff7ed; color: #c2410c; }
.attribute-list-rule-tag--regex_extract { background: #fdf4ff; color: #a21caf; }
.attribute-list-rule-tag--json_extract,
.attribute-list-rule-tag--json_path { background: #f0f9ff; color: #0c4a6e; }
.attribute-list-rule-tag--null_normalize { background: #f7fee7; color: #4d7c0f; }
.attribute-list-rule-tag--llm_structuring,
.attribute-list-rule-tag--text_structuring { background: #faf5ff; color: #7e22ce; }
.attribute-list-rule-tag--status { background: #f8fafc; color: #64748b; font-weight: 600; }
/* 「已锁定」胶囊：配色**照抄**左侧资源树的 `.tree-lock-chip`（自身锁=靛蓝、随上级锁=浅灰），
   同一件事在树/浮框/画布上长得一样；不用左侧竖条（用户设计口径）。 */
.attribute-list-rule-tag--locked { border: 1px solid #c7d2fe; background: #eef2ff; color: #4338ca; }
.attribute-list-rule-tag--locked.is-inherited { border-color: #e2e8f0; background: #f8fafc; color: #64748b; }

.attribute-list-rule-tags {
  flex: none;
  display: inline-flex;
  align-items: center;
  gap: 4px;
  white-space: nowrap;
}

.attribute-list-mapping i.warning,
.attribute-list-rule-tag--warning {
  background: #fff7ed;
  color: #c2410c;
}

.attribute-list-actions {
  display: inline-flex;
  justify-self: end;
  align-self: center;
  gap: 1px;
}

.attribute-list-actions :deep(.ant-btn) {
  width: 24px;
  min-width: 24px;
  height: 24px;
  padding: 0;
  border: 0;
  background: transparent;
  box-shadow: none;
  color: #64748b;
}

.attribute-list-actions :deep(.ant-btn:hover) {
  background: #eef2ff;
  color: #4f46e5;
}

.attribute-list-actions :deep(.ant-btn-dangerous:hover) {
  background: #fef2f2;
  color: #dc2626;
}

.inspector-note {
  margin: 0;
  color: #64748b;
  font-size: 12px;
  line-height: 20px;
}
</style>
