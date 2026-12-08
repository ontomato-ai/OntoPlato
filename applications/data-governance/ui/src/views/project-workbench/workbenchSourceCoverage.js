function finiteNumber(value) {
  if (value === null || value === undefined || value === '') return null
  const numberValue = Number(value)
  return Number.isFinite(numberValue) ? numberValue : null
}

// Attribute coverage is already expressed in percentage points by the workbench API.
export function attributeCoveragePercent(summary) {
  if (!(finiteNumber(summary?.total_attribute_count) > 0)) return null
  const rate = finiteNumber(summary.coverage_rate)
  return rate === null ? null : Math.round(Math.min(100, Math.max(0, rate)) * 10) / 10
}

function nonNegativeInteger(value, fallback = 0) {
  const numberValue = finiteNumber(value)
  if (numberValue === null) return fallback
  return Math.max(0, Math.round(numberValue))
}

function clampCount(value, total) {
  return Math.min(Math.max(0, value), Math.max(0, total))
}

function percentage(value, numerator, denominator) {
  const explicit = finiteNumber(value)
  if (explicit !== null) return Math.min(100, Math.max(0, Math.round(explicit * 10) / 10))
  if (!denominator) return 0
  return Math.round((numerator / denominator) * 1000) / 10
}

function fieldIsMapped(field = {}) {
  if (nonNegativeInteger(field.mappingCount) > 0) return true
  if (Array.isArray(field.mappings) && field.mappings.length > 0) return true
  const labels = [field.mappingSummary, field.mappingTargets, field.ontology]
    .map(value => String(value || '').trim())
    .filter(Boolean)
  return labels.some(value => value !== '未映射' && value !== '未配置')
}

function normalizeTables(sourceTables = []) {
  return Array.isArray(sourceTables) ? sourceTables : []
}

function buildCanvasFallback(sourceTables = []) {
  const tables = normalizeTables(sourceTables)
  const fields = tables.flatMap(table => (Array.isArray(table.fields) ? table.fields : []))
  const total = fields.length
  const mapped = fields.filter(fieldIsMapped).length
  const rate = percentage(null, mapped, total)
  const datasourceKeys = new Set(
    tables
      .map(table => String(table.datasourceId ?? table.datasource_id ?? table.datasourceName ?? '').trim())
      .filter(Boolean),
  )
  return {
    datasourceCount: datasourceKeys.size,
    tableCount: tables.length,
    total,
    mapped,
    modeled: mapped,
    unmapped: Math.max(0, total - mapped),
    mappedRate: rate,
    coverageRate: rate,
    ruleMissing: 0,
    status: total ? (rate >= 95 ? 'ready' : rate > 0 ? 'warning' : 'risk') : 'not_applicable',
    source: 'canvas_fields',
  }
}

/**
 * Normalize source-field coverage for the canvas status bar.
 * The persisted workbench summary is authoritative whenever its total exists;
 * the visible canvas fields are only a loading-time fallback.
 */
export function buildSourceCoverageSummary(sourceTables = [], coverageSummary = {}) {
  const backend = coverageSummary?.source_coverage
  const backendStatus = String(backend?.status || '').trim().toLowerCase()
  if (
    !backend
    || typeof backend !== 'object'
    || !Object.prototype.hasOwnProperty.call(backend, 'total_field_count')
    || ['error', 'failed', 'unavailable'].includes(backendStatus)
  ) {
    return buildCanvasFallback(sourceTables)
  }

  const total = nonNegativeInteger(backend.total_field_count)
  const mapped = clampCount(nonNegativeInteger(backend.mapped_field_count), total)
  const modeled = clampCount(
    nonNegativeInteger(backend.modeled_field_count, mapped),
    total,
  )
  const handled = clampCount(
    Object.prototype.hasOwnProperty.call(backend, 'handled_field_count')
      ? nonNegativeInteger(backend.handled_field_count)
      : modeled,
    total,
  )
  const unmapped = clampCount(
    Object.prototype.hasOwnProperty.call(backend, 'unmapped_field_count')
      ? nonNegativeInteger(backend.unmapped_field_count)
      : total - handled,
    total,
  )
  const tableCount = nonNegativeInteger(backend.table_count, normalizeTables(sourceTables).length)
  const fallbackDatasourceCount = new Set(
    normalizeTables(sourceTables)
      .map(table => String(table.datasourceId ?? table.datasource_id ?? table.datasourceName ?? '').trim())
      .filter(Boolean),
  ).size
  const datasourceCount = nonNegativeInteger(backend.datasource_count, fallbackDatasourceCount)

  return {
    datasourceCount,
    tableCount,
    total,
    mapped,
    modeled,
    handled,
    unmapped,
    // 字段覆盖率只算真正建成属性/映射的源字段；ignored 是“明确不建模”，
    // 计入 handled 但不计入 coverage，否则批量忽略模板字段会虚增覆盖率。
    mappedRate: percentage(backend.mapped_rate, mapped, total),
    handledRate: percentage(backend.handled_rate, handled, total),
    coverageRate: percentage(backend.mapped_rate, mapped, total),
    ruleMissing: nonNegativeInteger(backend.rule_missing_count),
    status: String(backend.status || (total ? 'warning' : 'not_applicable')),
    source: 'workbench_coverage_summary',
  }
}
