export function sourceGraphTableLabel(table = {}) {
  const alias = String(table.tableAlias || table.table_alias || '').trim()
  const name = String(table.tableName || table.table_name || table.name || '').trim()
  const sourceName = String(table.datasourceName || table.datasource_name || '').trim()
  return alias && alias !== sourceName ? alias : name || alias
}

// 先排核心，再沿同心环排表。用标签与节点的完整包围盒检查间距。
export function ringSourceGraphBoxes(boxes, gap) {
  if (!boxes.length) return { positions: [], radius: 0 }
  const positions = [{ x: -boxes[0].w / 2, y: -boxes[0].h / 2 }]
  const widest = Math.max(...boxes.map(box => box.w))
  const tallest = Math.max(...boxes.map(box => box.h))
  const step = Math.max(tallest + gap, (widest + gap) * 0.55)
  for (let ring = 1; positions.length < boxes.length; ring += 1) {
    const radius = step * ring
    const capacity = Math.min(boxes.length - positions.length, Math.max(2, Math.floor(2 * Math.PI * radius / (widest + gap))))
    for (let count = capacity; count >= 1; count -= 1) {
      const next = []
      for (let slot = 0; slot < count; slot += 1) {
        const index = positions.length + slot
        const { w, h } = boxes[index]
        const angle = 2 * Math.PI * (slot + (ring % 2) * 0.5) / count - Math.PI / 2
        const x = radius * Math.cos(angle) - w / 2
        const y = radius * Math.sin(angle) - h / 2
        const overlaps = (other, i) => x < other.x + boxes[i].w + gap && x + w + gap > other.x
          && y < other.y + boxes[i].h + gap && y + h + gap > other.y
        if (positions.some(overlaps) || next.some((other, i) => overlaps(other, positions.length + i))) break
        next.push({ x, y })
      }
      if (next.length === count) {
        positions.push(...next)
        break
      }
    }
  }
  const radius = Math.max(...positions.map(({ x, y }, index) => Math.hypot(
    Math.max(Math.abs(x), Math.abs(x + boxes[index].w)),
    Math.max(Math.abs(y), Math.abs(y + boxes[index].h)),
  )))
  return { positions, radius }
}

// 最大分组先放置，小分组填入侧面或下方的空档。
export function packSourceGraphGroups(boxes, gap, aspect = 1.2) {
  const result = []
  const placed = []
  let width = 0
  let height = 0
  const ordered = boxes.map(({ w, h }, index) => ({ w, h, index })).sort((a, b) => b.w * b.h - a.w * a.h)
  for (const { w, h, index } of ordered) {
    const candidates = [{ x: 0, y: 0 }]
    for (const box of placed) {
      candidates.push({ x: box.x2 + gap, y: box.y }, { x: box.x, y: box.y2 + gap })
    }
    let best = null
    for (const { x, y } of candidates) {
      const x2 = x + w
      const y2 = y + h
      if (placed.some(box => x < box.x2 + gap && x2 + gap > box.x && y < box.y2 + gap && y2 + gap > box.y)) continue
      const nextWidth = Math.max(width, x2)
      const nextHeight = Math.max(height, y2)
      const score = Math.max(nextWidth / aspect, nextHeight)
      const area = nextWidth * nextHeight
      if (!best || score < best.score || (score === best.score && area < best.area)) best = { x, y, x2, y2, score, area }
    }
    placed.push(best)
    result[index] = { x: best.x, y: best.y }
    width = Math.max(width, best.x2)
    height = Math.max(height, best.y2)
  }
  return result
}
