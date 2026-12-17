<script setup>
import { computed } from 'vue'
import { t } from '@/i18n'

const props = defineProps({
  columns: { default: () => [], type: Array },
  pageCount: { required: true, type: Number },
  numberedPagination: { type: Boolean, default: false },
  canGoPrevious: { type: Boolean, default: false },
  canGoNext: { type: Boolean, default: false },
  rows: { default: () => [], type: Array },
  selectedDatasourceName: { default: '', type: String },
  state: { required: true, type: Object },
  table: { default: null, type: Object },
  locatedRowIndex: { default: -1, type: Number },
})

const emit = defineEmits(['change-page', 'change-page-size', 'restart'])

const standardPageSizes = ['10', '20', '50', '100']
const numberedPageTotal = total => t('共 {0} 项', [total])
const tableTitle = computed(() => props.state.tableName || props.table?.title || t('数据预览'))
const pageSizeOptions = computed(() => [...new Set([...standardPageSizes.map(Number), props.state.pageSize])]
  .sort((a, b) => a - b)
  .map(value => ({ label: t('{0} 条', [value]), value })))

function handleNumberedPageChange(page, size) {
  if (size !== props.state.pageSize) emit('change-page-size', size)
  else emit('change-page', page)
}

function displayedRowNumber(record, index) {
  const pageRelative = ['cursor', 'single'].includes(props.state.pagination?.mode)
    || props.state.pagination?.filterScope === 'current_page'
  const offset = pageRelative ? 0 : (props.state.page - 1) * props.state.pageSize
  return Number(record.__rowMeta?.rowIndex ?? record.__rowMeta?.row_index ?? (offset + index)) + 1
}

const tableColumns = computed(() => [
  {
    fixed: 'left',
    key: '__preview_row_number',
    title: '#',
    width: 58,
  },
  ...props.columns.map(column => ({
    customHeaderCell: () => ({ class: 'preview-th--bounded' }),
    dataIndex: column.key,
    ellipsis: true,
    key: column.key,
    title: column.label,
    width: 160,
  })),
])

function displayValue(value) {
  if (value === null || value === undefined || value === '') return '-'
  if (Array.isArray(value)) return value.map(item => displayValue(item)).join('、') || '-'
  if (typeof value === 'object') {
    return Object.entries(value).slice(0, 4).map(([key, item]) => [key, displayValue(item)].join(': ')).join('；') || '-'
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

function rowClassName(record = {}, index = 0) {
  const classes = []
  const locatedIndex = Number(props.locatedRowIndex)
  if (Number.isInteger(locatedIndex) && locatedIndex >= 0) {
    const metadataIndex = Number(record.__rowMeta?.rowIndex ?? record.__rowMeta?.row_index)
    const rowIndex = Number.isInteger(metadataIndex)
      ? metadataIndex
      : (Number(props.state.page || 1) - 1) * Number(props.state.pageSize || 20) + index
    if (rowIndex === locatedIndex) classes.push('preview-row--located')
  }
  return classes.join(' ') || ''
}
</script>

<template>
  <div class="drawer-data-preview">
    <div class="data-preview-toolbar">
      <div class="data-preview-heading">
        <div class="data-preview-title-row">
          <strong>{{ tableTitle }}</strong>
          <span
            v-if="selectedDatasourceName"
            class="data-preview-source-chip"
          >
            {{ selectedDatasourceName }}
          </span>
        </div>
        <span v-if="state.hasResult" aria-live="polite">
          <template v-if="numberedPagination">{{ $t('第 {0} / {1} 页 · 本页 {2} 行', [state.page, pageCount, rows.length]) }}</template>
          <template v-else-if="state.pagination?.mode !== 'single'">{{ $t('第 {0} 页 · 本页 {1} 行', [state.page, rows.length]) }}</template>
          <template v-else>{{ $t('返回 {0} 行', [rows.length]) }}</template>
          <template v-if="state.sampled"> {{ $t('· 抽样预览') }}</template>
          <template v-if="!numberedPagination && state.totalCount !== null"> · {{ $t('共 {0} 行', [state.totalCount]) }}</template>
          <template v-else-if="state.pagination && state.totalCount === null"> · {{ $t('总数未知') }}</template>
        </span>
        <span v-if="state.pagination?.filterScope === 'current_page'">
          {{ $t('筛选仅作用于当前页，空页不代表全量无匹配。') }}
        </span>
      </div>
    </div>

    <div v-if="state.error" class="drawer-preview-error" role="alert">
      {{ state.error }}
      <template v-if="state.hasResult">{{ $t('仍显示上次成功读取的结果。') }}</template>
      <a-button
        v-if="state.errorCode === 'api_preview_invalid_page_token'"
        size="small"
        @click="emit('restart')"
      >{{ $t('从第一页重新读取') }}</a-button>
    </div>
    <div v-if="state.loading && !state.hasResult" class="drawer-preview-empty">
      {{ $t('正在读取预览数据...') }}
    </div>
    <div v-else-if="state.hasResult && !rows.length" class="drawer-preview-empty">
      {{ state.samplingMeta?.empty_reason === 'schema_only_import'
        ? $t('本次只迁移了表结构，请补充业务行后再预览数据。')
        : $t('本页暂无可预览数据。') }}
    </div>
    <a-table
      v-else-if="rows.length"
      class="data-preview-table"
      size="small"
      :columns="tableColumns"
      :data-source="rows"
      :pagination="false"
      :loading="state.loading"
      :scroll="{ x: 'max-content', y: 'calc(100vh - 330px)' }"
      table-layout="fixed"
      :row-class-name="rowClassName"
      row-key="__rowKey"
    >
      <template #bodyCell="{ column, record, value, index }">
        <template v-if="column.key === '__preview_row_number'">
          {{ displayedRowNumber(record, index) }}
        </template>
        <span
          v-else
          class="drawer-cell-text"
          :title="capCellText(value, CELL_TITLE_MAX)"
        >
          {{ capCellText(value, CELL_TEXT_MAX) }}
        </span>
      </template>
    </a-table>

    <div v-if="state.hasResult" class="data-preview-controls">
      <a-pagination
        v-if="numberedPagination"
        size="small"
        :current="state.page"
        :page-size="state.pageSize"
        :total="state.totalCount"
        :show-total="numberedPageTotal"
        :show-size-changer="true"
        :page-size-options="standardPageSizes"
        :disabled="state.loading"
        show-less-items
        @change="handleNumberedPageChange"
      />
      <template v-else>
        <label class="preview-page-size">
          <span>{{ $t('每页') }}</span>
          <a-select
            size="small"
            :value="state.pageSize"
            :options="pageSizeOptions"
            :disabled="state.loading"
            @change="emit('change-page-size', $event)"
          />
        </label>
        <template v-if="state.pagination?.mode !== 'single'">
          <a-button size="small" :disabled="state.loading || !canGoPrevious" @click="emit('change-page', state.page - 1)">
            {{ $t('上一页') }}
          </a-button>
          <a-button size="small" :disabled="state.loading || !canGoNext" @click="emit('change-page', state.page + 1)">
            {{ $t('下一页') }}
          </a-button>
        </template>
      </template>
    </div>
  </div>
</template>

<style scoped>
.drawer-data-preview { min-width: 0; }
.data-preview-toolbar { margin-top: 10px; }
.data-preview-heading { min-width: 0; display: flex; flex-direction: column; gap: 3px; }
.data-preview-title-row { min-width: 0; display: flex; align-items: center; gap: 8px; }
.data-preview-heading strong { min-width: 0; color: #0f172a; font-size: 13px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.data-preview-heading > span { color: #64748b; font-size: 12px; }
.data-preview-source-chip { max-width: 180px; height: 22px; display: inline-flex; align-items: center; padding: 0 8px; border: 1px solid #e2e8f0; border-radius: 999px; background: #f8fafc; color: #475569; font-size: 12px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.data-preview-controls { display: flex; justify-content: flex-end; align-items: center; flex-wrap: wrap; gap: 8px; margin-top: 12px; }
.preview-page-size { display: flex; align-items: center; gap: 6px; color: #64748b; }
.preview-page-size .ant-select { min-width: 86px; }
.drawer-preview-error, .drawer-preview-empty { margin-top: 10px; padding: 18px; border: 1px dashed #cbd5e1; border-radius: 6px; background: #f8fafc; color: #64748b; text-align: center; }
.drawer-preview-error { border-color: #fecaca; background: #fef2f2; color: #b91c1c; }
.data-preview-table { margin-top: 10px; }
.drawer-cell-text { display: block; min-width: 0; max-width: 300px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
:deep(.preview-row--located td) { background: #fef9c3; box-shadow: inset 3px 0 0 #f59e0b; }
/* 字段列最大布局约束：列头与单元格都限制最大宽度，防止超长内容无限横向扩展 */
:deep(.preview-th--bounded),
:deep(.preview-cell--bounded) { max-width: 300px; }

@media (max-width: 900px) {
  .data-preview-toolbar { align-items: stretch; flex-direction: column; }
  .data-preview-controls { flex-wrap: wrap; }
}
</style>


