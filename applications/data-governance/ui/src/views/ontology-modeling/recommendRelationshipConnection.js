import { createRelationshipDefinition, isObjectRelationship, relationshipAttributeOptions } from './objectRelationshipDefinition.js'

const equality = /^([\w\u3400-\u9fff.-]+)\.(\w+)\s*=\s*([\w\u3400-\u9fff.-]+)\.(\w+)$/u
const inactive = new Set(['ignored', 'unresolved', 'superseded', 'stale', 'invalidated', 'waived', 'retired', 'disabled'])
const text = value => String(value ?? '').trim()
const scope = value => [Number(value?.datasource_id), text(value?.primary_source_table || value?.table_name), text(value?.schema_name), text(value?.table_ref)]
const matches = (a, b) => Number.isSafeInteger(a[0]) && a[0] > 0 && a[1] && a.every((value, index) => value === b[index])
const riskyMappingKeys = new Set([
  'transform_description', 'expression', 'transform', 'transforms', 'transformations', 'steps', 'pipeline',
  'type_cast', 'cast', 'json_path', 'path', 'array_mode', 'value_binding', 'semantic_extraction_profile',
  'semantic_output_contract', 'function', 'code', 'extraction', 'extraction_strategy', 'conversion', 'format',
  'parameters', 'transform_config', 'mapping_config', 'json_extract', 'array_expand', 'semantic',
  'normalization', 'converter', 'default_value', 'fallback_value', 'value_map',
])
function hasTransform(value) {
  if (Array.isArray(value)) return value.some(hasTransform)
  if (!value || typeof value !== 'object') return false
  return Object.entries(value).some(([key, child]) => (
    riskyMappingKeys.has(key) && child != null && child !== ''
    && (typeof child !== 'object' || Object.keys(child).length > 0)
  ) || hasTransform(child))
}

const scalarAliases = {
  varchar: 'string', nvarchar: 'string', text: 'string', 'character varying': 'string',
  int: 'integer', int4: 'integer', bool: 'boolean', float8: 'double', 'double precision': 'double',
}
function scalarType(value) {
  const type = text(value).toLowerCase().replace(/^(varchar|nvarchar|character varying)\s*\(\s*\d+\s*\)$/, '$1')
  const canonical = scalarAliases[type] || type
  return ['string', 'integer', 'boolean', 'double'].includes(canonical) ? canonical : ''
}

function endpoint(classes, key) {
  const row = classes.find(item => (item.class_name || item.entity_key) === key)
  const refs = Array.isArray(row?.source_refs) ? row.source_refs : []
  const rule = row?.identity_rule || (refs.length === 1 ? refs[0]?.identity_rule : null)
  const options = relationshipAttributeOptions(classes, key)
  const attributes = row?.attributes || row?.properties || []
  return { scope: scope(rule), expression: text(rule?.id_expression), attributes: new Map(options.map(option => {
    const attribute = attributes.find(item => (item.attribute_key || item.attributeKey || item.attr_key || item.key) === option.value)
    return [option.value, attribute]
  })) }
}

function attributeFor(mappings, key, side, field) {
  const candidates = mappings.filter(mapping => (mapping.target?.entity_key || mapping.target?.class_name) === key)
  const matching = candidates.filter(mapping => {
    const name = mapping.target?.attribute_key || mapping.target?.attr_key || mapping.target?.attribute_name
    const semantic = mapping.semantic_mapping || {}
    const attribute = side.attributes.get(name)
    const sourceType = scalarType(mapping.source?.field_type)
    const targetType = scalarType(attribute?.data_type || attribute?.type)
    const declaredTargetType = mapping.target?.target_type_final
    return attribute && sourceType && sourceType === targetType
      && (!declaredTargetType || scalarType(declaredTargetType) === targetType)
      && semantic.mapping_type === 'direct' && (!mapping.mapping_type || mapping.mapping_type === 'direct')
      && !hasTransform(mapping)
      && !mapping.scope_suppressed && !inactive.has(text(mapping.status).toLowerCase())
      && matches(scope(mapping.source), side.scope) && mapping.source.field_name === field
      && (!mapping.source_fields?.length || (mapping.source_fields.length === 1 && matches(scope(mapping.source_fields[0]), side.scope) && mapping.source_fields[0].field_name === field))
  })
  if (matching.length !== 1) return ''
  const name = matching[0].target.attribute_key || matching[0].target.attr_key || matching[0].target.attribute_name
  return candidates.filter(row => (row.target.attribute_key || row.target.attr_key || row.target.attribute_name) === name).length === 1 ? name : ''
}

// 只补全空缺条件，已有输入必须与旧规则逐项相符。
export function repairRelationshipConnection(form, classes = [], mappings = []) {
  const definition = form.relationship_definition
  if (!isObjectRelationship(definition) || definition.realization !== 'materialize'
    || Object.keys(form.relationship_mapping || {}).length) return null
  const conditions = definition.match?.conditions || []
  if (!Array.isArray(conditions) || (conditions.length && conditions.every(row => row.source_attribute && row.target_attribute))) return null
  const rule = form.relationship_rule || {}
  if (rule.edge_generation_strategy === 'same_table_split' && form.from_class !== form.to_class
    && conditions.every(row => row.operator === 'eq' && !row.source_attribute && !row.target_attribute)) {
    const from = endpoint(classes, form.from_class)
    const to = endpoint(classes, form.to_class)
    const driver = rule.materialization_driver
    const match = text(rule.join_condition).match(equality)
    if (match && matches(from.scope, to.scope) && driver?.table === from.scope[1]
      && Number(driver.datasource_id) === from.scope[0] && match[1] === driver.table && match[3] === driver.table
      && match[2] === match[4] && from.expression && to.expression && from.expression !== to.expression
      && from.expression === rule.from_id_expression && to.expression === rule.to_id_expression) {
      return { kind: 'same_table_split', definition: {} }
    }
  }
  const recommendation = recommendRelationshipConnection({ ...form, relationship_definition: {} }, classes, mappings)
  const proposed = recommendation?.match.conditions
  if (!proposed || conditions.some((row, i) => !proposed[i] || row.operator !== 'eq'
    || (row.source_attribute && row.source_attribute !== proposed[i].source_attribute)
    || (row.target_attribute && row.target_attribute !== proposed[i].target_attribute))) return null
  return { kind: 'attributes', definition: recommendation }
}

// 旧规则转草稿。仅重建已明确绑定的简单等值条件，避免按同名字段推猜。
export function recommendRelationshipConnection(form, classes = [], mappings = []) {
  if (isObjectRelationship(form.relationship_definition) || Object.keys(form.relationship_mapping || {}).length) return null
  const rule = form.relationship_rule || {}
  if (rule.materialization_type === 'semantic_only' || form.materialization_mode === 'semantic_only') return null
  const supported = new Set(['version', 'materialization_type', 'join_condition', 'join_rows', 'source_table', 'target_table', 'source_table_alias', 'target_table_alias', 'table_sources', 'materialization_driver', 'from_id_expression', 'to_id_expression', 'null_handling', 'orphan_handling'])
  if (rule.orphan_handling && rule.orphan_handling !== 'report') return null
  if (Object.entries(rule).some(([key, value]) => !supported.has(key) && value != null && value !== '')) return null
  const from = endpoint(classes, form.from_class)
  const to = endpoint(classes, form.to_class)
  const fromAlias = text(rule.source_table_alias || rule.source_table || from.scope[1])
  const toAlias = text(rule.target_table_alias || rule.target_table || to.scope[1])
  if (!fromAlias || !toAlias || fromAlias === toAlias) return null
  function hasScope(alias, side) {
    const bound = rule.table_sources?.[alias]
    return bound && matches(scope(bound), side.scope)
  }
  if (Object.keys(rule.table_sources || {}).length) {
    if (!hasScope(fromAlias, from) || !hasScope(toAlias, to)) return null
  } else {
    // 无显式作用域的旧规则只能按两端身份主表还原，驱动侧必须另有数据来源凭据。
    if (!matches(from.scope, from.scope) || !matches(to.scope, to.scope)
      || fromAlias !== from.scope[1] || toAlias !== to.scope[1]
      || Number(rule.materialization_driver?.datasource_id) !== from.scope[0]) return null
  }
  if (!from.expression || !to.expression || text(rule.from_id_expression) !== from.expression
    || text(rule.to_id_expression) !== to.expression) return null
  if (rule.materialization_driver?.table !== fromAlias || rule.materialization_driver?.side === 'to') return null
  const clauses = text(rule.join_condition).split(/\s+AND\s+/i).map(part => part.trim().match(equality))
  if (clauses.some(row => !row)) return null
  if (rule.join_rows?.length && (rule.join_rows.length !== clauses.length || rule.join_rows.some((row, index) => {
    const [, left, leftKey, right, rightKey] = clauses[index]
    return [row.from_table, row.from_field, row.to_table, row.to_field].some((value, i) => value !== [left, leftKey, right, rightKey][i])
      || Boolean(row.from_value_binding || row.to_value_binding || row.left_binding || row.right_binding)
  }))) return null
  const conditions = []
  for (const [, left, leftKey, right, rightKey] of clauses) {
    const forward = left === fromAlias && right === toAlias
    if (!forward && !(left === toAlias && right === fromAlias)) return null
    const source = attributeFor(mappings, form.from_class, from, forward ? leftKey : rightKey)
    const target = attributeFor(mappings, form.to_class, to, forward ? rightKey : leftKey)
    if (!source || !target) return null
    conditions.push({ source_attribute: source, target_attribute: target, operator: 'eq' })
  }
  return { ...createRelationshipDefinition('materialize'), match: { kind: 'attribute_match', conditions } }
}
