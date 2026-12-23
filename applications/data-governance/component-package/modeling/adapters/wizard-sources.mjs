// Direct mapping is a single-datasource API. Never use the first selected
// source as the default owner of another source's columns or joins.
function owners(proposals) {
  const byTable = new Map()
  for (const p of proposals) {
    for (const e of p.entities) {
      if (!e.table_name || byTable.has(e.table_name)) throw Error('来源表不唯一，请逐源建模')
      byTable.set(e.table_name, p)
    }
  }
  return name => {
    const p = byTable.get(name)
    if (!p?.datasource_id) throw Error('来源表不在当前提案内：' + name)
    return p
  }
}

function groupRelations(rows, owner) {
  const groups = new Map()
  for (const row of rows) {
    const p = owner(row.source_table)
    if (owner(row.target_table) !== p) throw Error('跨源关系请在画布中明确连接条件')
    if (!groups.has(p)) groups.set(p, [])
    groups.get(p).push(row)
  }
  return groups
}

export async function scoreBySource(rows, proposals, ops) {
  const groups = groupRelations(rows, owners(proposals))
  const relationships = []
  for (const [p, group] of groups) {
    const result = await ops.readExpectedMatch(p.datasource_id, group)
    const scored = (result?.data ?? result)?.relationships
    if (!Array.isArray(scored)) throw Error('来源关联度未返回')
    relationships.push(...scored)
  }
  return {relationships}
}

export function wizardBatches(body, proposals) {
  if (!proposals.length) return [body]
  if (proposals.length === 1) {
    if (Number(body.datasource_id) !== proposals[0].datasource_id) throw Error('来源已切换，请重新打开向导')
    return [body]
  }
  const owner = owners(proposals)
  const groups = groupRelations(body.relationships, owner)
  const batches = proposals.map((p, index) => {
    if (!p.scope_hash || p.scope_hash !== body.scope_hash) throw Error('建模范围已变化，请重新打开向导')
    const entities = body.entities.filter(e => {
      if (e.materialize_source_fields === false) return index === 0
      return owner(e.table_name) === p
    })
    return {...body, datasource_id:p.datasource_id, entities,
      relationships:groups.get(p) || [], domains:index === 0 ? body.domains : []}
  })
  if (batches.some(b => !b.entities.length)) throw Error('来源候选不完整，请逐源建模')
  return batches
}
