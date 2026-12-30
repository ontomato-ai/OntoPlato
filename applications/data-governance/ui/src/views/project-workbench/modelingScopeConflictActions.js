// 范围冲突的稳定行标识与资源定位；定位只返回目标，不更改范围或校验状态。
const text = value => String(value ?? '').trim()

export function modelingScopeConflictKey(conflict = {}) {
  return [conflict.kind, conflict.target_id, conflict.target_key, conflict.mapping_id,
    conflict.rule_version_id, conflict.resource_key, conflict.datasource_id,
    conflict.table_name, conflict.field_name].map(text).join(':')
}

export function relationshipScopeConflicts(conflicts = []) {
  const seen = new Set()
  return conflicts.filter(conflict => {
    if (conflict?.kind !== 'relationship_source') return false
    const key = modelingScopeConflictKey(conflict)
    if (seen.has(key)) return false
    seen.add(key)
    return true
  })
}

export function locateScopeConflictResource(treeData = [], conflict = {}) {
  const candidates = []
  function visit(nodes, ancestors = []) {
    for (const node of nodes || []) {
      candidates.push({ node, ancestorKeys: ancestors })
      visit(node.children, [...ancestors, node.key])
    }
  }
  visit(treeData)
  const resourceKey = text(conflict.resource_key || conflict.source_resource_key)
  if (resourceKey) {
    const exact = candidates.find(({ node }) => [node.modelingScope?.resourceKey,
      node.resource_key, node.resourceKey, node.key].some(value => text(value) === resourceKey))
    if (exact) return exact
  }
  // 旧来源缺资源键时，只有数据来源、表、字段都能唯一匹配才允许定位。
  const datasourceId = Number(conflict.datasource_id || 0)
  const tableName = text(conflict.table_name || conflict.resource_snapshot?.table_name)
  const fieldName = text(conflict.field_name || conflict.resource_snapshot?.field_name)
  if (!datasourceId || !tableName) return null
  const matches = candidates.filter(({ node }) => node.nodeType === (fieldName ? 'field' : 'table')
    && Number(node.datasourceId || node.rawSource?.id || 0) === datasourceId
    && text(node.tableName || node.raw?.table_name) === tableName
    && (!fieldName || [node.title, node.raw?.name, node.modelingScope?.fieldKey].some(value => text(value) === fieldName)))
  return matches.length === 1 ? matches[0] : null
}
