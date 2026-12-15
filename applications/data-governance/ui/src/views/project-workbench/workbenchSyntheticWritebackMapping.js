function text(value) {
  return String(value || '').trim()
}

function identifier(value) {
  const raw = text(value).split('.').pop()?.replace(/^[`"\[]|[`"\]]$/g, '') || ''
  return raw.toLowerCase().replace(/[^a-z0-9\u4e00-\u9fff]+/g, '')
}

function identifierVariants(value) {
  const raw = text(value).split('.').pop()?.replace(/^[`"\[]|[`"\]]$/g, '') || ''
  const normalized = raw.toLowerCase()
  const variants = new Set([identifier(normalized)])
  for (const prefix of ['af_', 'tb_', 'tbl_', 't_', 'dim_', 'fact_']) {
    if (normalized.startsWith(prefix)) variants.add(identifier(normalized.slice(prefix.length)))
  }
  return variants
}

function schemaNames(schema = {}) {
  return [schema.table_name, schema.table_ref, schema.name].filter(Boolean)
}

function schemaMatchesName(schema, candidate) {
  const candidateVariants = identifierVariants(candidate)
  return schemaNames(schema).some(name => (
    [...identifierVariants(name)].some(item => candidateVariants.has(item))
  ))
}

function targetColumnMap(schema = {}) {
  const result = new Map()
  for (const column of schema.columns || []) {
    const name = text(column.name || column.column_name)
    if (!name) continue
    for (const variant of identifierVariants(name)) {
      if (variant && !result.has(variant)) result.set(variant, name)
    }
  }
  return result
}

export function buildSyntheticFieldMapping(table = {}, schema = {}) {
  const targetColumns = targetColumnMap(schema)
  const fieldMapping = {}
  const unresolvedFields = []
  for (const column of table.columns || []) {
    const sourceName = text(column.name)
    const hints = (column.source_field_hints || []).filter(item => {
      const tableName = text(item?.table_name)
      return !tableName || schemaMatchesName(schema, tableName)
    })
    const candidates = [
      ...hints.map(item => item.field_name),
      sourceName,
    ].filter(Boolean)
    let targetName = ''
    for (const candidate of candidates) {
      targetName = [...identifierVariants(candidate)]
        .map(variant => targetColumns.get(variant))
        .find(Boolean) || ''
      if (targetName) break
    }
    if (targetName) fieldMapping[sourceName] = targetName
    else unresolvedFields.push({
      name: sourceName,
      label: column.display_name || column.semantic_name || sourceName,
    })
  }
  return {
    field_mapping: fieldMapping,
    matched_field_count: Object.keys(fieldMapping).length,
    total_field_count: (table.columns || []).length,
    unresolved_fields: unresolvedFields,
  }
}

function tableMatchScore(table = {}, schema = {}) {
  const sourceHints = table.source_table_hints || []
  if (sourceHints.some(hint => schemaMatchesName(schema, hint))) {
    return { score: 1000, source: 'source_hint' }
  }
  if (schemaMatchesName(schema, table.table_name)) {
    return { score: 850, source: 'object_name' }
  }
  const fields = buildSyntheticFieldMapping(table, schema)
  const total = Math.max(1, fields.total_field_count)
  const coverage = fields.matched_field_count / total
  const eligible = fields.matched_field_count >= Math.min(2, total) && coverage >= 0.7
  return {
    score: eligible ? Math.round(coverage * 500) : 0,
    source: eligible ? 'field_coverage' : 'none',
  }
}

export function buildSyntheticWritebackMappings(tables = [], schemas = []) {
  return Object.fromEntries((tables || []).map(table => {
    const ranked = (schemas || [])
      .map(schema => ({ schema, ...tableMatchScore(table, schema) }))
      .sort((left, right) => right.score - left.score)
    const best = ranked[0]
    const next = ranked[1]
    const uniqueEnough = best?.score > 0 && (!next || best.score - next.score >= 80)
    const target = uniqueEnough ? best.schema : null
    const fields = target ? buildSyntheticFieldMapping(table, target) : {
      field_mapping: {},
      matched_field_count: 0,
      total_field_count: (table.columns || []).length,
      unresolved_fields: (table.columns || []).map(column => ({
        name: column.name,
        label: column.display_name || column.name,
      })),
    }
    return [table.table_name, {
      target_table: target?.table_name || '',
      ...fields,
      match_source: target ? best.source : 'none',
      auto_matched: Boolean(target),
    }]
  }))
}

export function applySyntheticTargetTable(table = {}, schema = {}) {
  return {
    target_table: schema?.table_name || '',
    ...buildSyntheticFieldMapping(table, schema),
    match_source: 'manual_table',
    auto_matched: false,
  }
}

