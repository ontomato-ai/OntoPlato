import * as dagreNamespace from 'dagre'

/**
 * dagre 是 CJS：Vite 下 `import * as dagre` 直接能用，但 node:test 直接跑时
 * 命名空间里拿到的是 `{ default: dagre }`（实测 `dagre.layout is not a function`）。
 * 两边都认的取法：有 layout 就用命名空间，否则退回 default。
 */
const dagre = dagreNamespace?.layout ? dagreNamespace : (dagreNamespace?.default || dagreNamespace)

/**
 * 「域 → 对象」两级圆的布局：**复用关系图谱画布的 dagre 分层布局**。
 *
 * 为什么是这个模块：关系图谱画布（`WorkbenchRelationGraph.vue`）用
 * `dagre` 的 LR 分层（`rankdir/ranksep/nodesep/edgesep/margin` 那套参数）摆对象节点，
 * 手动建模画布以前是自己写的黄金角螺旋堆圆（`packCircles`），摆出来"挤成一坨"。
 * 用户 2026-10-09 拍板：**保留圆**（拖表落点、拖对象归域、框选、缩略图、取景全靠圆心/半径），
 * 只把"排布算法"换成关系图谱那套 —— 就是这个模块。
 *
 * 做法：把每个业务域当成 dagre 的 **compound 父节点**、对象当成子节点（带各自圆的直径），
 * 跑完分层布局后：① 域的圆心/半径 = 罩住它所有子圆的**外接圆**；② 域之间再做一次圆重叠分离
 * （关系图谱画布在 ELK 之后也有同样的后处理，因为布局引擎不保证不叠）。
 */

/** 关系图谱画布 dagre 模式的同一套参数（见 `applyDagreRelationLayout`） */
export const ONTOLOGY_DAGRE_CONFIG = {
  rankdir: 'LR',
  ranksep: 170,
  nodesep: 82,
  edgesep: 34,
  marginx: 40,
  marginy: 40,
}

/** 域圆比子圆外接圆多留的边距（气泡不能贴着域圆画） */
export const ONTOLOGY_CLUSTER_PADDING = 26

/** 域圆之间的最小间隙 */
export const ONTOLOGY_CLUSTER_GAP = 76

/**
 * @param {object} options
 * @param {Array<{key: string, nodes: Array<{key: string, radius: number}>, minRadius?: number}>} options.clusters
 * @param {Array<{source: string, target: string}>} [options.edges] 对象之间的关系（用 class_name 映射出来的）
 * @param {object} [options.config]
 * @returns {{clusters: Array<{key: string, cx: number, cy: number, radius: number, nodes: Array<{key: string, cx: number, cy: number, radius: number}>}>}}
 */
export function layoutOntologyCircles({ clusters = [], edges = [], config = {} } = {}) {
  const cfg = {
    ...ONTOLOGY_DAGRE_CONFIG,
    clusterPadding: ONTOLOGY_CLUSTER_PADDING,
    clusterGap: ONTOLOGY_CLUSTER_GAP,
    minClusterRadius: 96,
    // 每个节点在竖直方向多留的高度：收起态的对象名画在**圆下方**（对齐关系图谱画布），
    // 不留这段空间的话 dagre 会把上下节点排到名字叠在一起。
    labelReserve: 24,
    ...config,
  }
  // 间距按**节点尺寸**折算（用户 2026-10-09 八次反馈）：
  // 固定 nodesep/ranksep 时，"收起后的小圆"之间会显得空荡、"展开后的大圆"之间又可能挤，
  // 大小圆混排时更难均匀。这里取 layoutRadius 的中位数折算，再夹在 [48, 130] 之间。
  const layoutRadii = clusters
    .flatMap(cluster => (cluster.nodes || []).map(node => Math.max(1, Number(node.layoutRadius || node.radius) || 1)))
    .sort((a, b) => a - b)
  const medianRadius = layoutRadii.length ? layoutRadii[Math.floor(layoutRadii.length / 2)] : 60
  const spacing = Math.round(Math.min(130, Math.max(48, medianRadius * 0.45)))
  const ranksep = Number(config.ranksep) || Math.round(spacing * 1.6)
  const nodesep = Number(config.nodesep) || spacing
  const graph = new dagre.graphlib.Graph({ compound: true })
  graph.setGraph({
    rankdir: cfg.rankdir,
    ranksep,
    nodesep,
    edgesep: cfg.edgesep,
    marginx: cfg.marginx,
    marginy: cfg.marginy,
  })
  graph.setDefaultEdgeLabel(() => ({}))

  const radiusOf = new Map()
  const layoutRadiusOf = new Map()
  for (const cluster of clusters) {
    const clusterId = clusterIdOf(cluster.key)
    graph.setNode(clusterId, {})
    for (const node of cluster.nodes || []) {
      const radius = Math.max(1, Number(node.radius) || 1)
      // 布局用 layoutRadius（= 该对象**展开时**的半径）：这样收起/展开只改圆的视觉大小，
      // **位置和域圆都不动**（旧行为是跟着尺寸重排，用户刚记住的布局会被打乱）。
      const layoutRadius = Math.max(1, Number(node.layoutRadius || radius) || radius)
      radiusOf.set(node.key, radius)
      layoutRadiusOf.set(node.key, layoutRadius)
      graph.setNode(node.key, { width: layoutRadius * 2, height: layoutRadius * 2 + cfg.labelReserve })
      graph.setParent(node.key, clusterId)
    }
  }
  for (const edge of edges || []) {
    const source = String(edge?.source || '')
    const target = String(edge?.target || '')
    if (!source || !target || source === target) continue
    if (!graph.hasNode(source) || !graph.hasNode(target)) continue
    if (graph.hasEdge(source, target)) continue
    graph.setEdge(source, target)
  }

  dagre.layout(graph)

  const laidOut = clusters.map((cluster) => {
    const nodes = (cluster.nodes || []).map((node) => {
      const position = graph.node(node.key) || { x: 0, y: 0 }
      return {
        key: node.key,
        cx: Number(position.x) || 0,
        cy: Number(position.y) || 0,
        // 域圆按**布局半径**罩（= 展开尺寸），所以收起/展开不会让域圆忽大忽小
        radius: layoutRadiusOf.get(node.key) || radiusOf.get(node.key) || 1,
      }
    })
    const minRadius = Math.max(cfg.minClusterRadius, Number(cluster.minRadius) || 0)
    if (!nodes.length) {
      return { key: cluster.key, cx: 0, cy: 0, radius: minRadius, nodes: [] }
    }
    // 域圆 = 罩住所有子圆的外接圆（保证"对象圆永远在域圆里"这条不变量）
    let minX = Infinity
    let minY = Infinity
    let maxX = -Infinity
    let maxY = -Infinity
    for (const node of nodes) {
      minX = Math.min(minX, node.cx - node.radius)
      maxX = Math.max(maxX, node.cx + node.radius)
      minY = Math.min(minY, node.cy - node.radius)
      maxY = Math.max(maxY, node.cy + node.radius)
    }
    const cx = (minX + maxX) / 2
    const cy = (minY + maxY) / 2
    const radius = Math.max(
      minRadius,
      ...nodes.map(node => Math.hypot(node.cx - cx, node.cy - cy) + node.radius + cfg.clusterPadding),
    )
    return { key: cluster.key, cx, cy, radius, nodes }
  })

  separateCircles(laidOut, cfg.clusterGap, cfg.minClusterRadius)

  // 平移到正坐标区（和以前 packCircles 的观感一致；画布自己会用 bounds 取景）
  const minX = laidOut.length ? Math.min(...laidOut.map(item => item.cx - item.radius)) : 0
  const minY = laidOut.length ? Math.min(...laidOut.map(item => item.cy - item.radius)) : 0
  const offsetX = cfg.marginx - minX
  const offsetY = cfg.marginy - minY
  for (const cluster of laidOut) {
    translateCircle(cluster, offsetX, offsetY)
  }
  return { clusters: laidOut }
}

function clusterIdOf(key) {
  return `cluster:${String(key)}`
}

/** 圆连同它肚子里的子圆**整体平移**（只挪圆心会让对象跑出域圆） */
function translateCircle(circle, dx, dy) {
  circle.cx += dx
  circle.cy += dy
  for (const node of circle.nodes || []) {
    node.cx += dx
    node.cy += dy
  }
}

/**
 * 圆与圆的重叠分离（关系图谱画布同款后处理：布局引擎之后仍可能压在一起）。
 * 带 `nodes` 的圆整体平移，保证"域圆罩住子圆"这条不变量不被破坏。
 */
export function separateCircles(circles = [], gap = 24, minRadius = 0) {
  for (let iteration = 0; iteration < 24; iteration += 1) {
    let moved = false
    for (let i = 0; i < circles.length; i += 1) {
      for (let j = i + 1; j < circles.length; j += 1) {
        const left = circles[i]
        const right = circles[j]
        const dx = right.cx - left.cx
        const dy = right.cy - left.cy
        const distance = Math.hypot(dx, dy)
        const needed = left.radius + right.radius + gap
        if (distance >= needed) continue
        const push = (needed - distance) / 2
        const ux = distance < 0.001 ? 1 : dx / distance
        const uy = distance < 0.001 ? 0 : dy / distance
        translateCircle(left, -ux * push, -uy * push)
        translateCircle(right, ux * push, uy * push)
        moved = true
      }
    }
    if (!moved) break
  }
  for (const circle of circles) circle.radius = Math.max(circle.radius, minRadius)
  return circles
}
