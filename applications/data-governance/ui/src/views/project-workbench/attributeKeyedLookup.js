export function readAttributeKeyedLookup(mappings = []) {
  for (const mapping of mappings) {
    const raw = mapping.rawDefinition || mapping
    const lookup = (raw.semantic_mapping || mapping.semanticMapping)?.lookup
    if (lookup && ['one', 'many'].includes(lookup.cardinality) && Array.isArray(lookup.driver_fields)) return lookup
  }
  return null
}

export const MAX_ATTRIBUTE_LOOKUP_KEYS = 8

export function buildAttributeKeyedLookupRequest({
  entityKey, attributeKey, driverFields, datasourceId, tableName, matchFields, returnField, cardinality,
}) {
  const completeFields = fields => Array.isArray(fields) && fields.length > 0 && fields.length <= MAX_ATTRIBUTE_LOOKUP_KEYS
    && fields.every(field => typeof field === 'string' && field.trim())
    && new Set(fields).size === fields.length
  if (!entityKey || !attributeKey || !Number.isSafeInteger(Number(datasourceId)) || Number(datasourceId) < 1
    || !tableName || !returnField || !['one', 'many'].includes(cardinality)
    || !completeFields(driverFields) || !completeFields(matchFields) || driverFields.length !== matchFields.length) return null
  return {
    entity_key: entityKey,
    attribute_key: attributeKey,
    driver_fields: [...driverFields],
    datasource_id: Number(datasourceId),
    table_name: tableName,
    match_fields: [...matchFields],
    return_field: returnField,
    cardinality,
  }
}
