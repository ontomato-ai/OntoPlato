<script setup>
import { computed, ref, watch } from 'vue'
import { ReloadOutlined, TableOutlined, WarningOutlined } from '@ant-design/icons-vue'
import { message } from 'ant-design-vue'
import api from '@/api'
import { formatAppDateTime } from '@/utils/time.js'
import { t } from '@/i18n'

const props = defineProps({
  open: { type: Boolean, default: false },
  projectId: { type: Number, default: 0 },
  ontologyId: { type: Number, default: 0 },
  initialDatasourceId: { type: Number, default: 0 },
  initialSourceTable: { type: String, default: '' },
})

const emit = defineEmits(['update:open'])
const loading = ref(false)
const preview = ref({ summary: {}, tables: [] })
const selectedKey = ref('')
const currentPage = ref(1)
const pageSize = ref(20)

const tables = computed(() => Array.isArray(preview.value?.tables) ? preview.value.tables : [])
const summary = computed(() => preview.value?.summary || {})
const snapshot = computed(() => preview.value?.snapshot || {})
const selectedTable = computed(() => tables.value.find(item => item.key === selectedKey.value) || tables.value[0] || null)
const selectedIssueGroups = computed(() => {
  if (!selectedTable.value) return []
  if (Array.isArray(selectedTable.value.issue_groups) && selectedTable.value.issue_groups.length) {
    return selectedTable.value.issue_groups
  }
  return groupIssues(selectedTable.value.issues || [])
})
const pendingIssueGroups = computed(() => {
  const groups = new Map()
  for (const table of tables.value) {
    for (const group of (Array.isArray(table.issue_groups) ? table.issue_groups : groupIssues(table.issues || []))) {
      const key = `${group.code || 'pending'}:${group.message || ''}`
      const current = groups.get(key) || {
        ...group,
        count: 0,
        table_names: [],
        attribute_labels: [],
      }
      current.count += Number(group.count || 0)
      if (table.entity_name && !current.table_names.includes(table.entity_name)) current.table_names.push(table.entity_name)
      for (const label of group.attribute_labels || []) {
        if (label && !current.attribute_labels.includes(label)) current.attribute_labels.push(label)
      }
      groups.set(key, current)
    }
  }
  return [...groups.values()]
})
const pendingSummaryTooltip = computed(() => {
  if (!pendingIssueGroups.value.length) return t('当前页数据检查通过，没有待处理项。')
  return pendingIssueGroups.value.map(group => (
    t('{0}（{1} 项）', [friendlyIssueMessage(group), group.count])
  )).join('；')
})
const tableColumns = computed(() => [
  { title: '#', dataIndex: 'row_index', key: 'row_index', width: 56, fixed: 'left', customRender: ({ text }) => Number(text) + 1 },
  ...(selectedTable.value?.columns || []).map(column => ({
    title: column.label,
    dataIndex: ['values', column.key],
    key: column.key,
    width: 200,
    ellipsis: true,
    customHeaderCell: () => ({ class: 'preview-th--bounded' }),
    customCell: record => {
      const issue = record.cell_issues?.find(item => item.attribute_key === column.key)
      return {
        class: [issue ? 'preview-cell--failed' : '', 'preview-cell--bounded'].filter(Boolean).join(' '),
        title: issue ? friendlyIssueMessage(issue) : '',
      }
    },
  })),
  { title: t('状态'), dataIndex: 'status', key: '__preview_status', width: 92, fixed: 'right' },
])

function responseData(response) {
  return response?.data?.data || response?.data || response || {}
}

function displayValue(value) {
  if (value === null || value === undefined || value === '') return '-'
  if (Array.isArray(value)) return value.map(item => displayValue(item)).join('、') || '-'
  if (typeof value === 'object') {
    const entries = Object.entries(value)
    const summary = entries.slice(0, 4).map(([key, item]) => `${key}: ${displayValue(item)}`).join('；')
    return t('{0}{1}', [summary, entries.length > 4 ? t('；另有 {0} 项', [entries.length - 4]) : '']) || '-'
  }
  return String(value)
}

// 表格单元格最大布局约束：内容过长时只在单元格内单行截断，悬浮提示查看完整内容
const CELL_TEXT_MAX = 400
const CELL_TITLE_MAX = 2000

function capCellText(value, maxLength) {
  const text = displayValue(value)
  if (text.length <= maxLength) return text
  return t('{0}…（内容过长已截断，共 {1} 字符）', [text.slice(0, maxLength), text.length])
}

function friendlyIssueMessage(issue = {}) {
  const code = String(issue.code || '').toLowerCase()
  if (code === 'mapping_rule_missing') return t('缺少映射规则：这些属性还没有可执行的转换规则，暂时无法生成映射后值。')
  if (code === 'mapping_rule_unavailable') return t('映射规则尚未确认可执行，暂时不会转换数据。')
  if (code === 'mapping_rule_row_missing') return t('映射规则没有返回这一行的结果。')
  if (code === 'mapping_rule_failed') return t('转换失败：映射规则执行时出错，请检查规则步骤。')
  if (code === 'sample_rows_empty') return t('源表当前没有可读取的样例数据。')
  if (code === 'sample_read_failed') return t('无法读取源表样例，请检查数据来源连接和权限。')
  return issue.message || t('需要检查这项数据。')
}

function groupIssues(issues = []) {
  const groups = new Map()
  for (const issue of issues) {
    const key = `${issue.code || 'pending'}:${issue.message || ''}`
    const current = groups.get(key) || {
      code: issue.code || 'pending',
      message: issue.message || '',
      count: 0,
      attribute_keys: [],
      attribute_labels: [],
    }
    current.count += 1
    if (issue.attribute_key && !current.attribute_keys.includes(issue.attribute_key)) current.attribute_keys.push(issue.attribute_key)
    groups.set(key, current)
  }
  return [...groups.values()]
}

function comparisonFields(record = {}) {
  return (selectedTable.value?.columns || []).map(column => {
    const issue = (record.cell_issues || []).find(item => item.attribute_key === column.key)
    const sourceField = column.source_field || column.key
    return {
      key: column.key,
      label: column.label || column.key,
      sourceField,
      sourceValue: record.source_snapshot?.[sourceField],
      mappedValue: record.values?.[column.key],
      issue,
    }
  })
}

function rowStatusMeta(record = {}) {
  if (record.status === 'passed') return { color: 'success', label: t('通过') }
  const issueCode = String(record.cell_issues?.[0]?.code || '')
  if (record.status === 'pending' || issueCode === 'mapping_rule_missing') return { color: 'warning', label: t('缺少规则') }
  return { color: 'error', label: t('转换失败') }
}

function fieldStatusMeta(field = {}) {
  if (!field.issue) return { color: 'success', label: t('已转换') }
  const code = String(field.issue.code || '').toLowerCase()
  if (code === 'mapping_rule_missing' || code === 'mapping_rule_unavailable') {
    return { color: 'warning', label: t('缺少规则') }
  }
  return { color: 'error', label: t('转换失败') }
}

async function loadPreview(forceRefresh = false, page = currentPage.value) {
  if (!props.projectId || !props.ontologyId) return
  loading.value = true
  try {
    const response = await api.ontology.generateDataPreview(props.projectId, props.ontologyId, {
      page,
      page_size: pageSize.value,
      force_refresh: forceRefresh,
    })
    preview.value = responseData(response)
    currentPage.value = Math.max(1, Number(page || 1))
    const preferredTable = tables.value.find(item => (
      Number(item.datasource_id || 0) === Number(props.initialDatasourceId || 0)
      && String(item.source_table || '') === String(props.initialSourceTable || '')
    ))
    const available = tables.value.some(item => item.key === selectedKey.value)
    if (preferredTable) selectedKey.value = preferredTable.key
    else if (!available) selectedKey.value = tables.value[0]?.key || ''
    if (forceRefresh) message.success(t('已重新生成预览快照'))
  } catch (error) {
    preview.value = { summary: {}, tables: [] }
    message.error(error?.response?.data?.detail || error?.message || t('本体数据预览加载失败'))
  } finally {
    loading.value = false
  }
}

function selectTable(key) {
  selectedKey.value = key
  currentPage.value = 1
  void loadPreview(false, 1)
}

function handlePageChange(page) {
  currentPage.value = Math.max(1, Number(page || 1))
  void loadPreview(false, currentPage.value)
}

watch(() => props.open, value => {
  if (value) {
    currentPage.value = 1
    loadPreview(false, 1)
  }
})
watch(() => [props.projectId, props.ontologyId], () => {
  if (props.open) loadPreview(false, 1)
})
watch(() => [props.initialDatasourceId, props.initialSourceTable], ([datasourceId, sourceTable]) => {
  const preferred = tables.value.find(item => (
    Number(item.datasource_id || 0) === Number(datasourceId || 0)
    && String(item.source_table || '') === String(sourceTable || '')
  ))
  if (preferred) selectedKey.value = preferred.key
})
</script>

<template>
  <a-drawer
    :open="open"
    width="min(1180px, 82vw)"
    root-class-name="ontology-data-preview-drawer"
    :destroy-on-close="false"
    @close="emit('update:open', false)"
  >
    <template #title>
      <div class="preview-title">
        <span>{{ $t('本体数据预览') }}</span>
        <small>{{ $t('按源表查看映射后的本体对象数据') }}</small>
      </div>
    </template>
    <template #extra>
      <a-tooltip :title="$t('强制重新读取样例并重新执行规则')">
        <a-button shape="circle" :loading="loading" :aria-label="$t('重新生成本体数据预览')" @click="loadPreview(true)">
          <ReloadOutlined />
        </a-button>
      </a-tooltip>
    </template>

    <a-spin :spinning="loading">
      <div v-if="tables.length" class="preview-shell">
        <div class="preview-summary-bar">
          <a-tag :color="snapshot.reused ? 'default' : 'processing'">
            {{ snapshot.reused ? $t('已复用快照') : $t('新生成快照') }}
          </a-tag>
          <span v-if="snapshot.generated_at" class="preview-summary-time">{{ formatAppDateTime(snapshot.generated_at) }}</span>
          <a-tag v-if="snapshot.llm_structuring_used" color="purple">{{ $t('包含 AI 结构化结果') }}</a-tag>
          <span class="preview-summary-divider" />
          <span class="preview-summary-item"><strong>{{ summary.object_count || summary.table_count || 0 }}</strong> {{ $t('个对象') }}</span>
          <span class="preview-summary-item"><strong>{{ summary.total_row_count || summary.row_count || 0 }}</strong> {{ $t('条源数据') }}</span>
          <span class="preview-summary-item"><strong>{{ summary.mapped_attribute_count || 0 }}</strong> {{ $t('个已映射属性') }}</span>
          <a-tooltip v-if="summary.ignored_field_count" :title="$t('已明确忽略的技术字段不进入对外数据产物，也不要求可执行映射规则。')">
            <span class="preview-summary-item"><strong>{{ summary.ignored_field_count }}</strong> {{ $t('个已忽略技术字段') }}</span>
          </a-tooltip>
          <a-tooltip :title="pendingSummaryTooltip">
            <span class="preview-summary-item preview-summary-item--warning">
              <strong>{{ pendingIssueGroups.length }}</strong> {{ $t('类待处理原因') }} </span>
          </a-tooltip>
          <span class="preview-summary-page">{{ $t('当前页展示 \u007b0\u007d 条', [selectedTable?.sample_row_count || 0]) }}</span>
        </div>

        <div class="preview-workspace">
          <aside class="preview-table-list">
            <button
              v-for="table in tables"
              :key="table.key"
              type="button"
              :class="['preview-table-item', { active: selectedTable?.key === table.key }]"
              @click="selectTable(table.key)"
            >
              <TableOutlined />
              <span class="preview-table-copy">
                <strong>{{ table.entity_name || table.entity_key || $t('未命名对象') }}</strong>
                <small>{{ $t('本体对象 · 来源表 \u007b0\u007d', [table.source_table]) }}</small>
              </span>
              <a-badge v-if="table.issue_groups?.length || table.issues?.length || table.failed_row_count" status="warning" />
              <span v-else class="preview-count">{{ table.total_row_count || table.sample_row_count }}</span>
            </button>
          </aside>

          <section v-if="selectedTable" class="preview-content">
            <header class="preview-content-header">
              <div>
                <strong>{{ selectedTable.entity_name }}</strong>
                <span>{{ $t('来源：\u007b0\u007d / \u007b1\u007d', [selectedTable.datasource_name, selectedTable.source_table]) }}</span>
              </div>
              <a-tag>{{ $t('\u007b0\u007d 个本体属性', [selectedTable.columns.length]) }}</a-tag>
            </header>

            <div v-if="selectedIssueGroups.length" class="preview-issues">
              <strong>{{ $t('待处理原因') }}</strong>
              <div v-for="issue in selectedIssueGroups" :key="`${issue.code}:${issue.message || ''}`">
                <WarningOutlined />
                    <span>
                      {{ friendlyIssueMessage(issue) }}
                      <small>{{ $t('涉及 \u007b0\u007d 个属性或字段', [issue.count || 1]) }}<span v-if="issue.attribute_labels?.length">：{{ issue.attribute_labels.slice(0, 6).join('、') }}{{ issue.attribute_labels.length > 6 ? $t(' 等') : '' }}</span></small>
                    </span>
              </div>
            </div>

            <template v-if="selectedTable.rows.length">
              <a-table
              class="preview-table"
              size="small"
              :columns="tableColumns"
              :data-source="selectedTable.rows"
              :pagination="false"
              :scroll="{ x: 'max-content', y: 'calc(100vh - 330px)' }"
              table-layout="fixed"
            >
              <template #bodyCell="{ column, record, value }">
                <template v-if="column.key === '__preview_status'">
                  <a-tag :color="rowStatusMeta(record).color">
                    {{ rowStatusMeta(record).label }}
                  </a-tag>
                </template>
                <template v-else-if="column.key !== 'row_index'">
                  <span class="preview-cell-value" :title="capCellText(value, CELL_TITLE_MAX)">{{ capCellText(value, CELL_TEXT_MAX) }}</span>
                </template>
              </template>
              <template #expandedRowRender="{ record }">
                <div class="source-comparison">
                  <div class="source-comparison__title">{{ $t('源数据与映射后数据对照') }}</div>
                  <div class="source-comparison__head">
                    <span>{{ $t('本体属性') }}</span>
                    <span>{{ $t('源字段 / 原值') }}</span>
                    <span>{{ $t('映射后值') }}</span>
                    <span>{{ $t('结果') }}</span>
                  </div>
                  <div v-for="field in comparisonFields(record)" :key="field.key" class="source-comparison__row">
                    <strong>{{ field.label }}</strong>
                    <span><small>{{ field.sourceField }}</small>{{ capCellText(field.sourceValue, CELL_TITLE_MAX) }}</span>
                    <span>{{ capCellText(field.mappedValue, CELL_TITLE_MAX) }}</span>
                        <a-tooltip :title="field.issue ? friendlyIssueMessage(field.issue) : $t('源字段已成功转换为本体属性值')">
                          <a-tag :color="fieldStatusMeta(field).color">{{ fieldStatusMeta(field).label }}</a-tag>
                        </a-tooltip>
                  </div>
                </div>
              </template>
              </a-table>

              <div class="preview-pagination">
                <span>{{ $t('当前页展示 \u007b0\u007d 条，共 \u007b1\u007d 条', [selectedTable.sample_row_count || 0, selectedTable.total_row_count || selectedTable.sample_row_count || 0]) }}</span>
                <a-pagination
                  v-if="(selectedTable.total_row_count || 0) > pageSize"
                  :current="currentPage"
                  v-model:page-size="pageSize"
                  :total="selectedTable.total_row_count"
                  size="small"
                  show-less-items
                  @change="handlePageChange"
                />
              </div>
            </template>

            <a-empty v-else :description="$t('当前源表没有可用于预览的真实样例')" />
          </section>
        </div>
      </div>

      <a-empty v-else-if="!loading" :description="$t('当前本体还没有可预览的字段映射')">
        <template #image><TableOutlined class="preview-empty-icon" /></template>
      </a-empty>
    </a-spin>
  </a-drawer>
</template>

<style scoped>
.preview-title { display: grid; gap: 2px; }
.preview-title small { color: #64748b; font-size: 12px; font-weight: 400; }
.preview-shell { height: calc(100vh - 112px); min-height: 0; display: grid; grid-template-rows: auto minmax(0, 1fr); gap: 8px; overflow: hidden; }
.preview-summary-bar { min-height: 38px; display: flex; align-items: center; flex-wrap: wrap; gap: 6px; padding: 4px 8px; border: 1px solid #e2e8f0; border-radius: 7px; background: #f8fafc; }
.preview-summary-time { color: #64748b; font-size: 11px; }
.preview-summary-divider { width: 1px; height: 20px; margin: 0 2px; background: #dbe3ef; }
.preview-summary-item { display: inline-flex; align-items: baseline; gap: 4px; padding: 4px 9px; border-right: 1px solid #dbe3ef; color: #64748b; font-size: 12px; line-height: 18px; }
.preview-summary-item strong { color: #0f172a; font-size: 16px; }
.preview-summary-item--warning { color: #92400e; border-right: 0; cursor: help; }
.preview-summary-item--warning strong { color: #b45309; }
.preview-summary-page { margin-left: auto; color: #64748b; font-size: 11px; }
.preview-workspace { min-height: 0; display: grid; grid-template-columns: 244px minmax(0, 1fr); overflow: hidden; border: 1px solid #e2e8f0; }
.preview-table-list { min-height: 0; padding: 8px; overflow-x: hidden; overflow-y: auto; border-right: 1px solid #e2e8f0; background: #f8fafc; }
.preview-table-item { width: 100%; min-height: 58px; display: grid; grid-template-columns: 18px minmax(0, 1fr) auto; align-items: center; gap: 8px; padding: 8px 10px; border: 0; border-radius: 6px; background: transparent; color: #475569; cursor: pointer; text-align: left; }
.preview-table-item:hover { background: #f1f5f9; }
.preview-table-item.active { background: #eef2ff; color: #4338ca; }
.preview-table-copy { min-width: 0; display: grid; gap: 3px; }
.preview-table-copy strong, .preview-table-copy small { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.preview-table-copy strong { color: #1e293b; font-size: 13px; }
.preview-table-copy small { color: #64748b; font-size: 11px; }
.preview-count { color: #64748b; font-size: 11px; }
.preview-content { min-width: 0; min-height: 0; display: flex; flex-direction: column; overflow: hidden; }
.preview-content-header { min-height: 62px; display: flex; justify-content: space-between; align-items: center; gap: 12px; padding: 10px 16px; border-bottom: 1px solid #e2e8f0; }
.preview-content-header > div { min-width: 0; display: grid; gap: 3px; }
.preview-content-header strong { color: #0f172a; font-size: 15px; }
.preview-content-header span { color: #64748b; font-size: 12px; }
.preview-issues { display: grid; gap: 6px; padding: 9px 16px; border-bottom: 1px solid #fde68a; background: #fffbeb; color: #92400e; font-size: 12px; }
.preview-issues > strong { color: #78350f; font-size: 12px; }
.preview-issues div { display: flex; align-items: flex-start; gap: 7px; }
.preview-issues div span { display: grid; gap: 2px; }
.preview-issues div small { color: #a16207; font-size: 11px; }
.preview-table { min-width: 0; min-height: 0; flex: 1 1 auto; overflow: hidden; }
.source-comparison { display: grid; gap: 7px; padding: 10px 16px 12px; background: #f8fafc; }
.source-comparison__title { color: #334155; font-size: 12px; font-weight: 650; }
.source-comparison__head, .source-comparison__row { display: grid; grid-template-columns: minmax(120px, .8fr) minmax(190px, 1.35fr) minmax(190px, 1.35fr) minmax(120px, .8fr); gap: 10px; align-items: center; }
.source-comparison__head { padding: 5px 8px; color: #64748b; font-size: 11px; }
.source-comparison__row { min-height: 34px; padding: 6px 8px; border: 1px solid #e2e8f0; border-radius: 5px; background: #fff; color: #334155; font-size: 12px; }
.source-comparison__row > strong { color: #1e293b; }
.source-comparison__row > span { min-width: 0; display: grid; gap: 2px; overflow: hidden; overflow-wrap: anywhere; }
.source-comparison__row > span small { color: #64748b; font-size: 10px; }
.preview-pagination { min-height: 40px; display: flex; align-items: center; justify-content: space-between; gap: 12px; padding: 6px 12px; border-top: 1px solid #e2e8f0; color: #64748b; font-size: 11px; }
.row-issue { color: #b91c1c; font-size: 12px; }
.preview-empty-icon { color: #94a3b8; font-size: 42px; }
:deep(.preview-cell--failed) { background: #fef2f2; color: #b91c1c; }
/* 字段列最大布局约束：列头与单元格都限制最大宽度，防止超长内容无限横向扩展 */
:deep(.preview-th--bounded) { max-width: 340px; }
:deep(.preview-cell--bounded) { max-width: 340px; }
.preview-cell-value { display: block; min-width: 0; max-width: 320px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
:deep(.preview-table .ant-spin-nested-loading),
:deep(.preview-table .ant-spin-container),
:deep(.preview-table .ant-table),
:deep(.preview-table .ant-table-container) { height: 100%; min-height: 0; }
:deep(.preview-table .ant-table-container) { display: flex; flex-direction: column; }
:deep(.preview-table .ant-table-body) { flex: 1 1 auto; min-height: 0; max-height: none !important; overflow-y: auto !important; }
@media (max-width: 900px) {
  .preview-workspace { grid-template-columns: 180px minmax(0, 1fr); }
  .preview-summary-page { width: 100%; margin-left: 0; }
  .source-comparison__head, .source-comparison__row { grid-template-columns: minmax(92px, .8fr) minmax(150px, 1.2fr) minmax(150px, 1.2fr) minmax(100px, .8fr); }
}
</style>

<style>
.ontology-data-preview-drawer .ant-drawer-body { padding: 16px; overflow: hidden; }
</style>

