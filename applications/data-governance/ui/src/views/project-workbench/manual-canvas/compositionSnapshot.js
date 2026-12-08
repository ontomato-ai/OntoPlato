// Only fold a physical table when every active use is represented by this union card.
export function matchingCompositionSnapshot({ plan, target, candidates, tables, rules }) {
  if (!plan || plan.target !== target || candidates.length !== 1) return null
  const [snapshot] = candidates
  const owns = source => source.datasourceId === snapshot.datasource_id && source.tableName === snapshot.table_name
  if (!tables.some(owns)) return null
  const bindings = new Map(plan.columns.filter(column => column.target).map(column => [column.name, column.target]))
  for (const name of Object.keys(plan.constants || {})) bindings.set(name, name)
  const mapped = rules.filter(rule => !rule.removed && rule.sources.some(owns)
    && !(rule.mode === 'field_ignore' && rule.targets.length === 0))
  const represented = rule => {
    if (rule.targets.length !== 1 || rule.targets[0].className !== target || !rule.sources.every(owns)) return false
    if (rule.mode === 'identity') return rule.targets[0].attributeName === 'id'
    return rule.mode === 'direct' && rule.sources.length === 1
      && bindings.get(rule.sources[0].fieldName) === rule.targets[0].attributeName
  }
  if (!mapped.length || !mapped.every(represented)) return null
  return { ...snapshot, rules: new Set(mapped.map(rule => rule.id)) }
}
