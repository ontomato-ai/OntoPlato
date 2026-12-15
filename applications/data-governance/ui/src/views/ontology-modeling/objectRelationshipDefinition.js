export const OBJECT_RELATIONSHIP_VERSION = 'object-relationship/v1'
export const RELATIONSHIP_MAPPING_VERSION = 'object-relationship-mapping/v1'

export function createRelationshipMapping() {
  return {}
}

export function cloneRelationshipMapping(mapping) {
  return JSON.parse(JSON.stringify(mapping || {}))
}

export function relationshipMappingPayload(form) {
  const mapping = form?.relationship_mapping
  return { relationship_mapping: mapping && typeof mapping === 'object' && !Array.isArray(mapping)
    ? cloneRelationshipMapping(mapping)
    : {} }
}

export function createRelationshipDefinition(realization = 'materialize') {
  return { version: OBJECT_RELATIONSHIP_VERSION, realization, match: {} }
}

export function isObjectRelationship(definition) {
  return definition?.version === OBJECT_RELATIONSHIP_VERSION
}

// 属性引用只取稳定键，显示名和来源字段不能成为定义的身份。
export function relationshipAttributeOptions(classes, className) {
  const entity = (classes || []).find(item => String(item.class_name || item.entity_key || '') === String(className || ''))
  return (entity?.attributes || entity?.properties || []).map(attribute => ({
    value: String(attribute.attribute_key || attribute.attributeKey || attribute.attr_key || attribute.key || '').trim(),
    label: String(attribute.name_zh || attribute.attribute_alias || attribute.alias || attribute.name || attribute.attribute_key || attribute.key || ''),
  })).filter(item => item.value)
}

export function relationshipDefinitionIssues(definition, sourceAttributes, targetAttributes) {
  if (!isObjectRelationship(definition)) return []
  const conditions = definition.match?.conditions || []
  const sourceKeys = new Set(sourceAttributes.map(item => item.value))
  const targetKeys = new Set(targetAttributes.map(item => item.value))
  return conditions.flatMap((condition, index) => {
    const issues = []
    if (!sourceKeys.has(condition.source_attribute)) issues.push({ index, side: 'source' })
    if (!targetKeys.has(condition.target_attribute)) issues.push({ index, side: 'target' })
    if (condition.operator !== 'eq') issues.push({ index, side: 'operator' })
    return issues
  })
}

export function cloneRelationshipDefinition(definition) {
  return JSON.parse(JSON.stringify(definition || {}))
}

// 对象关系只提交定义，实例执行产物由后端编译；legacy 执行规则原样回传。
export function relationshipDefinitionPayload(form) {
  const definition = cloneRelationshipDefinition(form.relationship_definition)
  const mapping = relationshipMappingPayload(form)
  if (!isObjectRelationship(definition)) return {
    relationship_definition: definition,
    relationship_mapping: mapping.relationship_mapping,
    relationship_rule: form.relationship_rule || {},
  }
  return { relationship_definition: definition, ...mapping }
}
