import * as dagreNamespace from 'dagre'
import { t } from '../../i18n/index.js'

// dagre 是 CJS 包：Vite 走 interop，Node 原生 ESM 会把整包挂在 default 上。
const dagre = dagreNamespace.layout ? dagreNamespace : (dagreNamespace.default || dagreNamespace)

/**
 * 本体「业务流程」视图的纯算法层（无 DOM、无 vue 依赖，便于单测）。
 *
 * 2026-11-26（波叔拍板）：不再用语谓词典判断“哪条关系算流程”。
 * 谓词是开放词表（154 上 2378 条关系用了 920 种谓词），而且外键关系里根本没有
 * “时间先后”这层信息——从谓词反推流程只能靠猜，猜不准就把对象藏掉，等于把
 * 不确定性变成缺失。所以这里改成：
 *   · 可见性不归语义管：所有对象、所有关系都进图（只排掉自环，并如实报出）；
 *   · “流程”是一种读法：分层、方向、起点、回边、折行；
 *   · 语义只影响线型，来源是人工纠偏 / 建模期写入，不由这里猜。
 *
 * 方向口径：本体关系的 from→to 是**引用方向**（明细指向主数据、子单指向主单），
 * 不等于业务先后。默认按引用方向画，箭头就是“引用”含义；要看业务先后由用户
 * 在画布上翻转（overrides.reversedEdgeIds），翻过的边带 ⇄ 标记。
 */

function normalizeVerb(value = '') {
  return String(value ?? '').replace(/\s+/g, '').trim()
}

function relationVerb(relation = {}) {
  return normalizeVerb(
    relation.edge_alias
    || relation.relation_alias
    || relation.predicate_zh
    || relation.relation_type
    || relation.edge_name
    || relation.predicate_en
    || relation.name
    || '',
  )
}

function classId(item = {}) {
  return String(item.class_name || item.entity_key || item.id || item.name || '').trim()
}

function classLabel(item = {}) {
  return String(item.class_alias || item.alias || item.display_name || item.name_zh || item.class_name || item.entity_key || '').trim()
}

function classDomain(item = {}) {
  return String(item.domain || item.domain_key || '').trim()
}

function relationKey(relation = {}, index = 0) {
  return String(
    relation.relationship_key
    || relation.relation_key
    || relation.relation_id
    || relation.id
    || `${relation.from_class || ''}::${relation.to_class || ''}::${relation.edge_alias || relation.predicate_zh || index}`,
  )
}

function relationLabel(relation = {}) {
  return String(
    relation.edge_alias
    || relation.relation_alias
    || relation.predicate_zh
    || relation.relation_type
    || relation.edge_name
    || relation.predicate_en
    || relation.name
    || t('关系'),
  ).trim()
}

// ── 回边检测 ──────────────────────────────────────────────
/** 用 DFS 找有向图里的回边（指向祖先节点的边）：业务闭环（退货、复诊）会出现在这里。 */
export function findBackEdges(nodeIds = [], edges = []) {
  const adjacency = new Map(nodeIds.map(id => [id, []]))
  edges.forEach(edge => {
    if (!adjacency.has(edge.from)) return
    adjacency.get(edge.from).push(edge)
  })
  const state = new Map() // 0=未访问 1=在栈上 2=已完成
  const backEdges = new Set()
  const visit = (id) => {
    state.set(id, 1)
    for (const edge of adjacency.get(id) || []) {
      const next = edge.to
      if (!state.has(next)) {
        visit(next)
        continue
      }
      if (state.get(next) === 1) backEdges.add(edge.id)
    }
    state.set(id, 2)
  }
  nodeIds.forEach(id => {
    if (!state.has(id)) visit(id)
  })
  return backEdges
}

// ── 起点的分层距离 ────────────────────────────────────────
/**
 * 从起点沿**流程方向**做 BFS，得到每个节点的层号。
 * 回边不参与距离计算（否则环会让距离反向缩短）。
 */
function layersAroundStart(startId = '', edges = []) {
  const forward = new Map()
  const backward = new Map()
  edges.forEach(edge => {
    if (!forward.has(edge.from)) forward.set(edge.from, [])
    forward.get(edge.from).push(edge.to)
    if (!backward.has(edge.to)) backward.set(edge.to, [])
    backward.get(edge.to).push(edge.from)
  })
  const walk = (adjacency) => {
    const nodeIds = new Set([startId])
    const inDegree = new Map([[startId, 0]])
    adjacency.forEach((targets, from) => {
      nodeIds.add(from)
      targets.forEach(to => {
        nodeIds.add(to)
        inDegree.set(to, (inDegree.get(to) || 0) + 1)
      })
    })
    nodeIds.forEach(id => { if (!inDegree.has(id)) inDegree.set(id, 0) })
    const outgoing = new Map([...nodeIds].map(id => [id, adjacency.get(id) || []]))
    const queue = [...nodeIds].filter(id => inDegree.get(id) === 0)
    const distance = new Map([[startId, 0]])
    for (let index = 0; index < queue.length; index += 1) {
      const current = queue[index]
      for (const next of outgoing.get(current) || []) {
        if (distance.has(current)) {
          distance.set(next, Math.max(distance.get(next) ?? -Infinity, distance.get(current) + 1))
        }
        const nextDegree = inDegree.get(next) - 1
        inDegree.set(next, nextDegree)
        if (nextDegree === 0) queue.push(next)
      }
    }
    return distance
  }
  return { downstream: walk(forward), upstream: walk(backward) }
}

// ── 连通分量 ──────────────────────────────────────────────
function buildComponents(nodeIds = [], edges = []) {
  const adjacency = new Map(nodeIds.map(id => [id, new Set()]))
  edges.forEach(edge => {
    if (!adjacency.has(edge.from) || !adjacency.has(edge.to)) return
    adjacency.get(edge.from).add(edge.to)
    adjacency.get(edge.to).add(edge.from)
  })
  const seen = new Set()
  const components = []
  nodeIds.forEach(id => {
    if (seen.has(id)) return
    const members = []
    const queue = [id]
    seen.add(id)
    while (queue.length) {
      const current = queue.shift()
      members.push(current)
      for (const next of adjacency.get(current) || []) {
        if (seen.has(next)) continue
        seen.add(next)
        queue.push(next)
      }
    }
    components.push(members)
  })
  return components
}

// ── 分层（dagre）────────────────────────────────────────
function layoutComponent(nodeIds = [], edges = []) {
  const graph = new dagre.graphlib.Graph()
  graph.setGraph({ rankdir: 'LR', nodesep: 46, ranksep: 132, marginx: 0, marginy: 0 })
  graph.setDefaultEdgeLabel(() => ({}))
  nodeIds.forEach(id => graph.setNode(id, { width: 168, height: 56 }))
  // 回边不参与排名，否则 dagre 会被环拖成一条长链
  const backEdges = findBackEdges(nodeIds, edges)
  edges.forEach(edge => {
    if (backEdges.has(edge.id)) return
    graph.setEdge(edge.from, edge.to)
  })
  dagre.layout(graph)
  const ranks = new Map()
  nodeIds.forEach(id => {
    const x = Number(graph.node(id)?.x || 0)
    ranks.set(id, x)
  })
  const uniqueRanks = [...new Set([...ranks.values()])].sort((left, right) => left - right)
  const rankIndex = new Map(uniqueRanks.map((rank, index) => [rank, index]))
  const layers = new Map()
  nodeIds.forEach(id => layers.set(id, rankIndex.get(ranks.get(id)) || 0))
  // 有多条上游路径时按最深前驱 + 1 排层：A→C 与 A→B→C 中，C 必须在 B 后一列。
  // DFS 回边已排除，剩余子图无环；拓扑传播线性计算最长上游深度。
  const nodeSet = new Set(nodeIds)
  const rankedEdges = edges.filter(edge => !backEdges.has(edge.id) && nodeSet.has(edge.from) && nodeSet.has(edge.to))
  const outgoing = new Map(nodeIds.map(id => [id, []]))
  const inDegree = new Map(nodeIds.map(id => [id, 0]))
  rankedEdges.forEach(edge => {
    outgoing.get(edge.from).push(edge)
    inDegree.set(edge.to, inDegree.get(edge.to) + 1)
  })
  const queue = nodeIds.filter(id => inDegree.get(id) === 0)
  for (let index = 0; index < queue.length; index += 1) {
    const id = queue[index]
    for (const edge of outgoing.get(id)) {
      layers.set(edge.to, Math.max(layers.get(edge.to) ?? 0, (layers.get(id) ?? 0) + 1))
      const nextDegree = inDegree.get(edge.to) - 1
      inDegree.set(edge.to, nextDegree)
      if (nextDegree === 0) queue.push(edge.to)
    }
  }
  // 同层内的纵向顺序沿用 dagre 的 y（它已经做过交叉最小化），渲染层只负责换成像素
  const orders = new Map()
  const byLayer = new Map()
  nodeIds.forEach(id => {
    const layer = layers.get(id) || 0
    if (!byLayer.has(layer)) byLayer.set(layer, [])
    byLayer.get(layer).push(id)
  })
  byLayer.forEach(items => {
    items
      .sort((left, right) => Number(graph.node(left)?.y || 0) - Number(graph.node(right)?.y || 0) || left.localeCompare(right))
      .forEach((id, index) => orders.set(id, index))
  })
  return { layers, orders, backEdges, rankCount: new Set(layers.values()).size }
}

/**
 * 起点：只按结构选，不看谓词。
 * 优先入度为 0 的对象，取「沿出边能走到最多对象」的那个（可达集最大）；
 * 整块都是环时退回出度最大的对象。同分用 id 稳定排序，保证每次打开图一样。
 */
function pickStartId(members = [], edges = [], inDegree = new Map(), outDegree = new Map()) {
  const forward = new Map()
  edges.forEach(edge => {
    if (!forward.has(edge.from)) forward.set(edge.from, [])
    forward.get(edge.from).push(edge.to)
  })
  const reachableCount = (startId) => {
    const seen = new Set([startId])
    const queue = [startId]
    while (queue.length) {
      const current = queue.shift()
      for (const next of forward.get(current) || []) {
        if (seen.has(next)) continue
        seen.add(next)
        queue.push(next)
      }
    }
    return seen.size - 1
  }
  const entries = members.filter(id => (inDegree.get(id) || 0) === 0 && (outDegree.get(id) || 0) > 0)
  const pool = entries.length ? entries : members
  const scored = pool
    .map(id => ({
      id,
      score: reachableCount(id) * 3 + (outDegree.get(id) || 0) - (inDegree.get(id) || 0) * 2,
    }))
    .sort((left, right) => right.score - left.score || left.id.localeCompare(right.id))
  return { startId: scored[0]?.id || members[0] || '', entryCount: entries.length }
}

/** 域汇总视图里，一个业务域用一个合成节点表示（前缀避免与真实对象名冲突）。 */
function domainNodeId(key = '') {
  return `__domain__:${key}`
}

/** 从某个对象出发，沿出边（下游）或入边（上游）做可达集。 */
function collectFocusSet(startId = '', edges = [], direction = 'downstream') {
  const adjacency = new Map()
  edges.forEach(edge => {
    const from = direction === 'upstream' ? edge.to : edge.from
    const to = direction === 'upstream' ? edge.from : edge.to
    if (!adjacency.has(from)) adjacency.set(from, [])
    adjacency.get(from).push(to)
  })
  const seen = new Set([startId])
  const queue = [startId]
  while (queue.length) {
    const current = queue.shift()
    for (const next of adjacency.get(current) || []) {
      if (seen.has(next)) continue
      seen.add(next)
      queue.push(next)
    }
  }
  return seen
}

/**
 * 按业务域汇总：每个域一个合成对象，域内关系收成计数，域与域之间的交接关系聚合成一条边。
 * 用途是「先看域之间怎么交接，再点进去看域内对象」，不是语义判断。
 */
function aggregateByDomain(classById = new Map(), edges = [], visibleIds = new Set()) {
  const domainOf = (id) => classDomain(classById.get(id) || '')
  const domainMeta = new Map()
  visibleIds.forEach(id => {
    const key = domainOf(id)
    const current = domainMeta.get(key) || { objectCount: 0 }
    current.objectCount += 1
    domainMeta.set(key, current)
  })

  const groupedClassById = new Map()
  domainMeta.forEach((meta, key) => {
    const id = domainNodeId(key)
    groupedClassById.set(id, {
      class_name: id,
      name_zh: key || t('未分域'),
      domain: key,
      grouped: true,
      objectCount: meta.objectCount,
      // 合成对象的「属性数」不参与展示，这里按对象数占位只为复用卡片宽度估算
      attributes: Array.from({ length: meta.objectCount }, () => ({})),
    })
  })

  const buckets = new Map()
  let sameDomainEdgeCount = 0
  edges.forEach(edge => {
    const from = domainNodeId(domainOf(edge.from))
    const to = domainNodeId(domainOf(edge.to))
    if (from === to) {
      sameDomainEdgeCount += 1
      return
    }
    const key = `${from}->${to}`
    const bucket = buckets.get(key) || { id: key, from, to, count: 0, labels: new Set() }
    bucket.count += 1
    if (edge.label) bucket.labels.add(edge.label)
    buckets.set(key, bucket)
  })

  const groupedEdges = [...buckets.values()].map(bucket => ({
    id: bucket.id,
    from: bucket.from,
    to: bucket.to,
    sourceFrom: bucket.from,
    sourceTo: bucket.to,
    reversed: false,
    manualReversed: false,
    // 一条汇总边可能来自多种谓词：取前三个做提示，真实条数看 count
    label: [...bucket.labels].slice(0, 3).join(' / '),
    count: bucket.count,
    grouped: true,
    verb: '',
    raw: null,
  }))

  return {
    classById: groupedClassById,
    edges: groupedEdges,
    visibleIds: new Set(groupedClassById.keys()),
    sameDomainEdgeCount,
  }
}

/**
 * 构建业务流程视图的数据。
 *
 * 每条关系都是一条边（关系方向＝引用方向）；对象全量出现，没有任何“判不出语义就不画”的分支。
 * 唯一被剔除的是自环（from === to），并会出现在 health.selfLoopRelations 里由界面如实报出。
 *
 * @param {object}   input
 * @param {Array}    input.classes        本体对象
 * @param {Array}    input.relationships  本体关系
 * @param {string}   input.domainFilter   业务域过滤（可选，保留该域及其一跳邻域）
 * @param {string}   input.startClassName 人工指定起点（可选）
 * @param {string}   input.focusClassName 只看某个对象的上下游（可选，聚焦不是过滤语义）
 * @param {string}   input.focusDirection `downstream`（默认）或 `upstream`
 * @param {boolean}  input.groupByDomain  按业务域汇总（每个域一个合成节点，域内关系只计数）
 * @param {object}   input.overrides      人工纠偏：
 *   · startClassName   指定的流程起点（不在某个分量里时该分量仍走结构打分）
 *   · reversedEdgeIds  强制翻转方向的边 id（本体的引用方向 ≠ 业务先后）
 *   · hiddenEdgeIds    排除的单条关系（显式人工动作，不是自动判定）
 *   · hiddenVerbs      排除某一类谓词（显式人工动作）
 *   · hiddenClassNames 排除的对象（连带它的所有关系）
 */
export function buildOntologyProcessGraph({
  classes = [],
  relationships = [],
  domainFilter = '',
  startClassName = '',
  focusClassName = '',
  focusDirection = 'downstream',
  groupByDomain = false,
  overrides = {},
} = {}) {
  const reversedEdgeIds = new Set((overrides.reversedEdgeIds || []).map(String))
  const hiddenEdgeIds = new Set((overrides.hiddenEdgeIds || []).map(String))
  const hiddenVerbs = new Set((overrides.hiddenVerbs || []).map(normalizeVerb))
  const hiddenClassNames = new Set((overrides.hiddenClassNames || []).map(String))
  const manualStart = String(overrides.startClassName || startClassName || '').trim()

  let classById = new Map()
  classes.forEach(item => {
    const id = classId(item)
    if (id && !hiddenClassNames.has(id)) classById.set(id, item)
  })

  let edges = []
  const selfLoopRelations = []
  let overriddenCount = 0
  const touchedIds = new Set()

  // 域过滤只看“哪些对象在这个域里”，不做语义判断
  const inDomain = (id) => {
    if (!domainFilter) return true
    return classDomain(classById.get(id) || {}) === domainFilter
  }

  relationships.forEach((relation, index) => {
    const from = String(relation.from_class || '').trim()
    const to = String(relation.to_class || '').trim()
    if (!from || !to) return
    if (!classById.has(from) || !classById.has(to)) {
      if (hiddenClassNames.has(from) || hiddenClassNames.has(to)) overriddenCount += 1
      return
    }
    const label = relationLabel(relation)
    const verb = relationVerb(relation)
    const id = relationKey(relation, index)
    // 自环不是“被隐藏”，是数据本身没有双向关系可言：照实记下来，交给体检面板
    if (from === to) {
      selfLoopRelations.push({
        id,
        label,
        className: from,
        classLabel: classLabel(classById.get(from) || {}) || from,
      })
      return
    }
    if (hiddenEdgeIds.has(id) || (verb && hiddenVerbs.has(verb))) {
      overriddenCount += 1
      return
    }
    if (domainFilter && !inDomain(from) && !inDomain(to)) return
    // 人工翻转：默认就是引用方向（from→to），翻过的边展示成 ⇄
    const flipped = reversedEdgeIds.has(id)
    if (flipped) overriddenCount += 1
    edges.push({
      id,
      from: flipped ? to : from,
      to: flipped ? from : to,
      sourceFrom: from,
      sourceTo: to,
      reversed: flipped,
      manualReversed: flipped,
      label,
      verb,
      raw: relation,
    })
    touchedIds.add(from)
    touchedIds.add(to)
  })

  // 可见对象：域过滤时取该域对象 + 被保留关系带出来的邻域；否则全部
  let visibleIds = new Set()
  classById.forEach((_item, id) => {
    if (inDomain(id)) visibleIds.add(id)
  })
  touchedIds.forEach(id => visibleIds.add(id))

  const realObjectCount = visibleIds.size
  const sourceEdgeCount = edges.length

  // ── 聚焦：只看某个对象的上下游（读法，不是语义判断）────────────────
  let focusInfo = null
  if (!groupByDomain && focusClassName) {
    const focusId = String(focusClassName)
    if (visibleIds.has(focusId)) {
      const focusSet = collectFocusSet(focusId, edges, focusDirection === 'upstream' ? 'upstream' : 'downstream')
      edges = edges.filter(edge => focusSet.has(edge.from) && focusSet.has(edge.to))
      visibleIds = new Set([...visibleIds].filter(id => focusSet.has(id)))
      focusInfo = {
        className: focusId,
        label: classLabel(classById.get(focusId) || {}) || focusId,
        direction: focusDirection === 'upstream' ? 'upstream' : 'downstream',
        objectCount: visibleIds.size,
        edgeCount: edges.length,
      }
    }
  }

  // ── 域汇总：每个域一个节点，域内关系只计数，域间关系聚合成一条边 ─────────
  let grouped = false
  let sameDomainEdgeCount = 0
  if (groupByDomain) {
    const aggregated = aggregateByDomain(classById, edges, visibleIds)
    classById = aggregated.classById
    edges = aggregated.edges
    visibleIds = aggregated.visibleIds
    sameDomainEdgeCount = aggregated.sameDomainEdgeCount
    grouped = true
  }

  // 输入顺序不影响分量、DFS 回边选择或 Dagre 的同层排序。
  const nodeIds = [...visibleIds].sort()
  edges.sort((left, right) => left.from.localeCompare(right.from)
    || left.to.localeCompare(right.to) || left.id.localeCompare(right.id))
  const connectedIds = new Set(edges.flatMap(edge => [edge.from, edge.to]))
  // 没有任何关系的对象不单独成带：全部收进最后一条「未连接对象」带，避免一条带一张卡
  const unconnectedIds = nodeIds.filter(id => !connectedIds.has(id))
  const components = buildComponents(nodeIds.filter(id => connectedIds.has(id)), edges)
    .sort((left, right) => right.length - left.length)

  const nodeMeta = new Map()
  const edgeRows = []
  const componentStats = []
  const multiStartComponents = []
  const healthBackEdges = []
  const healthCrossDomainEdges = []

  // 每个分量单独分层，再横向排布（多个起点 = 多条流程带）
  components
    .forEach((members, componentIndex) => {
      const memberSet = new Set(members)
      const componentEdges = edges.filter(edge => memberSet.has(edge.from) && memberSet.has(edge.to))

      const outDegree = new Map(members.map(id => [id, 0]))
      const inDegree = new Map(members.map(id => [id, 0]))
      componentEdges.forEach(edge => {
        outDegree.set(edge.from, (outDegree.get(edge.from) || 0) + 1)
        inDegree.set(edge.to, (inDegree.get(edge.to) || 0) + 1)
      })

      const picked = pickStartId(members, componentEdges, inDegree, outDegree)
      const forcedStart = focusInfo?.className || ''
      if (picked.entryCount > 1 && !forcedStart) {
        multiStartComponents.push({
          entries: members
            .filter(id => (inDegree.get(id) || 0) === 0 && (outDegree.get(id) || 0) > 0)
            .map(id => classLabel(classById.get(id) || {}) || id),
          nodeCount: members.length,
        })
      }
      // 聚焦时聚焦对象就是读向锚点；否则：多个入口不假装唯一“起点”，
      // 用户右键指定起点后，标记才落到那个对象上。
      const forcedEntry = Boolean(forcedStart) && memberSet.has(forcedStart)
      const manualEntry = Boolean(manualStart) && memberSet.has(manualStart)
      const ambiguous = picked.entryCount > 1
      let startId = ''
      if (forcedEntry) startId = forcedStart
      else if (manualEntry) startId = manualStart
      else startId = ambiguous ? '' : (picked.startId || members[0] || '')

      const layout = layoutComponent(members, componentEdges)
      const { layers, orders, backEdges } = layout
      let rankCount = layout.rankCount
      // 人工起点：以它为第 0 层重排（沿流程方向做 BFS，回边不参与）
      if (manualStart && memberSet.has(manualStart) && manualStart === startId) {
        const { downstream, upstream } = layersAroundStart(
          startId,
          componentEdges.filter(edge => !backEdges.has(edge.id)),
        )
        const downstreamMax = Math.max(0, ...[...downstream.values()])
        // 下游取正层；没被起点影响到的上游取负层（前置条件），视觉上排在起点左侧。
        // 既保留完整链路，又不会出现「起点标记落在流程中间」的矛盾。
        let orphanLayer = downstreamMax + 1
        members.forEach(id => {
          if (downstream.has(id)) {
            layers.set(id, downstream.get(id))
            return
          }
          if (upstream.has(id)) {
            layers.set(id, -upstream.get(id))
            return
          }
          layers.set(id, orphanLayer)
          orphanLayer += 1
        })
        rankCount = Math.max(1, new Set([...layers.values()]).size)
      }

      members.forEach(id => {
        const cls = classById.get(id) || {}
        nodeMeta.set(id, {
          id,
          className: id,
          label: classLabel(cls) || id,
          domainKey: classDomain(cls),
          layer: layers.get(id) || 0,
          order: orders.get(id) || 0,
          componentIndex,
          isStart: id === startId,
          unconnected: false,
          attributeCount: Array.isArray(cls.attributes) ? cls.attributes.length : 0,
          objectCount: Number(cls.objectCount) || 0,
          grouped: Boolean(cls.grouped),
        })
      })
      componentEdges.forEach(edge => {
        const isBack = backEdges.has(edge.id)
        const fromDomain = classDomain(classById.get(edge.from) || {})
        const toDomain = classDomain(classById.get(edge.to) || {})
        const crossDomain = Boolean(fromDomain && toDomain && fromDomain !== toDomain)
        const row = { ...edge, backEdge: isBack, crossDomain, componentIndex }
        edgeRows.push(row)
        if (isBack) healthBackEdges.push(row)
        // 域汇总模式下每条边本来就跨域，列出来只是噪音
        if (crossDomain && !grouped) healthCrossDomainEdges.push(row)
      })
      componentStats.push({
        startId,
        startLabel: classLabel(classById.get(startId) || {}) || startId,
        entryCount: picked.entryCount,
        nodeCount: members.length,
        edgeCount: componentEdges.length,
        layerCount: rankCount,
        backEdgeCount: backEdges.size,
        unconnected: false,
      })
    })

  // 没有任何关系的对象：统一收进最后一条带，仍然出现在画布上（不隐藏、不折叠）
  if (unconnectedIds.length) {
    const componentIndex = componentStats.length
    const ordered = unconnectedIds
      .slice()
      .sort((left, right) => (classLabel(classById.get(left) || {}) || left)
        .localeCompare(classLabel(classById.get(right) || {}) || right, 'zh-Hans-CN'))
    ordered.forEach((id, index) => {
      nodeMeta.set(id, {
        id,
        className: id,
        label: classLabel(classById.get(id) || {}) || id,
        domainKey: classDomain(classById.get(id) || {}),
        layer: 0,
        order: index,
        componentIndex,
        isStart: false,
        unconnected: true,
        attributeCount: Array.isArray(classById.get(id)?.attributes) ? classById.get(id).attributes.length : 0,
        objectCount: Number(classById.get(id)?.objectCount) || 0,
        grouped: Boolean(classById.get(id)?.grouped),
      })
    })
    componentStats.push({
      startId: '',
      startLabel: '',
      entryCount: 0,
      nodeCount: ordered.length,
      edgeCount: 0,
      layerCount: 1,
      backEdgeCount: 0,
      unconnected: true,
    })
  }

  const nodes = [...nodeMeta.values()]
  const unconnectedObjects = unconnectedIds.map(id => ({
    id,
    label: classLabel(classById.get(id) || {}) || id,
    domainKey: classDomain(classById.get(id) || {}),
  }))

  return {
    nodes,
    edges: edgeRows,
    components: componentStats,
    unconnectedObjects,
    stats: {
      grouped,
      objectCount: realObjectCount,
      nodeCount: nodes.length,
      edgeCount: edgeRows.length,
      sourceEdgeCount,
      sameDomainEdgeCount,
      focus: focusInfo,
      selfLoopCount: selfLoopRelations.length,
      backEdgeCount: edgeRows.filter(edge => edge.backEdge).length,
      crossDomainEdgeCount: healthCrossDomainEdges.length,
      unconnectedObjectCount: unconnectedObjects.length,
      componentCount: componentStats.length,
      overriddenCount,
    },
    /** 流程体检：只报事实，不给分数、不做语义判断。 */
    health: {
      unconnectedObjects,
      selfLoopRelations,
      backEdges: healthBackEdges.map(edge => ({
        id: edge.id,
        label: edge.label,
        from: classLabel(classById.get(edge.from) || {}) || edge.from,
        to: classLabel(classById.get(edge.to) || {}) || edge.to,
      })),
      crossDomainEdges: healthCrossDomainEdges.map(edge => ({
        id: edge.id,
        label: edge.label,
        from: classLabel(classById.get(edge.from) || {}) || edge.from,
        to: classLabel(classById.get(edge.to) || {}) || edge.to,
      })),
      multiStartComponents,
    },
  }
}

// ── 坐标计算（分层折行 / 泳道）──────────────────────────────
// 放在算法层而不是组件里：折行与泳道是纯几何，必须能被单测覆盖。

export const PROCESS_NODE_WIDTH = 168
export const PROCESS_NODE_HEIGHT = 48

export const PROCESS_LAYOUT_DEFAULTS = Object.freeze({
  colWidth: 210,
  // 固定节点尺寸，层与层之间保留连线空间。
  colGap: 40,
  nodeHeight: PROCESS_NODE_HEIGHT,
  nodeGap: 22,
  foldGap: 32,
  // 同层对象保持在同一列，旧调用者仍可传入列容量配置。
  maxRowsPerColumn: 6,
  // 每折的最大像素宽：按宽度折行（而不是按“几层”），宽屏铺得满、窄屏也不会拉成千行
  foldWidth: 1900,
  laneHeight: 120,
  // 两张底板的上下内边距也占用组间空间。
  bandGap: 88,
  padding: 48,
})

/** 域内关系独立排名，跨域关系保留在图中，不改变域内阅读顺序。 */
export function buildDomainProcessLayout(nodes = [], edges = [], options = {}) {
  const groups = new Map()
  const domainById = new Map()
  for (const node of nodes) {
    const domain = node.domainKey || ''
    if (!groups.has(domain)) groups.set(domain, [])
    groups.get(domain).push(node)
    domainById.set(node.id, domain)
  }
  const internalEdges = new Map()
  for (const edge of edges) {
    const domain = domainById.get(edge.from)
    if (domain === undefined || domain !== domainById.get(edge.to)) continue
    if (!internalEdges.has(domain)) internalEdges.set(domain, [])
    internalEdges.get(domain).push(edge)
  }
  const positions = new Map()
  const padding = 48
  const nodeHeight = options.nodeHeight || PROCESS_NODE_HEIGHT
  const domainGap = 124
  let top = 0
  const domains = [...groups.keys()].sort((a, b) => Number(!a) - Number(!b) || a.localeCompare(b))
  for (const [domainIndex, domain] of domains.entries()) {
    const members = groups.get(domain).slice().sort((a, b) => a.id.localeCompare(b.id))
    const localEdges = internalEdges.get(domain) || []
    const { layers, orders, backEdges } = layoutComponent(members.map(node => node.id), localEdges)
    const start = options.startClassName
    if (members.some(node => node.id === start)) {
      const { downstream, upstream } = layersAroundStart(start, localEdges.filter(edge => !backEdges.has(edge.id)))
      const shift = (downstream.size || 1) + members.length
      for (const node of members) {
        if (downstream.has(node.id)) layers.set(node.id, downstream.get(node.id))
        else if (upstream.has(node.id)) layers.set(node.id, -upstream.get(node.id))
        else layers.set(node.id, shift + layers.get(node.id))
      }
    }
    const ranked = members.map(node => ({ ...node, componentIndex: 0, layer: layers.get(node.id), order: orders.get(node.id) }))
    const local = buildProcessPositions(ranked, {
      padding, foldWidth: 1220, nodeHeight,
      colGap: 112, nodeGap: 28, foldGap: 60,
    })
    // 多域时以域为单位左右错开一个节点宽度；域内列结构保持不变。
    const domainOffsetX = domainIndex % 2 ? PROCESS_NODE_WIDTH : 0
    let bottom = 0
    for (const [id, point] of local) {
      positions.set(id, { ...point, x: point.x + domainOffsetX, y: point.y + top, domain })
      bottom = Math.max(bottom, point.y + nodeHeight / 2)
    }
    // 下一域的首行已经包含 padding，组间距按相邻节点的边缘计算。
    top += bottom + domainGap - padding
  }
  return positions
}

/**
 * 根据实际（含手动自定义）节点位置生成互不重叠的数据域背景。
 * 发生碰撞时只将后续域及其节点整体下移，保持域内自定义相对布局。
 */
export function resolveProcessDomainBands(nodes = [], positions = new Map(), autoPositions = positions, {
  padding = 14,
  domainGap = 24,
  titleHeight = 14,
  nodeHeight = PROCESS_NODE_HEIGHT,
} = {}) {
  const groups = new Map()
  nodes.forEach(node => {
    const key = node.domainKey || ''
    if (!groups.has(key)) groups.set(key, [])
    groups.get(key).push(node)
  })

  const domains = [...groups].map(([key, members]) => {
    const boxes = members.map(node => {
      const point = positions.get(node.id) || { x: 0, y: 0 }
      const auto = autoPositions.get(node.id) || point
      const width = PROCESS_NODE_WIDTH
      return { node, x: Number(point.x) || 0, y: Number(point.y) || 0, width, orderY: Number(auto.y) || 0 }
    })
    const minX = Math.min(...boxes.map(box => box.x - box.width / 2))
    const maxX = Math.max(...boxes.map(box => box.x + box.width / 2))
    const minY = Math.min(...boxes.map(box => box.y - nodeHeight / 2)) - padding - titleHeight
    const maxY = Math.max(...boxes.map(box => box.y + nodeHeight / 2)) + padding
    return {
      key,
      boxes,
      x: minX - padding,
      width: maxX - minX + padding * 2,
      y: minY,
      height: maxY - minY,
      orderY: Math.min(...boxes.map(box => box.orderY)),
    }
  }).sort((left, right) => left.orderY - right.orderY || left.key.localeCompare(right.key))

  const adjustedPositions = new Map(positions)
  const bands = []
  let previousBottom = -Infinity
  domains.forEach(domain => {
    const top = Math.max(domain.y, previousBottom + domainGap)
    const shiftY = top - domain.y
    domain.boxes.forEach(box => {
      const current = adjustedPositions.get(box.node.id) || { x: box.x, y: box.y, width: box.width }
      adjustedPositions.set(box.node.id, { ...current, y: current.y + shiftY })
    })
    bands.push({ id: domain.key, x: domain.x, y: top, width: domain.width, height: domain.height })
    previousBottom = top + domain.height
  })
  return { positions: adjustedPositions, bands }
}

export function processNeighbors(edges, objectId) {
  const incoming = new Set()
  const outgoing = new Set()
  if (objectId) {
    for (const edge of edges) {
      if (edge.to === objectId) incoming.add(edge.from)
      if (edge.from === objectId) outgoing.add(edge.to)
    }
  }
  return { incoming, outgoing }
}

export function estimateProcessNodeWidth() {
  return PROCESS_NODE_WIDTH
}

/**
 * 把「分量 / 层 / 层内顺序」换成像素坐标。
 * - flow：按层从左到右；超过 foldLayers 层时折行（蛇形，第二折从右往左），避免一条带无限长；
 * - lane：按业务域分行（泳道），x 仍是层，y 是域行。
 */
export function buildProcessPositions(nodes = [], options = {}) {
  const config = { ...PROCESS_LAYOUT_DEFAULTS, ...options }
  const mode = config.mode === 'lane' ? 'lane' : 'flow'
  const positions = new Map()

  if (mode === 'lane') {
    // 泳道：每个业务域一行。同一域、同一层的多个对象**要在行内上下错开**，
    // 否则 x/y 全相同会完全重叠（2026-11-25 波叔反馈）。
    const domains = []
    nodes.forEach(node => {
      if (!domains.includes(node.domainKey)) domains.push(node.domainKey)
    })
    const laneGap = 18
    let cursorY = config.padding
    domains.forEach(domainKey => {
      const members = nodes.filter(node => node.domainKey === domainKey)
      const perLayerCount = new Map()
      members.forEach(node => {
        const layer = Number(node.layer) || 0
        perLayerCount.set(layer, (perLayerCount.get(layer) || 0) + 1)
      })
      const rowCount = Math.max(1, ...perLayerCount.values())
      const slotHeight = config.nodeHeight + 12
      const laneHeight = rowCount * slotHeight + laneGap * 2
      const usedInLayer = new Map()
      members.forEach(node => {
        const layer = Number(node.layer) || 0
        const indexInLayer = usedInLayer.get(layer) || 0
        usedInLayer.set(layer, indexInLayer + 1)
        const width = estimateProcessNodeWidth(node.label)
        const left = config.padding + 96 + layer * 168
        positions.set(node.id, {
          x: left + width / 2,
          y: cursorY + laneGap + config.nodeHeight / 2 + indexInLayer * slotHeight,
          width,
          lane: domainKey,
          laneY: cursorY,
          laneHeight,
        })
      })
      cursorY += laneHeight
    })
    return positions
  }

  const byComponent = new Map()
  nodes.forEach(node => {
    if (!byComponent.has(node.componentIndex)) byComponent.set(node.componentIndex, [])
    byComponent.get(node.componentIndex).push(node)
  })
  let bandTop = config.padding
  ;[...byComponent.keys()].sort((left, right) => left - right).forEach(componentIndex => {
    const members = byComponent.get(componentIndex) || []
    const layers = [...new Set(members.map(node => Number(node.layer) || 0))].sort((left, right) => left - right)

    // 一个图论层级就是一列，不能把同层对象横向拆到下一列；对象多时只增加本列高度。
    const columns = layers.map(layer => {
      const items = members
        .filter(node => (Number(node.layer) || 0) === layer)
        .sort((left, right) => (Number(left.order) || 0) - (Number(right.order) || 0) || left.id.localeCompare(right.id))
      return {
        layer,
        nodes: items,
        width: Math.max(...items.map(node => estimateProcessNodeWidth(node.label))),
      }
    })
    /**
     * 折行按**像素宽**而不是层数：全量关系下每层卡片数量差别很大，
     * 按层数折会出现「一行 5 层但很窄」或「一层 14 张卡很宽」的畸形画布。
     * 蛇形折返（第二折从右往左）保持不变。
     */
    const foldGroups = []
    let group = []
    let groupWidth = 0
    columns.forEach(column => {
      const extra = (group.length ? config.colGap : 0) + column.width
      if (group.length && groupWidth + extra > config.foldWidth) {
        foldGroups.push(group)
        group = []
        groupWidth = 0
      }
      group.push(column)
      groupWidth += (group.length > 1 ? config.colGap : 0) + column.width
    })
    if (group.length) foldGroups.push(group)
    const foldWidths = foldGroups.map(items => items
      .map(column => column.width)
      .reduce((sum, width) => sum + width, 0) + config.colGap * Math.max(0, items.length - 1))
    const widestFold = Math.max(...foldWidths)

    let foldTop = bandTop
    const rowStride = config.nodeHeight + config.nodeGap
    foldGroups.forEach((fold, foldIndex) => {
      const reversed = foldIndex % 2 === 1
      const maxColumnHeight = Math.max(...fold.map(column =>
        (column.nodes.length - 1) * rowStride + config.nodeHeight))
      let cursor = config.padding
      let bottom = foldTop
      fold.forEach(column => {
        const left = reversed
          ? config.padding + (widestFold - (cursor - config.padding) - column.width)
          : cursor
        const columnHeight = (column.nodes.length - 1) * rowStride + config.nodeHeight
        // 各列先围绕本折最高列纵向居中，再按相邻层错开一个节点高度。
        const centerOffset = (maxColumnHeight - columnHeight) / 2
        const staggerOffset = Math.abs(Number(column.layer) || 0) % 2 ? config.nodeHeight : 0
        column.nodes.forEach((node, indexInColumn) => {
          const width = PROCESS_NODE_WIDTH
          const y = foldTop + centerOffset + staggerOffset + indexInColumn * rowStride + config.nodeHeight / 2
          bottom = Math.max(bottom, y + config.nodeHeight / 2)
          positions.set(node.id, {
            x: left + column.width / 2,
            y,
            width,
          })
        })
        cursor += column.width + config.colGap
      })
      // 每折按实际最高的一列收尾，避免稀疏的尾折留下整块空白。
      foldTop = bottom
      if (foldIndex < foldGroups.length - 1) foldTop += config.nodeGap + config.foldGap
    })
    bandTop = foldTop + config.bandGap
  })
  return positions
}
