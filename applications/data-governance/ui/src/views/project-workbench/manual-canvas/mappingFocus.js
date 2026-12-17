// 只使用已保存/暂存的映射边；同名表仍按完整节点键区分。
export function mappingFocusView(model = {}, mode = 'object', focusId = '') {
  const objects = new Map((model.objects || []).map(node => [node.id, node]))
  const tables = new Map((model.tables || []).map(node => [node.id, node]))
  const primaryMap = mode === 'object' ? objects : tables
  const secondaryMap = mode === 'object' ? tables : objects
  const focus = primaryMap.get(focusId)
  if (!focus) return { primary: [], secondary: [], edges: [] }
  const groups = new Map()
  for (const edge of model.edges || []) {
    if ((mode === 'object' ? edge.to : edge.from) !== focus.id) continue
    const id = mode === 'object' ? edge.from : edge.to
    const node = secondaryMap.get(id)
    if (!node) continue
    if (!groups.has(id)) groups.set(id, { node, edges: [] })
    groups.get(id).edges.push(edge)
  }
  return { primary: [focus], secondary: [...groups.values()].map(group => group.node),
    edges: [...groups.entries()].map(([id, group]) => ({ id: `${focus.id}\u0001${id}`,
      kind: group.edges.some(edge => edge.kind === 'cf') ? 'cf' : 'ok', weight: group.edges.reduce((sum, edge) => sum + Number(edge.weight || 0), 0) })) }
}
