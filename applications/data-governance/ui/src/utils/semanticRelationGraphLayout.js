function text(value) {
  return String(value ?? '').trim()
}

function nodeId(node = {}) {
  return text(node.class_name || node.id || node.key)
}

function domainKey(node = {}) {
  return text(node.domain || node.domain_id || node.domain_key) || '__ungrouped__'
}

function relationId(relation = {}, index = 0) {
  return text(
    relation.relationship_key
      || relation.relation_key
      || relation.id
      || relation.relation_id
      || `${relation.from_class || ''}::${relation.to_class || ''}::${relation.edge_name || relation.name || index}`,
  )
}

function hash(value) {
  let result = 0
  for (const char of text(value)) result = ((result << 5) - result + char.charCodeAt(0)) | 0
  return Math.abs(result)
}

function wrapAngle(angle) {
  return ((((angle + Math.PI) % (Math.PI * 2)) + Math.PI * 2) % (Math.PI * 2)) - Math.PI
}

function circularMean(angles = []) {
  if (!angles.length) return null
  let sinSum = 0
  let cosSum = 0
  for (const angle of angles) {
    sinSum += Math.sin(angle)
    cosSum += Math.cos(angle)
  }
  return Math.atan2(sinSum, cosSum)
}

/**
 * 把一组节点摊到「已放置角度」之间的最大空隙中。
 * 已放置角度来自 ringAngles（含核心与之前各环），避免孤立节点与其它环上
 * 节点的方向重叠（例如「批量转账批次」不应和「转账交易」挤在同一个方向）。
 */
function fillLargestAngularGaps(ringAngles, nodeIds) {
  if (!nodeIds.length) return
  const placed = [...ringAngles.values()].filter(Number.isFinite).map(wrapAngle)
  if (!placed.length) {
    // 完全没有已放置角度（理论上不会发生，核心始终有角度 0）：等距环形 + 确定性偏移
    const offset = (hash(`semantic-ring-empty:${[...nodeIds].join(',')}`) % 31) / 100
    nodeIds.forEach((id, index) => ringAngles.set(id, (Math.PI * 2 * index) / nodeIds.length + offset))
    return
  }
  const sorted = [...new Set(placed.map(a => a.toFixed(4)))].map(Number).sort((a, b) => a - b)
  const gaps = []
  for (let i = 0; i < sorted.length; i++) {
    const start = sorted[i]
    const end = i + 1 < sorted.length ? sorted[i + 1] : sorted[0] + Math.PI * 2
    gaps.push({ start, width: end - start })
  }
  gaps.sort((a, b) => b.width - a.width)
  const perGap = new Map(gaps.map((g, i) => [i, []]))
  nodeIds.forEach((id, index) => perGap.get(index % gaps.length).push(id))
  gaps.forEach((gap, gapIndex) => {
    const members = perGap.get(gapIndex) || []
    members.forEach((id, memberIndex) => {
      const angle = gap.start + gap.width * ((memberIndex + 1) / (members.length + 1))
      ringAngles.set(id, wrapAngle(angle))
    })
  })
}

/**
 * 按锚点方向摆放一个环上的节点：
 * - 环上节点的期望方向 = 已放置邻居角度的圆均值；
 * - 父节点是域核心时，核心没有方向，其子节点整圆均分（星形拓扑）；
 * - 父节点在环上时，兄弟节点围绕父节点的径向方向扇形展开；
 * - 没有域内邻居但有跨域关系的节点，期望方向 = 指向对方域中心的方向；
 * - 两者都没有的节点，填入剩余最大空隙。
 * 之前这里只是按 barycenter 排序后整环等距旋转（旋转角来自哈希），
 * 导致子节点可能落在父节点对角方向——比如"订单明细快照"远离"订单快照"跑到左上角。
 */
/**
 * 环上角度的**硬约束**兜底：无论前面的弹簧松弛是否收敛，最后都保证同环相邻对象
 * 的中心弧长不小于 SEMANTIC_NODE_ARC_LENGTH（放不下时按整圆均分，取最大可能间距）。
 */
function enforceRingAngularSpacing(ring, ringAngles, minimumArc = SEMANTIC_NODE_ARC_LENGTH) {
  const ids = (ring.nodes || [])
    .map(item => item.id)
    .filter(id => Number.isFinite(ringAngles.get(id)))
  if (ids.length < 2) return
  const radius = Math.max(1, Number(ring.radius) || 1)
  const minimumSeparation = Math.max(minimumArc, SEMANTIC_RING_MIN_GAP_PX + 46) / radius
  if (ids.length * minimumSeparation >= Math.PI * 2 - 1e-3) {
    // 约束不可能全部满足（环容量被拓扑层级限死）：均分整圆，至少让间距最大化
    const sortedIds = ids.slice().sort((left, right) => (
      wrapAngle(ringAngles.get(left)) - wrapAngle(ringAngles.get(right)) || left.localeCompare(right)
    ))
    const base = wrapAngle(ringAngles.get(sortedIds[0]))
    sortedIds.forEach((id, index) => {
      ringAngles.set(id, wrapAngle(base + (Math.PI * 2 * index) / sortedIds.length))
    })
    return
  }
  for (let iteration = 0; iteration < 160; iteration += 1) {
    let moved = false
    for (let leftIndex = 0; leftIndex < ids.length; leftIndex += 1) {
      for (let rightIndex = leftIndex + 1; rightIndex < ids.length; rightIndex += 1) {
        const leftId = ids[leftIndex]
        const rightId = ids[rightIndex]
        const leftAngle = ringAngles.get(leftId)
        const rightAngle = ringAngles.get(rightId)
        const gap = wrapAngle(rightAngle - leftAngle)
        const absoluteGap = Math.abs(gap)
        if (absoluteGap >= minimumSeparation) continue
        const push = (minimumSeparation - absoluteGap) / 2
        const sign = gap >= 0 ? 1 : -1
        ringAngles.set(leftId, wrapAngle(leftAngle - push * sign))
        ringAngles.set(rightId, wrapAngle(rightAngle + push * sign))
        moved = true
      }
    }
    if (!moved) break
  }
}

/**
 * 大域环的"整体微旋转"：每一环按邻居方向的圆均值微调一个共同角度（幅度 ≤ 1/4 个环间距），
 * 让同一环上的对象整体朝向自己的关系邻居，减少"线绕一大圈才连上"和跨环线重叠。
 * 只旋转整环、不改环内相对顺序，因此不会破坏上一轮的最小弧长约束。
 */
function optimizeDenseRingRotations({ ringLayouts, ringAngles, internalAdjacency }) {
  for (const ring of ringLayouts) {
    const deltas = []
    for (const entry of ring.nodes || []) {
      const ownAngle = ringAngles.get(entry.id)
      if (!Number.isFinite(ownAngle)) continue
      const neighborAngles = (internalAdjacency.get(entry.id) || [])
        .filter(id => ringAngles.has(id))
        .map(id => ringAngles.get(id))
      if (!neighborAngles.length) continue
      const wanted = circularMean(neighborAngles)
      if (Number.isFinite(wanted)) deltas.push(wrapAngle(wanted - ownAngle))
    }
    if (!deltas.length) continue
    const averageDelta = circularMean(deltas)
    if (!Number.isFinite(averageDelta)) continue
    const slot = (Math.PI * 2) / Math.max(1, ring.nodes.length)
    const delta = Math.max(-slot / 4, Math.min(slot / 4, averageDelta))
    if (Math.abs(delta) < 1e-4) continue
    ring.nodes.forEach(entry => {
      const angle = ringAngles.get(entry.id)
      if (Number.isFinite(angle)) ringAngles.set(entry.id, wrapAngle(angle + delta))
    })
  }
}

/**
 * 域内对象最小间距松弛：角度排好之后，任意两个对象圆之间仍小于
 * visualSize/2 之和 + SEMANTIC_NODE_MIN_GAP 时，沿"从域心向外"的方向推开。
 * 这样重叠只会把对象往下一圈推，不会扭乱整环角度。
 */
function relaxDomainNodeOverlaps({ ids, coreId, center, positions, metrics }) {
  const movable = ids.filter(id => positions[id])
  for (let iteration = 0; iteration < 48; iteration += 1) {
    let moved = false
    for (let leftIndex = 0; leftIndex < movable.length; leftIndex += 1) {
      for (let rightIndex = leftIndex + 1; rightIndex < movable.length; rightIndex += 1) {
        const leftId = movable[leftIndex]
        const rightId = movable[rightIndex]
        const left = positions[leftId]
        const right = positions[rightId]
        const leftSize = Number(metrics.nodes[leftId]?.visualSize || 40)
        const rightSize = Number(metrics.nodes[rightId]?.visualSize || 40)
        const minimumDistance = leftSize / 2 + rightSize / 2 + SEMANTIC_NODE_MIN_GAP
        let dx = right.x - left.x
        let dy = right.y - left.y
        let distance = Math.hypot(dx, dy)
        if (distance >= minimumDistance) continue
        if (distance < 0.001) {
          // 完全重合：用确定性角度错开，避免除零
          const angle = ((hash(`semantic-overlap:${leftId}:${rightId}`) % 360) * Math.PI) / 180
          dx = Math.cos(angle)
          dy = Math.sin(angle)
          distance = 1
        }
        const overlap = minimumDistance - distance
        const push = (id, amount) => {
          const position = positions[id]
          let radialX = position.x - center.x
          let radialY = position.y - center.y
          let radialLength = Math.hypot(radialX, radialY)
          if (radialLength < 0.001) {
            radialX = dx
            radialY = dy
            radialLength = distance
          }
          position.x += (radialX / radialLength) * amount
          position.y += (radialY / radialLength) * amount
          moved = true
        }
        if (leftId === coreId) push(rightId, overlap)
        else if (rightId === coreId) push(leftId, overlap)
        else {
          push(leftId, overlap / 2)
          push(rightId, overlap / 2)
        }
      }
    }
    if (!moved) break
  }
}

function placeRingAngles({ ring, ringAngles, internalAdjacency, metrics, minimumArc, partnerDirectionById, groupKey }) {
  const nodes = ring.nodes || []
  if (!nodes.length) return
  const minimumSeparation = Math.min(Math.PI / 3, Math.max(0.1, minimumArc / Math.max(1, ring.radius)))

  const entries = nodes.map(entry => {
    const placedNeighbors = (internalAdjacency.get(entry.id) || []).filter(id => ringAngles.has(id))
    let anchorAngle = null
    let anchorId = null
    if (placedNeighbors.length) {
      anchorAngle = circularMean(placedNeighbors.map(id => ringAngles.get(id)))
      // 主锚点 = 已放置邻居中度数最高的那个（稳定排序，确定性）
      anchorId = placedNeighbors.slice().sort((left, right) => (
        (metrics?.nodes[right]?.degree || 0) - (metrics?.nodes[left]?.degree || 0)
      ))[0]
    } else if (partnerDirectionById?.has(entry.id)) {
      anchorAngle = partnerDirectionById.get(entry.id)
    }
    return { entry, anchorAngle: Number.isFinite(anchorAngle) ? wrapAngle(anchorAngle) : null, anchorId }
  })

  const anchored = entries.filter(item => item.anchorAngle !== null)
  if (!anchored.length) {
    // 整环都没有方向信息：摊入「已放置角度」（核心 + 之前各环）之间的最大空隙，
    // 避免孤立节点与其它环上节点的方向重叠；最后再压一遍最小弧长。
    fillLargestAngularGaps(ringAngles, entries.map(item => item.entry.id))
    if (ring.dense) enforceRingAngularSpacing(ring, ringAngles, ring.minimumArc)
    return
  }

  // 按主锚点分组，计算每个节点在扇区内的目标角度
  const groups = new Map()
  anchored.forEach(item => {
    const key = item.anchorId ?? `virtual:${item.entry.id}`
    if (!groups.has(key)) {
      groups.set(key, { anchorAngle: item.anchorAngle, anchorId: item.anchorId, nodes: [] })
    }
    groups.get(key).nodes.push(item)
  })

  const slots = []
  for (const group of groups.values()) {
    const size = group.nodes.length
    const isCoreAnchor = Boolean(group.anchorId && metrics?.nodes[group.anchorId]?.core)
    const proportionalArc = (Math.PI * 2 * size) / Math.max(1, anchored.length)
    group.nodes.forEach((item, index) => {
      if (isCoreAnchor) {
        // 核心没有方向：子节点整圆均分（带确定性微偏移避免每次都从正东开始）
        const offset = (hash(`semantic-fan:${groupKey}:${ring.distance}:${ring.radius}:${group.anchorId}`) % 31) / 100
        slots.push({ entryId: item.entry.id, target: wrapAngle(group.anchorAngle + (Math.PI * 2 * index) / size + offset) })
        return
      }
      const fanWidth = Math.min((size - 1) * minimumSeparation, proportionalArc)
      const fanOffset = size === 1 ? 0 : fanWidth * (index / (size - 1) - 0.5)
      slots.push({ entryId: item.entry.id, target: wrapAngle(group.anchorAngle + fanOffset) })
    })
  }

  // 弹簧拉向目标扇区角度 + 成对环形排斥保证最小间距。
  // 固定迭代次数与固定遍历顺序，结果确定性；相邻扇区重叠时排斥力会把两组对称推开。
  const relaxed = slots.map(item => ({ ...item, angle: item.target }))
  for (let iteration = 0; iteration < 26; iteration += 1) {
    for (const item of relaxed) {
      const drift = wrapAngle(item.target - item.angle)
      item.angle = wrapAngle(item.angle + drift * 0.16)
    }
    for (let leftIndex = 0; leftIndex < relaxed.length; leftIndex += 1) {
      for (let rightIndex = leftIndex + 1; rightIndex < relaxed.length; rightIndex += 1) {
        const left = relaxed[leftIndex]
        const right = relaxed[rightIndex]
        const gap = wrapAngle(right.angle - left.angle)
        if (Math.abs(gap) >= minimumSeparation) continue
        const push = (minimumSeparation - Math.abs(gap)) / 2
        const sign = gap >= 0 ? 1 : -1
        left.angle = wrapAngle(left.angle - push * sign)
        right.angle = wrapAngle(right.angle + push * sign)
      }
    }
  }
  relaxed.forEach(item => ringAngles.set(item.entryId, item.angle))

  // 无任何方向的节点：摊入「已放置角度」之间的最大空隙（含核心、之前各环与本环
  // 已锚定的节点），避免与其它节点方向重叠。
  const unanchored = entries.filter(item => item.anchorAngle === null)
  if (unanchored.length) {
    fillLargestAngularGaps(ringAngles, unanchored.map(item => item.entry.id))
  }
  if (ring.dense) enforceRingAngularSpacing(ring, ringAngles, ring.minimumArc)
}

// ─────────────────────────────────────────────────────────────────────────────
// 语义环形布局的系统级默认常量。
// 之前一级环形半径、节点弧长都按「当前域的最大节点尺寸 / 最大标签宽度」逐个域
// 计算，导致不同域的一级线条长度、对象间距宽窄不一：标签长的域一圈很大、标签短的
// 域一圈很小。这里统一成固定系统默认值，保证：
//   - 围绕中心节点的一级线条长度在所有域中完全一致（系统默认值）；
//   - 二级、三级环按固定「环间距」逐级外扩，跨域也一致；
//   - 同一环上相邻对象之间的弧长固定，域内关系线不再宽窄悬殊；
//   - 「隐藏各业务分域的边框块」后整图作为单一簇，仍走同一套固定常量，观感一致。
// ─────────────────────────────────────────────────────────────────────────────
// 一级环形半径（系统默认值）：中心核心节点到一级对象中心的第一段线条长度。
const SEMANTIC_LEVEL_1_RADIUS = 130
// 相邻层级环形之间的径向间距（系统默认值）：二级比一级、三级比二级统一外扩该距离。
const SEMANTIC_LEVEL_GAP = 94
// 同一环上相邻对象中心之间的弧长（系统默认值）：保证环上对象均匀排布、不挤不松。
const SEMANTIC_NODE_ARC_LENGTH = 92
// 参与碰撞/包围盒计算的名义节点半径（节点视觉尺寸 34~46 的中间档），
// 使各域的碰撞半径只由「环层级」决定，不再随个别超大节点浮动。
const SEMANTIC_NODE_HALF_SIZE = 20
// 同层级溢出子环的径向间距：一级环放不下时，多余对象向外摊开放到次级环。
// 取值略小于层级间距，既保证溢出环与主环之间对象不至于重叠（>节点直径），
// 又让溢出环留在本层级带内、不会顶到下一层级的首环。
const SEMANTIC_OVERFLOW_GAP = 84
/**
 * 「大域」的增强参数（用户 2026-10-21："一个域里很多对象时很容易重叠，
 * 需要最小间距、一圈一圈往外扩"）。
 *
 * 小域继续保持原布局（既有快照/间距契约不动）；**单域对象数 ≥ 24** 时切换到这组参数：
 *  · 环上最小弧长 92 → 132：环容量变小、放不下的对象自然多扩一圈；
 *  · 层级间距 94 → 200、溢出环间距 84 → 120：层与层之间留出足够径向空隙，
 *    让"一圈一圈往外扩"而不是挤在相邻半径上。
 */
const SEMANTIC_DENSE_GROUP_THRESHOLD = 20
const SEMANTIC_DENSE_NODE_ARC_LENGTH = 115
// 层间距必须明显大于溢出环间距（至少留出一个节点直径 + 余量），否则溢出环会顶到下一层。
const SEMANTIC_DENSE_LEVEL_GAP = 220
const SEMANTIC_DENSE_OVERFLOW_GAP = 130
// 同一环上角度的最小间隔（硬约束）：最后一次强制排布用它兜底，
// 避免"弹簧松弛"迭代不够/两侧锚点顶住时留下小于最小弧长的角度。
const SEMANTIC_RING_MIN_GAP_PX = 24
// 域内对象中心的最小间距（节点视觉尺寸 + 该间距），最后做一次径向碰撞松弛，
// 保证任意两个对象圆之间至少留出 SEMANTIC_NODE_MIN_GAP 的空隙。
const SEMANTIC_NODE_MIN_GAP = 24

/**
 * Build the small set of visual facts needed by a semantic network.
 * Business domains are the first grouping signal; the graph itself supplies
 * degree and bridge weight so important objects and relationships stand out.
 */
export function buildSemanticGraphMetrics(classes = [], relationships = [], options = {}) {
  // singleGroup=true 时不再按业务分域分组：整张图作为单一簇参与环错开布局，
  // 用于「隐藏各业务分域的边框块」后的整图展示（展示样式不变，只不分域）。
  const singleGroup = Boolean(options.singleGroup)
  const ids = classes.map(nodeId).filter(Boolean)
  const knownIds = new Set(ids)
  const nodes = Object.fromEntries(ids.map(id => [id, {
    id,
    groupKey: singleGroup ? '__whole__' : domainKey(classes.find(item => nodeId(item) === id)),
    inDegree: 0,
    outDegree: 0,
    degree: 0,
    visualSize: 36,
    core: false,
  }]))
  const edges = {}

  relationships.forEach((relation, index) => {
    const source = text(relation.from_class || relation.source || relation.source_id)
    const target = text(relation.to_class || relation.target || relation.target_id)
    if (!knownIds.has(source) || !knownIds.has(target)) return
    const sourceNode = nodes[source]
    const targetNode = nodes[target]
    sourceNode.outDegree += 1
    sourceNode.degree += 1
    targetNode.inDegree += 1
    targetNode.degree += 1
    const id = relationId(relation, index)
    edges[id] = { id, source, target, score: 0, backbone: false }
  })

  const maxDegree = Math.max(0, ...Object.values(nodes).map(item => item.degree))
  Object.values(nodes).forEach(item => {
    // Keep the circle compact; topology is also expressed by the core ring and edge weight.
    item.visualSize = 34 + Math.min(12, item.degree * 2)
  })

  let maxEdgeScore = 0
  Object.values(edges).forEach(edge => {
    const source = nodes[edge.source]
    const target = nodes[edge.target]
    const crossGroupBonus = source.groupKey !== target.groupKey ? 1.5 : 0
    edge.score = source.degree + target.degree + crossGroupBonus
    maxEdgeScore = Math.max(maxEdgeScore, edge.score)
  })
  const backboneThreshold = maxEdgeScore * 0.58
  Object.values(edges).forEach(edge => {
    edge.backbone = edge.score >= backboneThreshold
    edge.visualWidth = edge.backbone ? 2.2 : 1.5
    edge.visualOpacity = edge.backbone ? 0.78 : 0.58
    edge.labelOpacity = edge.backbone ? 0.92 : 0.64
  })

  const groups = {}
  Object.values(nodes).forEach(node => {
    if (!groups[node.groupKey]) groups[node.groupKey] = []
    groups[node.groupKey].push(node.id)
  })
  // 内部度：只统计同域（同 groupKey）内的边数。域核心优先选「内部连通度最高」的
  // 节点，而不是总度数最高——否则像「交易订单」这种核心只有跨域边、与同域其它对象
  // 没有内部边的域，其余对象会被当作不可达丢到最外环、间隔特别远。
  const internalDegree = {}
  Object.values(edges).forEach(edge => {
    if (nodes[edge.source].groupKey !== nodes[edge.target].groupKey) return
    internalDegree[edge.source] = (internalDegree[edge.source] || 0) + 1
    internalDegree[edge.target] = (internalDegree[edge.target] || 0) + 1
  })
  Object.values(groups).forEach(group => group.sort((left, right) => (
    (internalDegree[right] || 0) - (internalDegree[left] || 0)
    || nodes[right].degree - nodes[left].degree
    || left.localeCompare(right)
  )))
  Object.values(groups).forEach(group => {
    const coreId = group.find(id => (internalDegree[id] || 0) > 0 || nodes[id].degree > 0)
    if (coreId) nodes[coreId].core = true
  })

  const groupStats = Object.fromEntries(Object.entries(groups).map(([groupKey, group]) => [groupKey, {
    groupKey,
    memberCount: group.length,
    degreeSum: group.reduce((sum, id) => sum + nodes[id].degree, 0),
    internalEdgeCount: 0,
    bridgeEdgeCount: 0,
    coreId: group.find(id => nodes[id].core) || group[0],
    prominence: 0,
  }]))
  Object.values(edges).forEach(edge => {
    const sourceGroup = groupStats[nodes[edge.source].groupKey]
    const targetGroup = groupStats[nodes[edge.target].groupKey]
    if (!sourceGroup || !targetGroup) return
    if (sourceGroup.groupKey === targetGroup.groupKey) {
      sourceGroup.internalEdgeCount += 1
      return
    }
    sourceGroup.bridgeEdgeCount += 1
    targetGroup.bridgeEdgeCount += 1
  })
  Object.values(groupStats).forEach(group => {
    const coreDegree = nodes[group.coreId]?.degree || 0
    const connectivityWeight = group.internalEdgeCount * 1.2 + group.bridgeEdgeCount * 0.75
    group.prominence = (
      Math.log2(group.memberCount + 1) * 2.2
      + Math.log2(connectivityWeight + 1) * 1.6
      + (coreDegree / Math.max(maxDegree, 1)) * 5
    )
  })

  return { nodes, edges, groups, groupStats, maxDegree, maxEdgeScore }
}

/**
 * Seed the network with the same visual hierarchy used by Semantica Explorer:
 * the most prominent community anchors the scene, while other communities sit
 * on deterministic rings around it. Nodes inside each community are arranged
 * by distance from its core object.
 */
export function buildSemanticInitialPositions(classes = [], relationships = [], options = {}) {
  const metrics = buildSemanticGraphMetrics(classes, relationships, options)
  const scale = Math.min(1, Math.max(0.56, Number(options.scale) || 1))
  const positions = {}

  const internalAdjacency = new Map()
  classes.forEach(item => internalAdjacency.set(nodeId(item), []))
  // 跨域邻接：用于把"只通过跨域边连接"的节点朝对方域方向摆放，并对齐域间桥接边
  const crossDomainAdjacency = new Map()
  classes.forEach(item => crossDomainAdjacency.set(nodeId(item), []))
  relationships.forEach(relation => {
    const source = text(relation.from_class || relation.source || relation.source_id)
    const target = text(relation.to_class || relation.target || relation.target_id)
    if (!internalAdjacency.has(source) || !internalAdjacency.has(target)) return
    const sourceGroup = metrics.nodes[source]?.groupKey
    const targetGroup = metrics.nodes[target]?.groupKey
    if (sourceGroup && targetGroup && sourceGroup !== targetGroup) {
      crossDomainAdjacency.get(source).push({ partnerId: target, partnerGroupKey: targetGroup })
      crossDomainAdjacency.get(target).push({ partnerId: source, partnerGroupKey: sourceGroup })
      return
    }
    internalAdjacency.get(source).push(target)
    internalAdjacency.get(target).push(source)
  })

  const groupKeys = Object.keys(metrics.groups)
  const groupLayouts = {}
  groupKeys.forEach(groupKey => {
    const groupNodes = metrics.groups[groupKey]
    const coreId = groupNodes.find(id => metrics.nodes[id]?.core) || groupNodes[0]
    const distanceById = new Map([[coreId, 0]])
    const queue = [coreId]
    while (queue.length) {
      const current = queue.shift()
      for (const next of internalAdjacency.get(current) || []) {
        if (distanceById.has(next)) continue
        distanceById.set(next, distanceById.get(current) + 1)
        queue.push(next)
      }
    }
    const rings = new Map()
    groupNodes.forEach((id, nodeIndex) => {
      if (id === coreId) return
      // 从核心通过内部边不可达的对象（例如同域但只靠跨域边连接的孤立对象），
      // 放到一级环（贴近核心）而不是最外环，避免小域里两三个对象间隔特别远。
      const distance = Math.min(3, distanceById.get(id) ?? 1)
      if (!rings.has(distance)) rings.set(distance, [])
      rings.get(distance).push({ id, nodeIndex })
    })
    const ringLayouts = []
    const ringAngles = new Map([[coreId, 0]])
    // 小域保持原有系统默认常量（既有快照/间距契约不变）；单域对象很多时切到
    // "大域增强"参数：环容量更小、层间距更大，放不下就多扩一圈。
    const dense = groupNodes.length >= SEMANTIC_DENSE_GROUP_THRESHOLD
    const ringGap = dense ? SEMANTIC_DENSE_LEVEL_GAP : SEMANTIC_LEVEL_GAP
    const overflowGap = dense ? SEMANTIC_DENSE_OVERFLOW_GAP : SEMANTIC_OVERFLOW_GAP
    const minimumArc = dense ? SEMANTIC_DENSE_NODE_ARC_LENGTH : SEMANTIC_NODE_ARC_LENGTH
    const baseRingRadius = SEMANTIC_LEVEL_1_RADIUS

    // 拓扑环拆分：某层对象数超过「固定半径 + 固定弧长」能容纳的数量时，
    // 溢出的对象放入同层级的次级环（半径 +overflowGap），而不是把整环半径撑大。
    // 这样一级环半径始终等于系统默认值，各域一致；二级、三级按固定环间距外扩。
    for (const [distance, ringNodes] of [...rings.entries()].sort((left, right) => left[0] - right[0])) {
      const depth = Number(distance)
      const remaining = ringNodes.slice()
      let subRing = 0
      while (remaining.length) {
        const radius = baseRingRadius + Math.max(0, depth - 1) * ringGap + subRing * overflowGap
        const capacity = Math.max(3, Math.floor((Math.PI * 2 * radius) / minimumArc))
        const entries = remaining.splice(0, capacity)
        ringLayouts.push({ distance: depth, radius, nodes: entries, dense, minimumArc })
        subRing += 1
      }
    }

    const outerRadius = ringLayouts.reduce(
      (radius, ring) => Math.max(radius, ring.radius),
      baseRingRadius,
    )
    // 簇间距计算半径：只保留节点本体的必要边距（+12），并用固定的名义节点
    // 半径，让各域的包围盒只由环层级决定，跨域间距均衡、可预期。
    const collisionRadius = outerRadius + SEMANTIC_NODE_HALF_SIZE + 12
    groupLayouts[groupKey] = { coreId, rings, ringLayouts, collisionRadius, ringAngles, minimumArc, dense }
  })

  const rankedGroups = groupKeys.sort((left, right) => (
    metrics.groupStats[right].prominence - metrics.groupStats[left].prominence
      || left.localeCompare(right)
  ))
  const groupSeeds = new Map()
  if (rankedGroups.length) groupSeeds.set(rankedGroups[0], { x: 0, y: 0 })
  let cursor = 1
  let ring = 1
  while (cursor < rankedGroups.length) {
    const ringRadius = 430 + (ring - 1) * 330
    const capacity = Math.max(4, Math.floor((Math.PI * 2 * ringRadius) / 520))
    const count = Math.min(capacity, rankedGroups.length - cursor)
    const angleOffset = ((hash(`semantic-community-ring:${ring}`) % 360) * Math.PI) / 180
    for (let index = 0; index < count; index += 1) {
      const groupKey = rankedGroups[cursor + index]
      const angle = angleOffset + (Math.PI * 2 * index) / count
      groupSeeds.set(groupKey, {
        x: Number((ringRadius * Math.cos(angle)).toFixed(3)),
        y: Number((ringRadius * Math.sin(angle)).toFixed(3)),
      })
    }
    cursor += count
    ring += 1
  }

  // 有跨域边直接相连的域对：间距可以从 112 收紧到 64，
  // 直接缩短核-核这类桥接边（此前"客服会话→服务订单"长达近 660px）
  const connectedGroupPairs = new Set()
  for (const [id, crossLinks] of crossDomainAdjacency) {
    const ownGroup = metrics.nodes[id]?.groupKey
    if (!ownGroup) continue
    for (const link of crossLinks) {
      if (!link.partnerGroupKey || link.partnerGroupKey === ownGroup) continue
      connectedGroupPairs.add([ownGroup, link.partnerGroupKey].sort().join('|'))
    }
  }

  const groupCenters = new Map([...groupSeeds.entries()].map(([key, value]) => [key, { ...value }]))
  for (let iteration = 0; iteration < 18; iteration += 1) {
    let moved = false
    for (let leftIndex = 0; leftIndex < rankedGroups.length; leftIndex += 1) {
      for (let rightIndex = leftIndex + 1; rightIndex < rankedGroups.length; rightIndex += 1) {
        const leftKey = rankedGroups[leftIndex]
        const rightKey = rankedGroups[rightIndex]
        const left = groupCenters.get(leftKey)
        const right = groupCenters.get(rightKey)
        if (!left || !right) continue
        let dx = right.x - left.x
        let dy = right.y - left.y
        let distance = Math.hypot(dx, dy)
        if (distance < 0.001) {
          const angle = ((hash(`semantic-community-collision:${leftKey}:${rightKey}`) % 360) * Math.PI) / 180
          dx = Math.cos(angle)
          dy = Math.sin(angle)
          distance = 1
        }
        const padding = connectedGroupPairs.has([leftKey, rightKey].sort().join('|')) ? 64 : 112
        const minimumDistance = groupLayouts[leftKey].collisionRadius + groupLayouts[rightKey].collisionRadius + padding
        if (distance >= minimumDistance) continue
        const overlap = minimumDistance - distance
        const ux = dx / distance
        const uy = dy / distance
        left.x -= ux * overlap * 0.52
        left.y -= uy * overlap * 0.52
        right.x += ux * overlap * 0.52
        right.y += uy * overlap * 0.52
        moved = true
      }
    }
    rankedGroups.forEach(groupKey => {
      const center = groupCenters.get(groupKey)
      const seed = groupSeeds.get(groupKey)
      if (!center || !seed) return
      center.x += (seed.x - center.x) * 0.06
      center.y += (seed.y - center.y) * 0.06
    })
    if (!moved) break
  }

  rankedGroups.forEach(groupKey => {
    const center = groupCenters.get(groupKey) || { x: 0, y: 0 }
    const { coreId, ringLayouts, ringAngles, minimumArc } = groupLayouts[groupKey]
    positions[coreId] = { x: center.x, y: center.y }

    // 每个域内没有内部邻居的节点，期望方向 = 指向其跨域邻居所在域中心的方向
    const partnerDirectionById = new Map()
    for (const id of metrics.groups[groupKey]) {
      const crossLinks = crossDomainAdjacency.get(id) || []
      if (!crossLinks.length) continue
      const directions = crossLinks
        .map(link => {
          const partnerCenter = groupCenters.get(link.partnerGroupKey)
          if (!partnerCenter) return null
          return Math.atan2(partnerCenter.y - center.y, partnerCenter.x - center.x)
        })
        .filter(Number.isFinite)
      if (directions.length) partnerDirectionById.set(id, circularMean(directions))
    }

    for (const ring of ringLayouts) {
      placeRingAngles({ ring, ringAngles, internalAdjacency, metrics, minimumArc, partnerDirectionById, groupKey })
    }
    // 大域：整环朝向邻居方向微旋转，减少跨环连线绕行/重叠（小域保持原布局）。
    if (groupLayouts[groupKey].dense) {
      optimizeDenseRingRotations({ ringLayouts, ringAngles, internalAdjacency })
    }
    for (const ring of ringLayouts) {
      ring.nodes.forEach(entry => {
        const angle = ringAngles.get(entry.id)
        if (!Number.isFinite(angle)) return
        positions[entry.id] = {
          x: center.x + Math.cos(angle) * ring.radius,
          y: center.y + Math.sin(angle) * ring.radius,
        }
      })
    }
    // 大域：环间径向碰撞兜底（有重叠才推），重叠只把对象往外推，不扭乱角度。
    // 小域保持既有布局/快照契约，不做额外松弛。
    if (groupLayouts[groupKey].dense) {
      relaxDomainNodeOverlaps({
        ids: metrics.groups[groupKey],
        coreId,
        center,
        positions,
        metrics,
      })
    }
  })

  // 跨域桥接对齐：整体旋转每个域，让与外部相连的节点朝向对方域中心，
  // 缩短域间长边（例如"客服会话→服务受理"此前长达近千像素）
  rankedGroups.forEach(groupKey => {
    const center = groupCenters.get(groupKey)
    if (!center) return
    const rotations = []
    for (const id of metrics.groups[groupKey]) {
      const crossLinks = crossDomainAdjacency.get(id) || []
      if (!crossLinks.length) continue
      const position = positions[id]
      if (!position) continue
      const offsetX = position.x - center.x
      const offsetY = position.y - center.y
      if (Math.hypot(offsetX, offsetY) < 1) continue // 域核心没有方向，跳过
      crossLinks.forEach(link => {
        const partnerCenter = groupCenters.get(link.partnerGroupKey)
        if (!partnerCenter) return
        const baseDirection = Math.atan2(partnerCenter.y - center.y, partnerCenter.x - center.x)
        // 给每个跨域节点加一个确定性角度偏移：同域多个节点指向同一跨域目标时
        // （如「客户」「客服」都指向「客服会话」），错开角度避免关系线完全重叠。
        const spread = ((hash(`bridge-spread:${id}:${link.partnerGroupKey}`) % 1000) / 1000 - 0.5) * 0.9
        const wanted = baseDirection + spread
        const current = Math.atan2(offsetY, offsetX)
        rotations.push(wrapAngle(wanted - current))
      })
    }
    if (!rotations.length) return
    const theta = circularMean(rotations)
    if (!Number.isFinite(theta) || Math.abs(theta) < 1e-6) return
    const cosTheta = Math.cos(theta)
    const sinTheta = Math.sin(theta)
    metrics.groups[groupKey].forEach(id => {
      const position = positions[id]
      if (!position) return
      const offsetX = position.x - center.x
      const offsetY = position.y - center.y
      positions[id] = {
        x: center.x + offsetX * cosTheta - offsetY * sinTheta,
        y: center.y + offsetX * sinTheta + offsetY * cosTheta,
      }
    })
  })

  // 统一缩放（缩放只影响间距，不影响角度）
  if (scale !== 1) {
    Object.values(positions).forEach(position => {
      position.x *= scale
      position.y *= scale
    })
  }

  return positions
}

export { domainKey, nodeId, relationId }
