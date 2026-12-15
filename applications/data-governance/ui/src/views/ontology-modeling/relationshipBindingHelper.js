import { RELATIONSHIP_MAPPING_VERSION } from './objectRelationshipDefinition.js'

// 精确匹配完整来源作用域，不能在同名表之间猜测。
export function relationshipMappingTable(mapping = {}, tables = []) {
  return tables.find(table => Number(mapping.datasource_id) === Number(table.datasourceId ?? table.datasource_id ?? table.dataSourceId ?? table.data_source_id)
    && String(mapping.table_name || '') === String(table.tableName || table.table_name || table.name || table.title || table.tableRef || '')
    && String(mapping.schema_name || '') === String(table.schemaName || table.schema_name || table.schema || '')
    && (!mapping.table_ref || String(mapping.table_ref) === String(table.tableRef || table.table_ref || ''))) || null
}

export function junctionMappingForTable(table) {
  if (!table) return {}
  const mapping = { version: RELATIONSHIP_MAPPING_VERSION, kind: 'junction',
    datasource_id: Number(table.datasourceId ?? table.datasource_id ?? table.dataSourceId ?? table.data_source_id),
    table_name: String(table.tableName || table.table_name || table.name || table.title || table.tableRef || ''),
    source_conditions: [], target_conditions: [] }
  const schema = table.schemaName || table.schema_name || table.schema
  const ref = table.tableRef || table.table_ref
  if (schema) mapping.schema_name = schema
  if (ref) mapping.table_ref = ref
  return mapping
}

export function relationshipMappingIssues(mapping = {}, tables = [], sourceAttributes = [], targetAttributes = []) {
  if (!Object.keys(mapping).length) return []
  if (mapping.version !== RELATIONSHIP_MAPPING_VERSION || mapping.kind !== 'junction') return ['version']
  const table = relationshipMappingTable(mapping, tables)
  const issues = []
  if (!table || !Number.isInteger(mapping.datasource_id) || mapping.datasource_id <= 0) issues.push('table')
  const fields = new Set((table?.fields || table?.columns || []).map(field => String(field.fieldName || field.field_name || field.name || field.column_name || field.key || '')))
  for (const side of ['source', 'target']) {
    const keys = new Set((side === 'source' ? sourceAttributes : targetAttributes).map(item => item.value))
    const rows = mapping[`${side}_conditions`]
    if (!Array.isArray(rows) || !rows.length) issues.push(`${side}_conditions`)
    for (const row of Array.isArray(rows) ? rows : []) {
      if (!fields.has(row.relationship_field)) issues.push(`${side}_field`)
      if (!keys.has(row.object_attribute)) issues.push(`${side}_attribute`)
    }
  }
  return issues
}
