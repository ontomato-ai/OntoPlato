/**
 * Normalize quality evidence once so every UI entry point uses the same
 * source-row identity. DatasourceRow.row_index is zero based; row_number is
 * retained only as a legacy display alias.
 */
export function normalizeQualityFindingLocator(raw = {}) {
  const sourceRef = raw.sourceRef && typeof raw.sourceRef === 'object'
    ? raw.sourceRef
    : (raw.source_ref && typeof raw.source_ref === 'object' ? raw.source_ref : {})
  const sampleRows = (raw.sampleRows || raw.sample_rows || sourceRef.sample_rows || [])
    .map(value => Number(value))
    .filter(value => Number.isInteger(value) && value >= 0)
  const legacyRowNumber = Number(raw.rowNumber ?? raw.row_number)
  const rowCandidate = raw.rowIndex
    ?? raw.row_index
    ?? sampleRows[0]
    ?? (Number.isInteger(legacyRowNumber) && legacyRowNumber > 0 ? legacyRowNumber - 1 : null)
  const rowIndex = Number(rowCandidate)
  const sampleValues = raw.sampleValues || raw.sample_values || sourceRef.sample_values || []
  const rowNumber = Number.isInteger(legacyRowNumber) && legacyRowNumber > 0
    ? legacyRowNumber
    : (Number.isInteger(rowIndex) && rowIndex >= 0 ? rowIndex + 1 : null)
  return {
    findingId: String(raw.findingId || raw.finding_id || '').trim(),
    qualityRunId: String(raw.qualityRunId || raw.quality_run_id || sourceRef.quality_run_id || '').trim(),
    datasourceId: Number(raw.datasourceId ?? raw.datasource_id ?? 0) || 0,
    tableName: String(raw.tableName || raw.table_name || raw.table || '').trim(),
    fieldName: String(raw.fieldName || raw.field_name || raw.field || '').trim(),
    rowIndex: Number.isInteger(rowIndex) && rowIndex >= 0 ? rowIndex : (sampleRows[0] ?? null),
    rowNumber,
    sampleRows: [...new Set(sampleRows)],
    sampleValues: Array.isArray(sampleValues) ? sampleValues : [],
  }
}

/**
 * Resolve either a finding row or a table group to one evidence-bearing
 * locator. A group uses its first concrete finding; it never falls back to a
 * table-only toast when row evidence exists.
 */
export function resolveQualityFindingLocator(target = {}) {
  const candidate = Array.isArray(target.items)
    ? (target.items.find(item => item && (item.rowIndex != null || item.rowNumber != null || item.sampleRows?.length)) || target.items[0] || target)
    : target
  return normalizeQualityFindingLocator({
    ...candidate,
    datasourceId: candidate?.datasourceId ?? target.datasourceId,
    tableName: candidate?.tableName || target.tableName,
    fieldName: candidate?.fieldName || target.fieldName,
  })
}
