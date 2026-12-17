import { t } from '@/i18n'

function normalizeValue(value) {
  if (value === null || value === undefined) return ''
  if (typeof value === 'object') {
    return normalizeValue(value.value ?? value.label ?? value.name ?? value.key ?? '')
  }
  return String(value).trim()
}

function sourceFieldKey(field = {}) {
  return [field.tableName, field.fieldName].filter(Boolean).join('.')
}

function collectFieldProfileValues(field = {}) {
  const values = []
  ;[
    field.sampleValues,
    field.sample_values,
    field.distinctValues,
    field.distinct_values,
    field.enumValues,
    field.enum_values,
    field.values,
    field.profile?.enum_values,
    field.profile?.enumValues,
    field.profile?.top_values,
    field.profile?.topValues,
  ].forEach(value => {
    if (Array.isArray(value)) values.push(...value)
  })
  return values
}

function readRealSampleValueForSourceField(row = {}, field = {}) {
  const snapshots = [
    row,
    row.raw,
    row.sourceSnapshot,
    row.source_snapshot,
    row.sourceValues,
    row.source_values,
    row.values,
  ].filter(value => value && typeof value === 'object')
  const keys = [
    field.fieldName,
    field.fieldAlias,
    sourceFieldKey(field),
    [field.tableName, field.fieldName].filter(Boolean).join('.'),
    [field.tableAlias, field.fieldAlias || field.fieldName].filter(Boolean).join('.'),
  ].filter(Boolean)
  for (const snapshot of snapshots) {
    for (const key of keys) {
      if (Object.prototype.hasOwnProperty.call(snapshot, key)) return snapshot[key]
    }
  }
  return undefined
}

export function collectEnumSourceValuesForField(field = {}, sampleRows = []) {
  const candidates = collectFieldProfileValues(field)
  ;(Array.isArray(sampleRows) ? sampleRows : []).forEach(row => {
    const value = readRealSampleValueForSourceField(row, field)
    if (normalizeValue(value)) candidates.push(value)
  })
  return Array.from(new Set(candidates.map(normalizeValue).filter(Boolean)))
}

export function buildEnumSourceValueOptions({
  sourceFields = [],
  sampleRows = [],
  limit = 80,
} = {}) {
  const values = new Map()
  ;(Array.isArray(sourceFields) ? sourceFields : []).forEach(field => {
    collectEnumSourceValuesForField(field, sampleRows).forEach(value => {
      if (!values.has(value)) values.set(value, { value, label: value })
    })
  })
  return Array.from(values.values()).slice(0, limit)
}

export function buildEnumMappingRows(sampleRows = [], sourceField = '', existingMappings = {}) {
  const byValue = new Map()
  const rows = []
  for (const row of sampleRows || []) {
    const sourceValue = normalizeValue(row?.[sourceField])
    if (!sourceValue) continue
    byValue.set(sourceValue, (byValue.get(sourceValue) || 0) + 1)
  }
  for (const [sourceValue, sampleCount] of byValue.entries()) {
    rows.push({
      key: sourceValue,
      sourceValue,
      businessLabel: existingMappings?.[sourceValue] || '',
      sampleCount,
    })
  }
  for (const sourceValue of Object.keys(existingMappings || {})) {
    if (!sourceValue || byValue.has(sourceValue)) continue
    rows.push({
      key: sourceValue,
      sourceValue,
      businessLabel: existingMappings[sourceValue] || '',
      sampleCount: 0,
    })
  }
  return rows
}

export function enumRowsToMappings(rows = []) {
  const mappings = {}
  for (const row of rows || []) {
    const sourceValue = normalizeValue(row?.sourceValue)
    const businessLabel = normalizeValue(row?.businessLabel)
    if (!sourceValue || !businessLabel) continue
    mappings[sourceValue] = businessLabel
  }
  return mappings
}

export function getEnumMappingRowIssues(rows = []) {
  const issues = []
  for (const row of rows || []) {
    const sourceValue = normalizeValue(row?.sourceValue)
    const businessLabel = normalizeValue(row?.businessLabel)
    if (!sourceValue && !businessLabel) continue
    if (!sourceValue) issues.push(t('存在未填写源值的枚举行'))
    if (!businessLabel) issues.push(t('源值“{0}”还没有填写业务标签', [sourceValue]))
  }
  return Array.from(new Set(issues))
}
