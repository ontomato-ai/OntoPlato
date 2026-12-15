// 2026-10-14 用户要求：预览不再做行级"有没有问题"的判定，因此这里也不再归一化
// row_metadata / issue_scope / filtered_count（后端预览接口同样不再返回它们）。
// 本体数据预览（api.ontology.generateDataPreview）的 cell_issues 是另一条链路，不在这里。
export function normalizePreviewResponse(payload = {}) {
  const totalCount = Number(payload.total_count ?? payload.returned_count ?? 0)
  const returnedCount = Number(payload.returned_count ?? 0)
  const samplingMeta = normalizeSamplingMeta(payload.sampling_meta || payload.samplingMeta || {})
  const pagination = normalizePreviewPagination(payload.pagination)

  return {
    columns: payload.columns || [],
    rows: payload.rows || [],
    totalCount: pagination ? pagination.totalCount : (Number.isFinite(totalCount) ? totalCount : 0),
    pagination,
    returnedCount: Number.isFinite(returnedCount) ? returnedCount : 0,
    sampled: Boolean(payload.sampled),
    strategy: payload.strategy || '',
    tableName: payload.table_name || '',
    tableRef: payload.table_ref || payload.table_name || '',
    samplingMeta,
  }
}

function normalizePreviewPagination(raw) {
  if (!['page', 'offset', 'cursor', 'single'].includes(raw?.mode)) return null
  const knownTotal = raw.total_known === true && Number.isSafeInteger(raw.total_count) && raw.total_count >= 0
  const nextPageToken = typeof raw.next_page_token === 'string' ? raw.next_page_token : ''
  return {
    mode: raw.mode,
    pageSize: Number.isSafeInteger(raw.page_size) && raw.page_size > 0 ? raw.page_size : null,
    totalCount: knownTotal ? raw.total_count : null,
    hasMore: raw.mode !== 'single' && raw.has_more === true && (raw.mode !== 'cursor' || Boolean(nextPageToken)),
    nextPageToken,
    supportsPageJump: knownTotal && ['page', 'offset'].includes(raw.mode) && raw.supports_page_jump === true,
    filterScope: raw.filter_scope,
    projectionScope: raw.projection_scope,
  }
}

function normalizeSamplingMeta(raw = {}) {
  const rowCountConsistency = raw.row_count_consistency || raw.rowCountConsistency || null
  return {
    ...raw,
    rowCountConsistency: rowCountConsistency
      ? {
          status: rowCountConsistency.status || '',
          schemaRowCount: Number(rowCountConsistency.schema_row_count ?? rowCountConsistency.schemaRowCount ?? 0),
          persistedRowCount: Number(rowCountConsistency.persisted_row_count ?? rowCountConsistency.persistedRowCount ?? 0),
        }
      : null,
  }
}
