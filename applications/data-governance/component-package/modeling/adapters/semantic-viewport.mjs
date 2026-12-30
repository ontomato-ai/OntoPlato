// Display-only pass after the native semantic layout (or a saved-position restore).
// Keep model coordinates separate: a resize must not accumulate offsets on each fit.
const placement = new WeakMap()

export function modelPosition(node) {
  const point = node.position()
  const last = placement.get(node)
  return last && last.x === point.x && last.y === point.y ? last.base : { x: point.x, y: point.y }
}

function viewports(container) {
  const stage = container.closest('.graph-stage--relation')
  const rect = container.getBoundingClientRect()
  if (!stage || rect.width < 40 || rect.height < 40) return []
  const measure = selector => {
    const box = stage.querySelector(selector)?.getBoundingClientRect()
    return box?.width && box.height && box.bottom > rect.top && box.top < rect.bottom ? box : null
  }
  const top = Math.max(rect.top, ...['.ontology-canvas-top-status', '.relation-canvas-corner-tools']
    .map(s => measure(s)?.bottom || rect.top)) - rect.top + 10
  const bottom = Math.min(rect.bottom, ...['.ontology-mini-stats', '.ontology-quality-status', '.relation-canvas-zoom']
    .map(s => measure(s)?.top ?? rect.bottom)) - rect.top - 10
  const left = 24 // sidebar toggle
  const rail = measure('.wb-domain-rail.is-right')
  const plots = [{ x: left, y: top, w: (rail ? rail.left - rect.left : rect.width) - left - 10, h: bottom - top }]
  // The narrow host moves the domain rail to the bottom. Use the larger fit,
  // not a permanently reserved strip on every side of the canvas.
  if (rail) plots.push({ x: left, y: top, w: rect.width - left - 10, h: rail.top - rect.top - top - 10 })
  return plots.filter(p => p.w > 32 && p.h > 32)
}

function shift(box, dx, dy) {
  box.x1 += dx; box.x2 += dx; box.y1 += dy; box.y2 += dy
  for (const point of box.points) { point.x += dx; point.y += dy }
}

// The original circle relaxation ignores compensated labels. Keep the core
// anchored, then move each colliding box to the nearest free horizontal or
// vertical slot. A compound is moved as a unit, never by moving its parent.
function separate(boxes, gap) {
  const placed = []
  for (const box of boxes) {
    let best = Infinity, dx = 0, dy = 0
    for (const horizontal of [true, false]) {
      const [a, b, c, d] = horizontal ? ['x1', 'x2', 'y1', 'y2'] : ['y1', 'y2', 'x1', 'x2']
      const blocked = []
      for (const other of placed) {
        if (box[d] + gap <= other[c] || box[c] >= other[d] + gap) continue
        blocked.push([other[a] - gap - box[b], other[b] + gap - box[a]])
      }
      blocked.sort((l, r) => l[0] - r[0])
      let start = -Infinity, end = -Infinity
      for (const [lo, hi] of blocked) {
        if (lo >= end) {
          if (end > 0) break
          start = lo
        }
        end = Math.max(end, hi)
      }
      const delta = start < 0 && end > 0 ? (end < -start ? end : start) : 0
      if (Math.abs(delta) < best) {
        best = Math.abs(delta); dx = horizontal ? delta : 0; dy = horizontal ? 0 : delta
      }
      if (!best) break
    }
    if (best) shift(box, dx, dy)
    placed.push(box)
  }
}

function fit(boxes, plots) {
  const x = Math.min(...boxes.map(b => b.x1)), y = Math.min(...boxes.map(b => b.y1))
  const w = Math.max(...boxes.map(b => b.x2)) - x, h = Math.max(...boxes.map(b => b.y2)) - y
  return plots.map(p => ({ p, x, y, w, h, zoom: Math.min(p.w / w, p.h / h) }))
    .sort((a, b) => b.zoom - a.zoom)[0]
}

function fitFrames(frames, plots, gap) {
  separate(frames, gap)
  const current = fit(frames, plots)
  if (current.zoom >= 0.55) return
  // Avoid a strip of tiny domains on a portrait canvas, or a tall stack on
  // a landscape canvas. Only compact if the intact groups fit better.
  let best = current.zoom * 1.12, arrangement
  for (const row of [true, false]) {
    const length = row ? 'w' : 'h', breadth = row ? 'h' : 'w'
    const span = frames.reduce((sum, b) => sum + b[length] + gap, -gap)
    const cross = Math.max(...frames.map(b => b[breadth]))
    for (const plot of plots) {
      const zoom = Math.min(plot[length] / span, plot[breadth] / cross)
      if (zoom > best) { best = zoom; arrangement = { row, cross } }
    }
  }
  if (!arrangement) return
  const { row, cross } = arrangement
  let offset = 0
  for (const b of frames) {
    shift(b, current.x + (row ? offset : (cross - b.w) / 2) - b.x1,
      current.y + (row ? (cross - b.h) / 2 : offset) - b.y1)
    offset += (row ? b.w : b.h) + gap
  }
}

// Keep short relationship captions on their lines unless they cover an
// object name. Use the renderer's separate text and body boxes, not the
// entire edge bounding box (which necessarily intersects its endpoints).
function clearCaptions(cy, nodes) {
  const edges = cy.edges().filter(e => e.data('label'))
  if (!edges.length || edges.length > 140) return
  const bounds = { includeEdges: false, includeNodes: false, includeLabels: true, useCache: false }
  const occupied = []
  nodes.forEach(node => occupied.push(node.boundingBox(bounds), node.boundingBox({ includeLabels: false, includeOverlays: false })))
  for (const edge of edges) {
    const label = edge.boundingBox(bounds)
    const a = edge.source().position(), b = edge.target().position()
    for (const t of [0, -0.1, 0.1, -0.2, 0.2, -0.25, 0.25, -0.3, 0.3]) {
      const x = (b.x - a.x) * t, y = (b.y - a.y) * t
      const box = { x1: label.x1 + x, x2: label.x2 + x, y1: label.y1 + y, y2: label.y2 + y }
      if (occupied.some(o => box.x1 < o.x2 && box.x2 > o.x1 && box.y1 < o.y2 && box.y2 > o.y1)) continue
      if (t) edge.style({ 'text-margin-x': x, 'text-margin-y': y })
      occupied.push(box)
      break
    }
  }
}

function arrange(cy, groups, plots, scale) {
  const gap = Math.max(10, 7 * scale)
  const frames = []
  for (const { parent, points } of groups.values()) {
    const boxes = points.map(point => {
      const { node, base } = point
      const b = node.boundingBox({ includeLabels: true, useCache: false })
      point.x = base.x; point.y = base.y
      const dx = base.x - node.position('x'), dy = base.y - node.position('y')
      // The native caption and its background need room between the top
      // of a (possibly two-line) target label and the source circle.
      const caption = node.data('visualImportance') ? Math.max(0, 34 - gap) : 0
      return { x1: b.x1 + dx, x2: b.x2 + dx, y1: b.y1 + dy - caption, y2: b.y2 + dy, points: [point] }
    })
    separate(boxes, gap)
    frames.push({ parent, points })
  }
  const apply = () => cy.batch(() => {
    for (const { points } of frames) for (const { node, x, y } of points) node.position({ x, y })
  })
  apply()
  if (frames.length > 1) {
    for (const frame of frames) Object.assign(frame, frame.parent.boundingBox({ useCache: false }))
    fitFrames(frames, plots, gap * 1.5)
    apply()
  }
  return fit([cy.elements().boundingBox({ useCache: false })], plots)
}

export function fitSemanticViewport(cy, compensate, maxZoom) {
  const plots = viewports(cy.container())
  const nodes = cy.nodes('.ontology-node')
  if (!plots.length || !nodes.length || nodes.some(n => n.grabbed())) return false
  cy.edges().removeStyle('text-margin-x text-margin-y')
  const groups = new Map()
  const narrow = cy.width() < 540
  cy.batch(() => nodes.forEach(node => {
    // A technical name may break at a separator, never truncate a field
    // or rewrite the object's identity/label in the source graph.
    const text = String(node.data('label') || '')
    if (text.length > 14 && /[._]/.test(text)) {
      const cuts = [...text.matchAll(/[._]/g)].map(m => m.index + 1)
      const cut = cuts.sort((a, b) => Math.abs(a - text.length / 2) - Math.abs(b - text.length / 2))[0]
      node.style({ 'text-wrap': 'wrap', label: narrow ? text.slice(0, cut) + '\n' + text.slice(cut) : text })
    }
    const parent = node.parent()[0]
    if (!groups.has(parent)) groups.set(parent, { parent, points: [] })
    groups.get(parent).points.push({ node, base: modelPosition(node) })
  }))
  for (const { points } of groups.values()) points.sort((a, b) => b.node.data('visualImportance') - a.node.data('visualImportance'))
  let result, scale = 1
  // Use the original font compensation before measuring, not one frame after
  // fit. Bounded passes happen only on layout/fit, never in the zoom handler.
  for (let i = 0; i < 5; i++) {
    compensate(true, 1 / scale)
    result = arrange(cy, groups, plots, scale)
    const next = Math.min(3, Math.max(1, 1 / result.zoom))
    if (next <= scale * 1.02) break
    scale = i === 3 ? 3 : next
  }
  const { p, x, y, w, h } = result
  const zoom = Math.max(cy.minZoom(), Math.min(maxZoom, result.zoom))
  cy.viewport({ zoom, pan: { x: p.x + p.w / 2 - (x + w / 2) * zoom, y: p.y + p.h / 2 - (y + h / 2) * zoom } })
  compensate(true)
  clearCaptions(cy, nodes)
  for (const { points } of groups.values()) for (const { node, base, x, y } of points) placement.set(node, { base, x, y })
  return true
}
