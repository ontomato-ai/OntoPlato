// 与 ontology_cardinality.py 的标准值和历史别名同口径，不为未声明关系补默认基数。
const CARDINALITY_ALIASES = {
  one_to_one: 'one_to_one', '1_1': 'one_to_one', o2o: 'one_to_one',
  one_to_many: 'one_to_many', '1_n': 'one_to_many', '1_m': 'one_to_many', '1_to_n': 'one_to_many', one_to_n: 'one_to_many', '1_many': 'one_to_many',
  many_to_one: 'many_to_one', n_1: 'many_to_one', m_1: 'many_to_one', many_1: 'many_to_one', many_to_1: 'many_to_one', n_to_1: 'many_to_one',
  many_to_many: 'many_to_many', n_n: 'many_to_many', n_m: 'many_to_many', m_n: 'many_to_many', n_to_m: 'many_to_many', m_to_n: 'many_to_many', many_to_m: 'many_to_many',
}

export function normalizeProjectionCardinality(value) {
  const key = String(value ?? '').trim().toLowerCase().replace(/[:\-\s/\\]+/g, '_').replace(/_+/g, '_').replace(/^_|_$/g, '')
  return Object.hasOwn(CARDINALITY_ALIASES, key) ? CARDINALITY_ALIASES[key] : ''
}

export function buildProjectionRelationLanes(relations) {
  // 无向端点对共同分轨；模型变更时预计算，不在动画的每一帧重复遍历。
  const groups = new Map()
  for (const relation of relations) {
    const key = JSON.stringify([relation.from, relation.to].sort())
    if (!groups.has(key)) groups.set(key, [])
    groups.get(key).push(relation)
  }
  const lanes = new Map()
  for (const group of groups.values()) {
    group.sort((a, b) => String(a.key || '').localeCompare(String(b.key || '')))
    group.forEach((relation, index) => lanes.set(relation, { index, count: group.length }))
  }
  return lanes
}

export function projectionRelationPath(from, to, relation, { index = 0, count = 1 } = {}) {
  if (!from || !to) return null
  const dx = to.x - from.x
  const dy = to.y - from.y
  const distance = Math.hypot(dx, dy)
  if (relation.from === relation.to || distance < 0.001) {
    const r = 30 + index * 18
    const label = { x: from.x, y: from.y - r * 1.5 }
    return {
      label,
      points: [from, { x: from.x - r, y: from.y - r }, label, { x: from.x + r, y: from.y - r }, to],
    }
  }
  const offset = (index - (count - 1) / 2) * 32 * (relation.from > relation.to ? -1 : 1)
  const label = { x: (from.x + to.x) / 2 - dy / distance * offset, y: (from.y + to.y) / 2 + dx / distance * offset }
  return { label, points: offset ? [from, label, to] : [from, to] }
}

export function relationPathDistanceSquared(point, points) {
  let distance = Infinity
  for (let i = 1; i < points.length; i += 1) {
    const a = points[i - 1]
    const b = points[i]
    const vx = b.x - a.x
    const vy = b.y - a.y
    const len2 = vx * vx + vy * vy
    if (!len2) continue
    const t = Math.max(0, Math.min(1, ((point.x - a.x) * vx + (point.y - a.y) * vy) / len2))
    distance = Math.min(distance, (point.x - a.x - vx * t) ** 2 + (point.y - a.y - vy * t) ** 2)
  }
  return distance
}
