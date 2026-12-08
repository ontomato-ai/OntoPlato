import { computed, reactive } from 'vue'
import { normalizePreviewResponse } from '@/utils/dataAccessPreview'
import { t } from '@/i18n'


export function useWorkbenchDataPreview({ api, projectId, selectedTableNode, pageSize = 20 }) {
  let requestGeneration = 0
  const cursorTokens = new Map()
  const state = reactive({
    loading: false,
    error: '',
    errorCode: '',
    tableKey: '',
    datasourceId: null,
    tableName: '',
    tableRef: '',
    schemaName: '',
    page: 1,
    pageSize: Number(pageSize || 20),
    columns: [],
    rows: [],
    rowMetadata: [],
    pagination: null,
    hasResult: false,
    totalCount: null,
    returnedCount: 0,
    sampled: false,
    strategy: '',
    samplingMeta: {},
  })

  const pageCount = computed(() => Math.max(Math.ceil((state.totalCount ?? 0) / state.pageSize), 1))
  const numberedPagination = computed(() => state.hasResult && (!state.pagination || state.pagination.supportsPageJump))
  const canGoPrevious = computed(() => state.page > 1 && state.pagination?.mode !== 'single')
  const canGoNext = computed(() => state.pagination?.hasMore ?? (state.page < pageCount.value))
  // 用户 2026-10-20：API 源的预览列是稳定字段 ID（如明道云 6acaff…），直接当表头不可读。
  // 用来源表结构里的业务名/中文名做表头，字段 ID 仍作为数据索引（key）。
  const fieldLabelByKey = computed(() => {
    const map = new Map()
    for (const field of (selectedTableNode.value?.detail?.fields || [])) {
      const key = String(field.name || '').trim()
      if (!key) continue
      map.set(key, String(field.alias || '').trim())
    }
    return map
  })
  const columns = computed(() => {
    const rawColumns = state.columns?.length
      ? state.columns
      : (selectedTableNode.value?.detail?.fields || []).map(field => ({
          name: field.name,
          comment: field.alias,
          type: field.type,
        }))
    return rawColumns.map((column, index) => {
      if (typeof column === 'string') {
        return { key: column, label: fieldLabelByKey.value.get(column) || column }
      }
      const key = column.name || column.field_name || column.column_name || column.key || `column_${index + 1}`
      return {
        key,
        label: column.comment || column.label || column.name_zh || fieldLabelByKey.value.get(key) || key,
        type: column.type || column.data_type || '',
      }
    })
  })
  const rows = computed(() => {
    const resolvedColumns = columns.value
    return (state.rows || []).map((row, rowIndex) => {
      const metadata = state.rowMetadata?.[rowIndex] || {}
      const stableKey = metadata.rowKey || metadata.row_key || `row-${rowIndex}`
      if (Array.isArray(row)) {
        const values = resolvedColumns.reduce((acc, column, index) => {
          acc[column.key] = row[index]
          return acc
        }, {})
        return { ...values, __rowKey: stableKey, __rowMeta: metadata }
      }
      return { ...(row || {}), __rowKey: stableKey, __rowMeta: metadata }
    })
  })

  function getTablePreviewKey(node = {}) {
    return JSON.stringify([projectId.value, node.datasourceId, node.tableName || node.title, node.tableRef, node.schemaName])
  }

  function resetForTable(node = {}) {
    requestGeneration += 1
    state.loading = false
    state.error = ''
    state.tableKey = getTablePreviewKey(node)
    state.datasourceId = node.datasourceId || null
    state.tableName = node.tableName || node.title || ''
    state.tableRef = node.tableRef || node.detail?.basic?.find(item => item.label === '表引用')?.value || ''
    state.schemaName = node.schemaName || node.detail?.basic?.find(item => item.label === 'Schema')?.value || ''
    state.page = 1
    state.columns = []
    state.rows = []
    state.rowMetadata = []
    state.totalCount = null
    state.pagination = null
    state.hasResult = false
    state.errorCode = ''
    cursorTokens.clear()
    state.returnedCount = 0
    state.sampled = false
    state.strategy = ''
    state.samplingMeta = {}
  }

  async function fetchPreview(page, requestedSize = state.pageSize) {
    const table = selectedTableNode.value
    if (!table?.datasourceId || !table?.tableName) {
      resetForTable()
      state.error = t('请选择可预览的数据表。')
      return false
    }
    const nextKey = getTablePreviewKey(table)
    if (state.tableKey !== nextKey) resetForTable(table)
    const normalizedPage = Math.max(Math.trunc(Number(page ?? state.page) || 1), 1)
    const cursorMode = state.pagination?.mode === 'cursor'
    const pageToken = cursorMode && normalizedPage > 1 ? cursorTokens.get(normalizedPage) : undefined
    if (cursorMode && normalizedPage > 1 && !pageToken) return false

    const generation = ++requestGeneration
    const isCurrentRequest = () => generation === requestGeneration && nextKey === getTablePreviewKey(selectedTableNode.value || {})
    state.loading = true
    state.error = ''
    state.errorCode = ''
    try {
      const response = await api.dataAccess.previewData(table.datasourceId, {
        project_id: projectId.value,
        table_name: table.tableName || table.title,
        table_ref: table.tableRef || undefined,
        schema_name: table.schemaName || undefined,
        limit: requestedSize,
        offset: cursorMode ? 0 : (normalizedPage - 1) * requestedSize,
        ...(pageToken ? { page_token: pageToken } : {}),
      }, { silentError: true, noCache: true })
      const normalized = normalizePreviewResponse(response.data || response)
      if (!isCurrentRequest()) return false

      // 只在读取成功后更新已显示的页、页大小和游标；旧页重读后，下游游标以新回执为准。
      for (const tokenPage of cursorTokens.keys()) {
        if (tokenPage > normalizedPage || normalized.pagination?.mode !== 'cursor') cursorTokens.delete(tokenPage)
      }
      if (normalized.pagination?.mode === 'cursor' && normalized.pagination.hasMore) {
        cursorTokens.set(normalizedPage + 1, normalized.pagination.nextPageToken)
      }
      state.page = normalizedPage
      state.pageSize = normalized.pagination?.pageSize ?? requestedSize
      state.pagination = normalized.pagination
      state.hasResult = true
      state.columns = normalized.columns
      state.rows = normalized.rows
      state.totalCount = normalized.totalCount
      state.returnedCount = normalized.returnedCount || state.rows.length
      state.rowMetadata = normalized.rowMetadata || []
      state.sampled = normalized.sampled
      state.strategy = normalized.strategy || ''
      state.samplingMeta = normalized.samplingMeta || {}
      state.tableName = normalized.tableName || table.tableName || table.title
      state.tableRef = normalized.tableRef || table.tableRef || ''
      return true
    } catch (error) {
      if (!isCurrentRequest()) return false
      const detail = error?.response?.data?.detail
      state.errorCode = detail?.code || error?.response?.data?.code || ''
      state.error = detail?.message || (typeof detail === 'string' && detail) || error?.response?.data?.message || error?.message || t('数据预览加载失败')
      return false
    } finally {
      if (generation === requestGeneration) state.loading = false
    }
  }

  function changePage(page) {
    const nextPage = Number(page)
    if (!Number.isSafeInteger(nextPage) || nextPage < 1 || !state.hasResult || nextPage === state.page) return false
    if (numberedPagination.value) {
      if (nextPage > pageCount.value) return false
    } else {
      const isPrevious = nextPage === state.page - 1 && canGoPrevious.value
      const isNext = nextPage === state.page + 1 && canGoNext.value
      if (!isPrevious && !isNext) return false
    }
    return fetchPreview(nextPage)
  }

  function changePageSize(nextPageSize) {
    const normalized = Math.trunc(Number(nextPageSize))
    if (!Number.isSafeInteger(normalized) || normalized < 1 || normalized > 1000 || normalized === state.pageSize) return false
    return fetchPreview(1, normalized)
  }

  return {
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
  }
}
