<script setup>
import { computed, ref, watch } from 'vue'
import { ReloadOutlined, TableOutlined, WarningOutlined } from '@ant-design/icons-vue'
import { message } from 'ant-design-vue'
import api from '@/api'
import { formatAppDateTime } from '@/utils/time.js'
import { t } from '@/i18n'

const props = defineProps({
  projectId: { type: [Number, String], required: true },
  ontologyId: { type: [Number, String], required: true },
  objectKey: { type: String, default: '' },
})

const loading = ref(false)
const preview = ref({ summary: {}, tables: [] })
const selectedKey = ref('')
const tables = computed(() => Array.isArray(preview.value?.tables) ? preview.value.tables : [])
const summary = computed(() => preview.value?.summary || {})
const snapshot = computed(() => preview.value?.snapshot || {})
const objectTables = computed(() => tables.value.filter(item => !props.objectKey || String(item.entity_key || item.entity_name || '') === String(props.objectKey) || String(item.entity_name || '') === String(props.objectKey)))
const scopedSummary = computed(() => {
  if (!props.objectKey) return summary.value
  const scopedTables = objectTables.value
  const rows = scopedTables.flatMap(table => Array.isArray(table.rows) ? table.rows : [])
  return {
    table_count: scopedTables.length,
    row_count: rows.length,
    mapped_attribute_count: scopedTables.reduce((total, table) => total + (Array.isArray(table.columns) ? table.columns.length : 0), 0),
    missing_rule_count: scopedTables.reduce((total, table) => total + (Array.isArray(table.issues) ? table.issues.length : 0), 0),
    failed_cell_count: rows.reduce((total, row) => total + (Array.isArray(row.cell_issues) ? row.cell_issues.length : 0), 0),
    ignored_field_count: summary.value.ignored_field_count || 0,
  }
})
const metricCount = computed(() => 4 + (scopedSummary.value.ignored_field_count ? 1 : 0))
const selectedTable = computed(() => objectTables.value.find(item => item.key === selectedKey.value) || objectTables.value[0] || null)
const tableColumns = computed(() => [
  { title: '#', dataIndex: 'row_index', key: 'row_index', width: 56, fixed: 'left', customRender: ({ text }) => Number(text) + 1 },
  ...(selectedTable.value?.columns || []).map(column => ({
    title: column.label || column.key,
    dataIndex: ['values', column.key],
    key: column.key,
    width: 200,
    ellipsis: true,
    customHeaderCell: () => ({ class: 'preview-th--bounded' }),
    customCell: record => ({
      class: [record.cell_issues?.some(issue => issue.attribute_key === column.key) ? 'preview-cell--failed' : '', 'preview-cell--bounded'].filter(Boolean).join(' '),
    }),
  })),
  { title: t('状态'), dataIndex: 'status', key: '__preview_status', width: 92, fixed: 'right' },
])

function responseData(response) {
  return response?.data?.data || response?.data || response || {}
}

function displayValue(value) {
  if (value === null || value === undefined || value === '') return '-'
  if (typeof value === 'object') return JSON.stringify(value)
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

function rowStatusMeta(status) {
  if (status === 'passed') return { color: 'success', label: t('通过') }
  if (status === 'pending') return { color: 'warning', label: t('待处理') }
  return { color: 'error', label: t('失败') }
}

async function loadPreview(forceRefresh = false) {
  if (!props.projectId || !props.ontologyId) return
  loading.value = true
  try {
    const response = await api.ontology.generateDataPreview(Number(props.projectId), Number(props.ontologyId), { limit: 20, force_refresh: forceRefresh })
    preview.value = responseData(response)
    if (!objectTables.value.some(item => item.key === selectedKey.value)) selectedKey.value = objectTables.value[0]?.key || ''
    if (forceRefresh) message.success(t('已重新生成预览快照'))
  } catch (error) {
    preview.value = { summary: {}, tables: [] }
    message.error(error?.response?.data?.detail || error?.message || t('本体数据预览加载失败'))
  } finally {
    loading.value = false
  }
}

watch(() => [props.projectId, props.ontologyId], () => { void loadPreview(false) }, { immediate: true })
watch(() => props.objectKey, () => {
  if (!objectTables.value.some(item => item.key === selectedKey.value)) selectedKey.value = objectTables.value[0]?.key || ''
})
</script>

<template>
  <section class="data-preview">
    <header class="data-preview-header"><div><span>{{ $t('本体数据') }}</span><h2>{{ $t('映射后的对象样例') }}</h2><p>{{ $t('仅显示受项目隔离的预览快照；展开行可回溯源数据。') }}</p></div><a-tooltip :title="$t('重新生成预览')"><a-button shape="circle" :loading="loading" :aria-label="$t('重新生成预览')" @click="loadPreview(true)"><ReloadOutlined /></a-button></a-tooltip></header>
    <a-spin :spinning="loading">
      <div v-if="objectTables.length" class="preview-shell">
        <div class="preview-snapshot-status"><a-tag :color="snapshot.reused ? 'default' : 'processing'">{{ snapshot.reused ? $t('已复用快照') : $t('新生成快照') }}</a-tag><span v-if="snapshot.generated_at">{{ formatAppDateTime(snapshot.generated_at) }}</span><a-tag v-if="snapshot.llm_structuring_used" color="purple">{{ $t('包含结构化结果') }}</a-tag></div>
        <div class="preview-metrics" :style="{ gridTemplateColumns: `repeat(${metricCount}, minmax(120px, 1fr))` }"><div><strong>{{ scopedSummary.table_count || objectTables.length }}</strong><span>{{ $t('对象视图') }}</span></div><div><strong>{{ scopedSummary.row_count || 0 }}</strong><span>{{ $t('样例行') }}</span></div><div><strong>{{ scopedSummary.mapped_attribute_count || 0 }}</strong><span>{{ $t('映射属性') }}</span></div><a-tooltip v-if="scopedSummary.ignored_field_count" :title="$t('已明确忽略的技术字段不进入对外数据产物，也不要求可执行映射规则。')"><div class="preview-metric--ignored"><strong>{{ scopedSummary.ignored_field_count }}</strong><span>{{ $t('已忽略技术字段') }}</span></div></a-tooltip><div :class="{ warning: scopedSummary.missing_rule_count || scopedSummary.failed_cell_count }"><strong>{{ (scopedSummary.missing_rule_count || 0) + (scopedSummary.failed_cell_count || 0) }}</strong><span>{{ $t('待处理项') }}</span></div></div>
        <div class="preview-workspace"><aside class="preview-table-list"><button v-for="table in objectTables" :key="table.key" type="button" :class="['preview-table-item', { active: selectedTable?.key === table.key }]" @click="selectedKey = table.key"><TableOutlined /><span><strong>{{ table.source_table || table.entity_name }}</strong><small>{{ table.datasource_name || $t('数据来源') }} · {{ table.entity_name }}</small></span><a-badge v-if="table.issues?.length || table.failed_row_count" status="warning" /><span v-else class="preview-count">{{ table.sample_row_count || 0 }}</span></button></aside><section v-if="selectedTable" class="preview-content"><header class="preview-content-header"><div><strong>{{ selectedTable.entity_name }}</strong><span>{{ selectedTable.datasource_name || $t('数据来源') }} / {{ selectedTable.source_table || $t('对象视图') }}</span></div><a-tag>{{ $t('\u007b0\u007d 个属性', [selectedTable.columns?.length || 0]) }}</a-tag></header><div v-if="selectedTable.issues?.length" class="preview-issues"><div v-for="issue in selectedTable.issues" :key="`${issue.code}:${issue.attribute_key || ''}`"><WarningOutlined /><span>{{ issue.message || $t('未生成可执行规则') }}</span></div></div><a-table v-if="selectedTable.rows?.length" class="preview-table" size="small" :columns="tableColumns" :data-source="selectedTable.rows" :pagination="false" :scroll="{ x: 'max-content', y: 'calc(100vh - 390px)' }" table-layout="fixed"><template #bodyCell="{ column, record, value }"><template v-if="column.key === '__preview_status'"><a-tag :color="rowStatusMeta(record.status).color">{{ rowStatusMeta(record.status).label }}</a-tag></template><template v-else-if="column.key !== 'row_index'"><span class="preview-cell-value" :title="capCellText(value, CELL_TITLE_MAX)">{{ capCellText(value, CELL_TEXT_MAX) }}</span></template></template><template #expandedRowRender="{ record }"><div class="source-snapshot"><strong>{{ $t('源数据') }}</strong><pre class="source-snapshot-json">{{ JSON.stringify(record.source_snapshot || {}, null, 2) }}</pre><div v-for="issue in record.cell_issues || []" :key="issue.attribute_key" class="row-issue">{{ issue.attribute_key }}：{{ issue.message }}</div></div></template></a-table><a-empty v-else :description="$t('当前对象没有可用于预览的样例')" /></section></div>
      </div>
      <a-empty v-else-if="!loading" :description="$t('当前对象还没有可预览的数据映射')"><template #image><TableOutlined class="preview-empty-icon" /></template></a-empty>
    </a-spin>
  </section>
</template>

<style scoped>
.data-preview { min-width: 0; font-size: 14px; }.data-preview-header { display: flex; align-items: flex-start; justify-content: space-between; gap: 16px; margin-bottom: 14px; }.data-preview-header > div { display: grid; gap: 3px; }.data-preview-header span { color: #738096; font-size: 12px; }.data-preview-header h2 { margin: 0; color: #1f2937; font-size: 18px; }.data-preview-header p { margin: 3px 0 0; color: #667085; font-size: 13px; }.preview-shell { display: grid; grid-template-rows: auto auto minmax(0, 1fr); gap: 12px; min-height: 480px; }.preview-snapshot-status { min-height: 28px; display: flex; align-items: center; gap: 8px; color: #64748b; font-size: 12px; }.preview-metrics { display: grid; grid-template-columns: repeat(4, minmax(120px, 1fr)); border-bottom: 1px solid #e2e8f0; }.preview-metrics div { display: flex; min-height: 54px; align-items: baseline; gap: 7px; padding: 9px 12px; border-right: 1px solid #e2e8f0; }.preview-metrics div:last-child { border-right: 0; }.preview-metrics strong { color: #0f172a; font-size: 18px; }.preview-metrics span { color: #64748b; font-size: 12px; }.preview-metrics .warning strong { color: #b45309; }.preview-metrics .preview-metric--ignored strong { color: #475569; }.preview-workspace { min-height: 380px; display: grid; grid-template-columns: 230px minmax(0, 1fr); overflow: hidden; border: 1px solid #e2e8f0; }.preview-table-list { min-height: 0; padding: 7px; overflow: auto; border-right: 1px solid #e2e8f0; background: #f8fafc; }.preview-table-item { display: grid; grid-template-columns: 18px minmax(0, 1fr) auto; align-items: center; gap: 7px; width: 100%; min-height: 54px; padding: 7px 9px; border: 0; border-radius: 5px; background: transparent; color: #475569; cursor: pointer; text-align: left; }.preview-table-item:hover, .preview-table-item.active { background: #eef2ff; color: #4338ca; }.preview-table-item > span:nth-child(2) { min-width: 0; display: grid; gap: 2px; }.preview-table-item strong, .preview-table-item small { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }.preview-table-item strong { color: #1e293b; font-size: 13px; }.preview-table-item small { color: #64748b; font-size: 12px; }.preview-count { color: #64748b; font-size: 12px; }.preview-content { min-width: 0; min-height: 0; display: flex; flex-direction: column; overflow: hidden; }.preview-content-header { display: flex; min-height: 58px; align-items: center; justify-content: space-between; gap: 12px; padding: 9px 13px; border-bottom: 1px solid #e2e8f0; }.preview-content-header > div { min-width: 0; display: grid; gap: 3px; }.preview-content-header strong { color: #0f172a; font-size: 14px; }.preview-content-header span { color: #64748b; font-size: 12px; }.preview-issues { display: grid; gap: 5px; padding: 9px 13px; border-bottom: 1px solid #fde68a; background: #fffbeb; color: #92400e; font-size: 12px; }.preview-issues div { display: flex; align-items: center; gap: 6px; }.preview-table { min-height: 0; flex: 1 1 auto; overflow: hidden; }.source-snapshot { display: grid; gap: 7px; padding: 7px 13px; }.source-snapshot pre { max-height: 200px; margin: 0; padding: 8px; overflow: auto; background: #f8fafc; color: #334155; font-size: 12px; }.row-issue { color: #b91c1c; font-size: 12px; }.preview-empty-icon { color: #94a3b8; font-size: 40px; }:deep(.preview-table .ant-table-body) { max-height: none !important; overflow-y: auto !important; }@media (max-width: 850px) { .preview-workspace { grid-template-columns: 175px minmax(0, 1fr); }.preview-metrics { grid-template-columns: repeat(2, 1fr); }.preview-shell { min-height: 400px; } }
</style>

<style scoped>
/* 字段列最大布局约束：列头与单元格都限制最大宽度，防止超长内容无限横向扩展 */
:deep(.preview-th--bounded) { max-width: 340px; }
:deep(.preview-cell--bounded) { max-width: 340px; }
.preview-cell-value { display: block; min-width: 0; max-width: 320px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
/* 展开行的源数据 JSON：限制高度并允许换行，防止超长内容把行撑到无限高 */
.source-snapshot-json { margin: 6px 0 0; padding: 8px; max-height: 320px; overflow: auto; white-space: pre-wrap; overflow-wrap: anywhere; border: 1px solid #e2e8f0; border-radius: 5px; background: #f8fafc; font-size: 11px; }
</style>
