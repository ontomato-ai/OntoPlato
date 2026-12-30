<script setup>
import { computed, ref, watch } from 'vue'
import { ReloadOutlined, TableOutlined } from '@ant-design/icons-vue'
import api from '@/api'
import { useWorkbenchDataPreview } from './useWorkbenchDataPreview'
import { mergePreviewTableRecords } from './workbenchSourcePreviewState'
import WorkbenchDataPreviewPanel from './WorkbenchDataPreviewPanel.vue'
import WorkbenchManagedDataGrid from './WorkbenchManagedDataGrid.vue'
import WorkbenchSourceKeyLookup from './WorkbenchSourceKeyLookup.vue'
import WorkbenchSegmentedTabs from './components/WorkbenchSegmentedTabs.vue'
import { t } from '@/i18n'

const props = defineProps({
  open: { default: false, type: Boolean },
  projectId: { default: 0, type: Number },
  canManage: { default: false, type: Boolean },
  table: { default: null, type: Object },
  tables: { default: () => [], type: Array },
  initialRowNumber: { default: 0, type: Number },
  initialRowIndex: { default: -1, type: Number },
})

const emit = defineEmits(['update:open'])
const projectIdRef = computed(() => props.projectId)
const selectedDatasourceId = ref('')
const selectedTableKey = ref('')
const previewMode = ref('raw')

function getTableKey(table = {}) {
  return String(
    table.key
    || `${table.datasourceId || table.datasource_id || ''}::${table.tableRef || table.table_ref || table.tableName || table.table_name || table.title || ''}`,
  )
}

function normalizeTable(table = {}) {
  const fieldRows = Array.isArray(table.fields) ? table.fields : []
  return {
    ...table,
    datasourceId: table.datasourceId || table.datasource_id || '',
    datasourceName: table.datasourceName || table.datasource_name || '',
    detail: table.detail || {
      fields: fieldRows.map(field => ({
        alias: field.fieldAlias || field.alias || '',
        name: field.fieldName || field.name || '',
        type: field.fieldType || field.type || '',
      })),
    },
    key: getTableKey(table),
    schemaName: table.schemaName || table.schema_name || '',
    tableName: table.tableName || table.table_name || table.title || '',
    tableRef: table.tableRef || table.table_ref || '',
  }
}

const availableTables = computed(() => {
  const tableMap = new Map()
  for (const candidate of [...(props.tables || []), props.table]) {
    if (!candidate) continue
    const normalized = normalizeTable(candidate)
    if (!normalized.datasourceId || !normalized.tableName) continue
    tableMap.set(normalized.key, mergePreviewTableRecords(tableMap.get(normalized.key), normalized))
  }
  return [...tableMap.values()]
})
const datasourceOptions = computed(() => {
  const sourceMap = new Map()
  for (const table of availableTables.value) {
    const value = String(table.datasourceId)
    if (sourceMap.has(value)) continue
    sourceMap.set(value, {
      label: table.datasourceName || t('数据来源 {0}', [value]),
      value,
    })
  }
  return [...sourceMap.values()]
})
const filteredTables = computed(() => availableTables.value.filter(table => (
  !selectedDatasourceId.value || String(table.datasourceId) === String(selectedDatasourceId.value)
)))
const tableOptions = computed(() => filteredTables.value.map(table => ({
  filterText: [table.tableAlias, table.tableName, table.tableRef].filter(Boolean).join(' '),
  label: table.tableAlias && table.tableAlias !== table.tableName
    ? `${table.tableAlias} (${table.tableName})`
    : table.tableName,
  value: table.key,
})))
const selectedTableNode = computed(() => (
  availableTables.value.find(table => table.key === selectedTableKey.value)
  || filteredTables.value[0]
  || null
))
const currentTable = computed(() => selectedTableNode.value || {})
const locatedRowIndex = computed(() => {
  const explicit = Number(props.initialRowIndex)
  if (Number.isInteger(explicit) && explicit >= 0) return explicit
  const legacy = Number(props.initialRowNumber)
  return Number.isInteger(legacy) && legacy > 0 ? legacy - 1 : -1
})
// 2026-10-15（S6）：导入待确认状态已退役，托管数据入口不再被它挡住
const canPreviewManagedRows = computed(() => isManagedFileSource(currentTable.value))
const canLookupKeys = computed(() => {
  const table = currentTable.value
  const sourceType = String(table.datasourceType || table.datasource_type || table.rawSource?.type || '').toLowerCase()
  return Boolean(table.datasourceId && table.tableName && sourceType !== 'document_source')
})
const previewModeOptions = computed(() => [
  { label: t('原始源预览'), key: 'raw' },
  ...(canLookupKeys.value ? [{ label: t('按键查找'), key: 'lookup' }] : []),
  ...(canPreviewManagedRows.value ? [{ label: t('托管数据'), key: 'managed' }] : []),
])
const selectedDatasourceName = computed(() => (
  currentTable.value.datasourceName
  || currentTable.value.datasource_name
  || currentTable.value.rawSource?.name
  || ''
))

function previewSourceData(...args) {
  return api.dataAccess.previewData(...args)
}

const {
  state,
  pageCount,
  numberedPagination,
  canGoPrevious,
  canGoNext,
  columns,
  rows,
  resetForTable,
  fetchPreview,
  changePage,
  changePageSize,
} = useWorkbenchDataPreview({
  api: { dataAccess: { previewData: previewSourceData } },
  pageSize: 20,
  projectId: projectIdRef,
  selectedTableNode,
})

const activeLocatedRowIndex = computed(() => (
  canPreviewManagedRows.value && getTableKey(props.table || {}) === currentTable.value.key
    ? locatedRowIndex.value
    : -1
))

function loadPreview(page = 1) {
  if (selectedTableNode.value) return fetchPreview(page)
  resetForTable()
}

function initializeSelection() {
  const initialTable = normalizeTable(props.table || {})
  const initialDatasource = String(initialTable.datasourceId || '')
  const datasourceValue = datasourceOptions.value.some(option => option.value === initialDatasource)
    ? initialDatasource
    : (datasourceOptions.value[0]?.value || '')
  selectedDatasourceId.value = datasourceValue
  const sourceTables = availableTables.value.filter(item => String(item.datasourceId) === datasourceValue)
  const initialKey = initialTable.key && sourceTables.some(item => item.key === initialTable.key)
    ? initialTable.key
    : (sourceTables[0]?.key || '')
  selectedTableKey.value = initialKey
}

async function handleDatasourceChange(value) {
  selectedDatasourceId.value = String(value || '')
  selectedTableKey.value = filteredTables.value[0]?.key || ''
  await loadPreview(1)
}

async function handleTableChange(value) {
  selectedTableKey.value = String(value || '')
  await loadPreview(1)
}

function closeDrawer() {
  emit('update:open', false)
}

function isManagedFileSource(table = {}) {
  return ['excel', 'csv', 'json', 'parquet', 'staging'].includes(String(table.datasourceType || table.datasource_type || table.rawSource?.type || '').toLowerCase())
}

watch(previewModeOptions, options => {
  if (!options.some(option => option.key === previewMode.value)) previewMode.value = 'raw'
})

watch(
  [
    () => props.open,
    () => props.projectId,
    () => props.table ? getTableKey(props.table) : '',
    () => Boolean(props.tables?.length),
    () => props.initialRowNumber,
    () => props.initialRowIndex,
  ],
  ([open]) => {
    if (!open) {
      previewMode.value = 'raw'
      resetForTable()
      return
    }
    initializeSelection()
    // 只有平台持久化的文件行才有可直接定位的物理行索引。
    const initialPage = activeLocatedRowIndex.value >= 0
      ? Math.floor(activeLocatedRowIndex.value / state.pageSize) + 1
      : 1
    void loadPreview(initialPage)
  },
  { immediate: true },
)
</script>

<template>
  <a-drawer
    :open="open"
    width="min(980px, 82vw)"
    root-class-name="source-data-preview-drawer"
    :destroy-on-close="false"
    @close="closeDrawer"
  >
    <template #title>
      <div class="preview-title">
        <span>{{ $t('源数据预览') }}</span>
        <small>{{ $t('直接读取源表数据，不依赖本体映射') }}</small>
      </div>
    </template>
    <template #extra>
      <a-tooltip :title="$t('重新读取源表数据')">
        <a-button
          v-if="previewMode === 'raw'"
          shape="circle"
          :loading="state.loading"
          :aria-label="$t('刷新源数据预览')"
          @click="fetchPreview()"
        >
          <ReloadOutlined />
        </a-button>
      </a-tooltip>
    </template>

    <div v-if="previewModeOptions.length > 1" class="preview-mode-tabs">
      <WorkbenchSegmentedTabs v-model="previewMode" :options="previewModeOptions" :aria-label="$t('源数据预览')" />
    </div>

    <div
      v-if="currentTable?.tableName || currentTable?.title"
      class="preview-context"
    >
      <TableOutlined />
      <span v-if="selectedDatasourceName">{{ selectedDatasourceName }}</span>
      <span
        v-if="selectedDatasourceName"
        class="preview-separator"
      >/</span>
      <strong>{{ currentTable.tableAlias || currentTable.tableName || currentTable.title }}</strong>
      <span v-if="currentTable.tableAlias && currentTable.tableName">{{ currentTable.tableName }}</span>
    </div>
    <div
      v-else
      class="preview-context preview-context--empty"
    >
      <span>{{ $t('请选择一个数据来源表查看源数据。') }}</span>
    </div>

    <div class="preview-selectors">
      <label>
        <span>{{ $t('数据来源') }}</span>
        <a-select
          v-model:value="selectedDatasourceId"
          class="preview-selector"
          show-search
          option-filter-prop="label"
          :options="datasourceOptions"
          :placeholder="$t('选择数据来源')"
          @change="handleDatasourceChange"
        />
      </label>
      <label>
        <span>{{ $t('表') }}</span>
        <a-select
          v-model:value="selectedTableKey"
          class="preview-selector preview-selector--table"
          show-search
          option-filter-prop="label"
          :options="tableOptions"
          :disabled="!filteredTables.length"
          :placeholder="$t('选择表')"
          @change="handleTableChange"
        />
      </label>
    </div>

    <WorkbenchManagedDataGrid
      v-if="previewMode === 'managed' && isManagedFileSource(currentTable)"
      :open="open"
      :project-id="projectId"
      :datasource-id="Number(currentTable.datasourceId || 0)"
      :table-name="currentTable.tableName || ''"
      :columns="currentTable.detail?.fields || currentTable.fields || []"
      :can-manage="canManage"
      @changed="loadPreview(1)"
    />

    <WorkbenchSourceKeyLookup
      v-else-if="open && previewMode === 'lookup' && canLookupKeys"
      :key="JSON.stringify([projectId, currentTable.key])"
      :project-id="projectId"
      :table="currentTable"
    />

    <WorkbenchDataPreviewPanel
      v-else
      :state="state"
      :page-count="pageCount"
      :numbered-pagination="numberedPagination"
      :can-go-previous="canGoPrevious"
      :can-go-next="canGoNext"
      :rows="rows"
      :columns="columns"
      :table="currentTable"
      :selected-datasource-name="selectedDatasourceName"
      :located-row-index="activeLocatedRowIndex"
      @change-page="changePage"
      @change-page-size="changePageSize"
      @restart="fetchPreview(1)"
    />
  </a-drawer>
</template>

<style scoped>
.preview-mode-tabs {
  display: flex;
  justify-content: center;
  margin-bottom: 12px;
}

.preview-title {
  display: grid;
  gap: 2px;
}

.preview-title small {
  color: #64748b;
  font-size: 12px;
  font-weight: 400;
}

.preview-context {
  min-width: 0;
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 8px;
  color: #64748b;
  font-size: 12px;
}

.preview-context strong {
  min-width: 0;
  overflow: hidden;
  color: #0f172a;
  font-size: 13px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.preview-context span {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.preview-context span + span::before {
  content: '/';
  margin-right: 8px;
  color: #cbd5e1;
}

.preview-context .preview-separator::before {
  content: none;
}

.preview-context--empty {
  min-height: 24px;
}

.preview-selectors {
  display: flex;
  align-items: end;
  gap: 10px;
  margin-bottom: 10px;
}

.preview-selectors label {
  min-width: 0;
  display: grid;
  gap: 4px;
  color: #64748b;
  font-size: 12px;
}

.preview-selector {
  width: 220px;
}

.preview-selector--table {
  width: min(360px, 42vw);
}

@media (max-width: 720px) {
  .preview-selectors {
    align-items: stretch;
    flex-direction: column;
  }

  .preview-selector,
  .preview-selector--table {
    width: 100%;
  }
}
</style>

<style>
.source-data-preview-drawer .ant-drawer-body {
  padding: 16px;
  overflow: auto;
}
</style>
