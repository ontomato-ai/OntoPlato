const descriptorFields = ['table', 'match_field', 'match_fields', 'return_field']
const compositeDictionaryTypes = new Set(['postgres', 'postgresql', 'excel', 'csv', 'json', 'parquet', 'tsv', 'sql', 'staging'])
export const supportsCompositeLookup = table => compositeDictionaryTypes.has(table?.datasourceType)
const isObject = value => value && typeof value === 'object' && !Array.isArray(value)
const isNestedDescriptor = value => isObject(value) && (
  descriptorFields.filter(key => Object.hasOwn(value, key)).length >= 2
  || Object.hasOwn(value, 'datasource_id') && Object.hasOwn(value, 'table')
)
const positiveId = value => (typeof value === 'string' || typeof value === 'number')
  && Number.isSafeInteger(Number(value)) && Number(value) > 0

export function tableLookupOf(lookup) {
  if (!isObject(lookup)) return null
  const nested = [lookup.lookup, lookup.lookup_map].find(isNestedDescriptor)
  if (nested) return { ...lookup, ...nested }
  return descriptorFields.some(key => Object.hasOwn(lookup, key)) ? lookup : null
}

export function inlineLookupMapping(lookup) {
  if (!isObject(lookup) || tableLookupOf(lookup)) return {}
  return [lookup.mapping, lookup.lookup, lookup.lookup_map].find(value => isObject(value) && Object.keys(value).length) || {}
}

export function lookupDefault(lookup) {
  if (!isObject(lookup)) return undefined
  return (tableLookupOf(lookup) || lookup).default
}

export function lookupWithDefault(lookup, value) {
  const result = { ...lookup }
  for (const key of ['lookup', 'lookup_map']) {
    if (isNestedDescriptor(result[key])) {
      result[key] = { ...result[key] }
      delete result[key].default
    }
  }
  if (value === '' || value === undefined) delete result.default
  else result.default = value
  return result
}

export function lookupIssue(rule) {
  const lookup = rule.params?.lookup
  const descriptor = tableLookupOf(lookup)
  if (!descriptor) {
    return Object.keys(inlineLookupMapping(lookup)).length || lookup?.allow_empty
      ? '' : '是查表映射，请添加至少一条内联对照，或配置查找表。'
  }
  if (rule.sources?.length !== 1 || rule.targets?.length !== 1) return '的表级查表只支持一个来源字段和一个目标属性。'
  const problem = tableLookupIssue(descriptor)
  return problem ? `的查找表${problem}` : ''
}

const validCompositeMatches = fields => Array.isArray(fields) && fields.length >= 2 && fields.length <= 8
  && fields.every(field => typeof field === 'string' && field.trim()) && new Set(fields).size === fields.length

export function tableLookupIssue(descriptor) {
  if (!positiveId(descriptor.datasource_id)) return '缺少数据来源，请重新选表。'
  if (!['table', 'return_field'].every(key => typeof descriptor[key] === 'string' && descriptor[key].trim())
      || (!validCompositeMatches(descriptor.match_fields) && !(typeof descriptor.match_field === 'string' && descriptor.match_field.trim()))) {
    return '需要配置表、匹配字段和返回字段。'
  }
  return ''
}

export function lookupTableKey(table) {
  return JSON.stringify([table.datasourceId, table.schemaName || '', table.lookupTableRef || '', table.tableName])
}

export function findLookupTable(lookup, tables) {
  if (!lookup) return undefined
  const matches = tables.filter(table => Number(lookup.datasource_id) === table.datasourceId
    && (!lookup.schema_name || lookup.schema_name === table.schemaName)
    && (lookup.table_ref ? lookup.table_ref === table.lookupTableRef
      : [table.tableName, table.lookupTableRef].includes(lookup.table)))
  return matches.length === 1 ? matches[0] : undefined
}

export function buildTableLookup(table, matchField, returnField) {
  if (!positiveId(table?.datasourceId) || !table.tableName) return null
  const fields = new Set((table.fields || []).map(field => field.name))
  const composite = Array.isArray(matchField)
  if (!returnField || !fields.has(returnField)) return null
  if (composite ? !supportsCompositeLookup(table) || !validCompositeMatches(matchField)
    || !matchField.every(field => fields.has(field)) : !fields.has(matchField)) return null
  return {
    datasource_id: Number(table.datasourceId),
    table: table.tableName,
    ...(table.schemaName ? { schema_name: table.schemaName } : {}),
    ...(table.lookupTableRef ? { table_ref: table.lookupTableRef } : {}),
    ...(composite ? { match_fields: [...matchField] } : { match_field: matchField }),
    return_field: returnField,
  }
}
