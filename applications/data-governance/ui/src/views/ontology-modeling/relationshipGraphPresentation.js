const CARDINALITY = {
  one_to_one: '1:1', one_to_many: '1:N', many_to_one: 'N:1', many_to_many: 'N:N',
  '1:1': '1:1', '1:n': '1:N', 'n:1': 'N:1', 'n:n': 'N:N',
}

export function relationshipCardinalityBadge(relation = {}) {
  const value = relation.cardinality || relation.relationship_rule?.cardinality || relation.relationship_definition?.cardinality
  const key = String(value || '').trim().toLowerCase().replace(/[：]/g, ':').replace(/\s+/g, '').replace(/-/g, '_')
  return CARDINALITY[key] || (/^[nm*][:_][nm*]$/.test(key) || key === 'manytomany' ? 'N:N' : '')
}

export function isAssociationRecord(entity = {}) {
  return String(entity.entity_type || entity.class_type || entity.type || '').trim().toLowerCase() === 'association_entity'
}

export function explicitJunctionBinding(relation = {}) {
  const mapping = relation.relationship_mapping
  const datasourceId = Number(mapping?.datasource_id)
  if (mapping?.version !== 'object-relationship-mapping/v1' || mapping.kind !== 'junction'
    || !Number.isSafeInteger(datasourceId) || datasourceId <= 0 || !String(mapping.table_name || '').trim()) return null
  return mapping
}

// The graph retains the persisted relation key and raw item for editing and instance lookups.
const inverseLabels = new Map(Object.entries({
  '属于':'包含', '归属':'包含', '归属于':'包含', '隶属于':'包含', '被支撑':'支撑', '被应诺':'应诺',
  '被包含':'包含', '被生成':'生成', '被负责':'负责', '被管理':'管理', '被拥有':'拥有',
  belongsTo:'contains', ownedBy:'owns', generatedBy:'generates', managedBy:'manages', supportedBy:'supports',
}))
export function activeGraphEdge(relation, label) {
  const cardinality = relationshipCardinalityBadge(relation)
  const inverse = inverseLabels.get(label) || (/^被[\u4e00-\u9fff]{2,4}$/.test(label) ? label.slice(1) : '')
  if (!inverse) return { source: relation.from_class, target: relation.to_class, label, cardinality }
  return { source: relation.to_class, target: relation.from_class, label: inverse,
    cardinality: cardinality.split(':').reverse().join(':') }
}
