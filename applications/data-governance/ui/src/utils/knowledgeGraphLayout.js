export function getConnectedComponents(nodes, edges) {
  if (!Array.isArray(nodes) || nodes.length === 0) return []

  const parent = new Map()
  const find = (id) => {
    let current = id
    while (parent.get(current) !== current) {
      parent.set(current, parent.get(parent.get(current)))
      current = parent.get(current)
    }
    return current
  }
  const union = (left, right) => {
    if (!parent.has(left) || !parent.has(right)) return
    const leftRoot = find(left)
    const rightRoot = find(right)
    if (leftRoot !== rightRoot) parent.set(leftRoot, rightRoot)
  }

  nodes.forEach((node) => parent.set(String(node.id), String(node.id)))
  ;(edges || []).forEach((edge) => {
    const source = edge.source?.id ?? edge.source
    const target = edge.target?.id ?? edge.target
    if (source != null && target != null) union(String(source), String(target))
  })

  const groups = new Map()
  nodes.forEach((node) => {
    const root = find(String(node.id))
    if (!groups.has(root)) groups.set(root, [])
    groups.get(root).push(node)
  })
  return Array.from(groups.values()).sort((left, right) => right.length - left.length)
}

function getEdgeEndpoint(edge, key) {
  const value = edge?.[key]
  return String(value?.id ?? value ?? '')
}

function buildAdjacency(component, edges) {
  const nodeIds = new Set(component.map(node => String(node.id)))
  const adjacency = new Map(component.map(node => [String(node.id), new Set()]))

  ;(edges || []).forEach(edge => {
    const source = getEdgeEndpoint(edge, 'source')
    const target = getEdgeEndpoint(edge, 'target')
    if (!nodeIds.has(source) || !nodeIds.has(target) || source === target) return
    adjacency.get(source)?.add(target)
    adjacency.get(target)?.add(source)
  })

  return adjacency
}

function pickHub(component, adjacency) {
  let hub = component[0]
  let bestDegree = -1
  component.forEach(node => {
    const degree = adjacency.get(String(node.id))?.size || 0
    if (degree > bestDegree) {
      hub = node
      bestDegree = degree
    }
  })
  return hub
}

function assignSmallComponent(component, adjacency, radiusStep) {
  if (component.length === 1) {
    component[0]._layoutX = 0
    component[0]._layoutY = 0
    return 56
  }

  const hub = pickHub(component, adjacency)
  hub._layoutX = 0
  hub._layoutY = 0
  const rest = component.filter(node => String(node.id) !== String(hub.id))
  const radius = Math.max(118, radiusStep * 0.68)
  rest.forEach((node, index) => {
    const angle = (-Math.PI / 2) + (Math.PI * 2 * index) / Math.max(rest.length, 1)
    node._layoutX = Math.cos(angle) * radius
    node._layoutY = Math.sin(angle) * radius
  })
  return radius + 42
}

function assignRadialTree(component, adjacency, radiusStep) {
  const nodeById = new Map(component.map(node => [String(node.id), node]))
  const hub = pickHub(component, adjacency)
  const hubId = String(hub.id)
  const depth = new Map([[hubId, 0]])
  const children = new Map()
  const visited = new Set([hubId])
  const queue = [hubId]

  while (queue.length) {
    const current = queue.shift()
    const neighbors = Array.from(adjacency.get(current) || [])
      .sort((left, right) => (adjacency.get(right)?.size || 0) - (adjacency.get(left)?.size || 0))
    const childList = []
    neighbors.forEach(neighbor => {
      if (visited.has(neighbor)) return
      visited.add(neighbor)
      depth.set(neighbor, (depth.get(current) || 0) + 1)
      childList.push(neighbor)
      queue.push(neighbor)
    })
    children.set(current, childList)
  }

  const subtreeSize = new Map()
  function calcSubtreeSize(nodeId) {
    const kids = children.get(nodeId) || []
    let size = 1
    kids.forEach(kid => { size += calcSubtreeSize(kid) })
    subtreeSize.set(nodeId, size)
    return size
  }
  calcSubtreeSize(hubId)

  function assignPositions(nodeId, startAngle, endAngle) {
    const node = nodeById.get(nodeId)
    if (!node) return
    const nodeDepth = depth.get(nodeId) || 0
    const radius = nodeDepth * radiusStep
    const angle = (startAngle + endAngle) / 2
    node._layoutX = Math.cos(angle) * radius
    node._layoutY = Math.sin(angle) * radius

    const kids = children.get(nodeId) || []
    if (!kids.length) return

    const total = kids.reduce((sum, kid) => sum + (subtreeSize.get(kid) || 1), 0)
    const span = endAngle - startAngle
    let cursor = startAngle
    kids.forEach(kid => {
      const weight = total > 0 ? (subtreeSize.get(kid) || 1) / total : 1 / kids.length
      const minSpan = Math.min(span / kids.length, Math.PI / 9)
      const kidSpan = Math.max(span * weight, minSpan)
      const next = Math.min(endAngle, cursor + kidSpan)
      assignPositions(kid, cursor, next)
      cursor = next
    })
  }

  assignPositions(hubId, -Math.PI, Math.PI)

  const unvisited = component.filter(node => !visited.has(String(node.id)))
  const maxDepth = Math.max(0, ...depth.values())
  const outerRadius = (maxDepth + 1) * radiusStep
  unvisited.forEach((node, index) => {
    const angle = (-Math.PI / 2) + (Math.PI * 2 * index) / Math.max(unvisited.length, 1)
    node._layoutX = Math.cos(angle) * outerRadius
    node._layoutY = Math.sin(angle) * outerRadius
  })

  return Math.max(outerRadius + 56, radiusStep * (maxDepth + 0.48))
}

function measureLayoutBox(component, fallbackRadius) {
  const xs = component.map(node => node._layoutX || 0)
  const ys = component.map(node => node._layoutY || 0)
  const minX = Math.min(...xs)
  const maxX = Math.max(...xs)
  const minY = Math.min(...ys)
  const maxY = Math.max(...ys)
  const width = Math.max(maxX - minX, fallbackRadius * 2, 1)
  const height = Math.max(maxY - minY, fallbackRadius * 2, 1)
  const centerX = (minX + maxX) / 2
  const centerY = (minY + maxY) / 2
  return { width, height, centerX, centerY }
}

function compactIsolatedLayouts(layouts, cellWidth = 132, cellHeight = 72) {
  const isolated = layouts.filter(layout => layout.isolated)
  if (isolated.length <= 1) return layouts

  const connected = layouts.filter(layout => !layout.isolated)
  const cols = Math.ceil(Math.sqrt(isolated.length * 1.6))
  const rows = Math.ceil(isolated.length / cols)
  const blockWidth = Math.max(cellWidth, cols * cellWidth)
  const blockHeight = Math.max(cellHeight, rows * cellHeight)

  isolated.forEach((layout, index) => {
    const col = index % cols
    const row = Math.floor(index / cols)
    const node = layout.component[0]
    node._layoutX = col * cellWidth - blockWidth / 2 + cellWidth / 2
    node._layoutY = row * cellHeight - blockHeight / 2 + cellHeight / 2
    layout.offsetX = 0
    layout.offsetY = 0
  })

  connected.push({
    index: isolated[0].index,
    component: isolated.flatMap(layout => layout.component),
    radius: Math.max(blockWidth, blockHeight) / 2,
    isolated: true,
    boxWidth: blockWidth + 28,
    boxHeight: blockHeight + 24,
    offsetX: 0,
    offsetY: 0,
    compactedIsolatedBlock: true,
  })

  return connected
}

export function assignComponentLayout(nodes, edges, width, height, options = {}) {
  const components = getConnectedComponents(nodes, edges)
  if (!components.length) return []

  const layouts = compactIsolatedLayouts(components.map((component, index) => {
    const adjacency = buildAdjacency(component, edges)
    const radiusStep = options.radiusStep ?? Math.max(138, Math.min(220, 118 + Math.sqrt(component.length) * 18))
    const radius = component.length <= 6
      ? assignSmallComponent(component, adjacency, radiusStep)
      : assignRadialTree(component, adjacency, radiusStep)
    const isolated = component.length === 1
    const measured = measureLayoutBox(component, radius)
    const boxPaddingX = isolated ? 22 : 54
    const boxPaddingY = isolated ? 14 : 42
    const boxWidth = isolated ? 128 : Math.max(250, measured.width + boxPaddingX)
    const boxHeight = isolated ? 74 : Math.max(176, measured.height + boxPaddingY)
    return { index, component, radius, isolated, boxWidth, boxHeight, offsetX: measured.centerX, offsetY: measured.centerY }
  }))

  const packGap = options.packGap ?? 18
  const totalArea = layouts.reduce((sum, layout) => sum + layout.boxWidth * layout.boxHeight, 0)
  const viewportRatio = Math.max(1.2, Math.min(2.2, width / Math.max(height, 1)))
  const targetRowWidth = options.targetRowWidth ?? Math.max(width * 1.28, Math.sqrt(totalArea * viewportRatio))
  const packedRows = []
  let currentRow = { layouts: [], width: 0, height: 0 }

  layouts.forEach((layout) => {
    const nextWidth = currentRow.layouts.length
      ? currentRow.width + packGap + layout.boxWidth
      : layout.boxWidth
    if (currentRow.layouts.length && nextWidth > targetRowWidth) {
      packedRows.push(currentRow)
      currentRow = { layouts: [], width: 0, height: 0 }
    }
    currentRow.layouts.push(layout)
    currentRow.width = currentRow.layouts.length === 1
      ? layout.boxWidth
      : currentRow.width + packGap + layout.boxWidth
    currentRow.height = Math.max(currentRow.height, layout.boxHeight)
  })
  if (currentRow.layouts.length) packedRows.push(currentRow)

  const totalWidth = Math.max(...packedRows.map(row => row.width), 1)
  const totalHeight = packedRows.reduce((sum, row, index) => {
    return sum + row.height + (index > 0 ? packGap : 0)
  }, 0)
  const startX = (width / 2) - (totalWidth / 2)
  const startY = (height / 2) - (totalHeight / 2)
  const centers = []

  let rowY = startY
  packedRows.forEach((row) => {
    let colX = startX + (totalWidth - row.width) / 2
    row.layouts.forEach(({ component, index, boxWidth, isolated, offsetX, offsetY }) => {
      const cx = colX + boxWidth / 2
      const cy = rowY + row.height / 2
      centers.push({ nodeIds: new Set(component.map((node) => String(node.id))), x: cx, y: cy })

      component.forEach((node) => {
        node.componentIndex = index
        node.componentCenterX = cx
        node.componentCenterY = cy
        node.isIsolated = isolated
        node.x = cx + (node._layoutX || 0) - (offsetX || 0)
        node.y = cy + (node._layoutY || 0) - (offsetY || 0)
        delete node._layoutX
        delete node._layoutY
      })
      colX += boxWidth + packGap
    })
    rowY += row.height + packGap
  })

  return centers
}
