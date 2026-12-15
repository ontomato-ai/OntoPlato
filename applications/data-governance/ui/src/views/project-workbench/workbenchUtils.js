import { t } from '@/i18n'
export function displayDate(value) {
  if (!value) return '-'
  return String(value).replace('T', ' ').slice(0, 19)
}

export function firstNonEmpty(...values) {
  return values.find(value => value !== undefined && value !== null && String(value).trim() !== '') || ''
}

export function normalizeTableDisplayAlias(value = '') {
  // harness 元数据（JSON 对象）曾写入 table_comment，不能成为表标签
  // （SSO 分支 03c698aa 的同类修复）。普通文本注释仍是合法展示别名。
  const text = String(value || '').trim()
  if (!text) return ''
  try {
    const parsed = JSON.parse(text)
    if (parsed && typeof parsed === 'object') return ''
  } catch {
    // 保持普通文本注释原样。
  }
  return text
}

export function normalizeApiList(payload, key = '') {
  const body = payload?.data || payload || {}
  if (Array.isArray(body)) return body
  if (key && Array.isArray(body[key])) return body[key]
  if (Array.isArray(body.items)) return body.items
  if (Array.isArray(body.results)) return body.results
  if (Array.isArray(body.sources)) return body.sources
  if (Array.isArray(body.tables)) return body.tables
  return []
}

export function normalizeColumnName(column = {}, fallbackIndex = 0) {
  if (typeof column === 'string') return column
  return firstNonEmpty(column.name, column.field_name, column.column_name, column.key, `field_${fallbackIndex + 1}`)
}

export function buildSourceFieldKey(tableName, fieldName, datasourceId = '') {
  const datasource = String(datasourceId || '').trim()
  const table = String(tableName || '').toLowerCase()
  const field = String(fieldName || '').toLowerCase()
  return datasource
    ? `source-field:${datasource}:${table}:${field}`
    : `source-field:${table}:${field}`
}

export function buildRelationKey(relation = {}) {
  return String(
    relation.relationship_key
      || relation.relation_key
      || relation.id
      || relation.relation_id
      || `${relation.from_class || ''}__${relation.to_class || ''}__${relation.edge_name || relation.edge_alias || relation.name || ''}`,
  )
}

export function buildRelationGroupKey(relation = {}) {
  return String(relation.edge_alias || relation.relation_alias || relation.predicate_zh || relation.edge_name || relation.predicate_en || relation.name || relation.relation_type || t('未命名关系'))
}

export function normalizeKnowledgeText(value = '') {
  return String(value || '').toLowerCase()
}

export function uniqueNonEmptyStrings(values = []) {
  return Array.from(new Set((values || []).map(item => String(item || '').trim()).filter(Boolean)))
}

export const ONTOLOGY_DOMAIN_COLORS = [
  '#2563eb',
  '#16a34a',
  '#dc2626',
  '#d97706',
  '#7c3aed',
  '#0891b2',
  '#be185d',
  '#4d7c0f',
  '#9333ea',
  '#ea580c',
  '#0f766e',
  '#475569',
  '#c026d3',
  '#0284c7',
]

export function resolveOntologyDomainColor(domainKey = '', domains = []) {
  const normalizedKey = String(domainKey || '')
  const domainList = Array.isArray(domains) ? domains : []
  const domain = domainList.find(item => {
    const keys = [
      item?.id,
      item?.name,
      item?.name_zh,
      item?.domain_id,
      item?.domain_key,
      item?.domain_name,
    ].map(value => String(value || '')).filter(Boolean)
    return keys.includes(normalizedKey)
  })
  const rawColor = String(domain?.color || '').trim()
  if (rawColor) return rawColor
  const index = Math.max(0, domainList.findIndex(item => {
    const keys = [
      item?.id,
      item?.name,
      item?.name_zh,
      item?.domain_id,
      item?.domain_key,
      item?.domain_name,
    ].map(value => String(value || '')).filter(Boolean)
    return keys.includes(normalizedKey)
  }))
  return ONTOLOGY_DOMAIN_COLORS[index % ONTOLOGY_DOMAIN_COLORS.length] || '#94a3b8'
}
