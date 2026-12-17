/**
 * 手动建模画布的**草稿桶 → 关系图谱数据契约**适配层（纯函数；单测 `frontend/tests/manualCanvasDraftGraph.test.js`）。
 *
 * 背景（用户 2026-10-10 十六次反馈）：右侧画布是自己用 DOM 画的"星云"（对象圆里铺 40 个属性胶囊），
 * 实测又糊又难用 —— 用户原话"可用性几乎等于0"，并要求默认就长成**关系图谱那样**。
 * 而 `WorkbenchRelationGraph.vue` 是**受控组件**（数据全走 `graphData` prop，不自己读 store），
 * 节点只认 `class_name / class_alias / domain / attributes`，关系只认
 * `from_class / to_class / edge_alias | edge_name | name | relationship_key`（见该组件 `nodeId/nodeAlias/nodeDomainKey/relationId`）。
 * ⇒ **不需要重写渲染**，只要把画布草稿翻译成这个契约，右侧就能直接吃 cytoscape + fcose 那套成熟渲染。
 *
 * 这个文件只做"翻译"：不碰 Vue、不碰 DOM，因此可以被单测锁住（字段名写错会立刻红）。
 */
import { t } from '@/i18n'


/** 画布桶 → 图谱节点。`bucket.key` 是画布内部键（`ent_xxx` 等），塞进 `__canvas` 里往返用。 */
export function bucketToGraphNode(bucket = {}) {
  const newAttributes = Array.isArray(bucket.attributes) ? bucket.attributes : []
  const existingAttributes = Array.isArray(bucket.existingAttributes) ? bucket.existingAttributes : []
  return {
    // 图谱侧主键：优先用本体口径的 class_name（已落库对象必须是它，草稿可用画布键兜底）
    class_name: String(bucket.className || bucket.key || ''),
    class_alias: String(bucket.nameZh || bucket.className || bucket.key || ''),
    domain: String(bucket.domainKey || ''),
    // attrCount 由图谱按 `attributes.length` 显示 ⇒ 新老属性都要算进来（原来画布是分开数的）
    attributes: [...newAttributes, ...existingAttributes],
    __canvas: {
      bucketKey: String(bucket.key || ''),
      className: String(bucket.className || ''),
      existing: Boolean(bucket.existing),
      pending: Boolean(bucket.pending),
      newAttributeCount: newAttributes.length,
      existingAttributeCount: existingAttributes.length,
      /** 未定主键：画布上给的是「未定主键」角标，图谱侧可以用它做标记 */
      missingIdentity: !bucket.identity && !(bucket.existing && existingAttributes.length === 0),
    },
  }
}

/** 画布关系 → 图谱边。画布那边字段名不稳定（不同来源），这里做一次归一。 */
export function canvasRelationToGraphEdge(relation = {}) {
  const from = String(relation.from_class || relation.fromClass || relation.source || relation.sourceKey || '')
  const to = String(relation.to_class || relation.toClass || relation.target || relation.targetKey || '')
  if (!from || !to) return null
  return {
    relationship_key: String(relation.relationship_key || relation.relation_key || relation.key || `${from}__${to}__${relation.edge_alias || relation.label || ''}`),
    from_class: from,
    to_class: to,
    edge_alias: String(relation.edge_alias || relation.edgeAlias || relation.label || relation.name_zh || relation.predicate_zh || t('关联')),
    edge_name: String(relation.edge_name || relation.edgeName || relation.name_en || relation.predicate_en || ''),
  }
}

/**
 * 组装 `graphData`（就是 `WorkbenchOntologyGraph` 喂给 `WorkbenchRelationGraph` 的那一份）。
 * `domains` 传画布的业务域（`{ domain_key, name_zh }`）。
 */
export function buildDraftGraphData({ buckets = [], domains = [], relations = [] } = {}) {
  const classes = (buckets || []).map(bucketToGraphNode)
  const byGraphId = new Map(classes.map(node => [node.class_name, node]))
  const edges = (relations || [])
    .map(canvasRelationToGraphEdge)
    .filter(Boolean)
    // 两端都得在图里，否则 cytoscape 会静默丢边（不报错，但用户看不到关系）
    .filter(edge => byGraphId.has(edge.from_class) && byGraphId.has(edge.to_class))
  return {
    classes,
    relationships: edges,
    domains: (domains || []).map(domain => ({
      domain_key: String(domain.domainKey || domain.domain_key || ''),
      name_zh: String(domain.nameZh || domain.name_zh || domain.domainKey || ''),
      color: domain.color || '',
    })),
    constraints: [],
    layout: null,
    metadata: {},
    mapping_definitions: [],
  }
}

/** 图谱节点 id → 画布桶 key（拖拽落点、点击选中都要用它折回画布内部状态）。 */
export function bucketKeyOfGraphNode(graphData = {}, graphNodeId = '') {
  const id = String(graphNodeId || '')
  const node = (graphData.classes || []).find(item => String(item.class_name || '') === id)
  return String(node?.__canvas?.bucketKey || '')
}

/** 画布桶 key → 图谱节点 id（选中态回填给 `highlightedNodeId`）。 */
export function graphNodeIdOfBucket(graphData = {}, bucketKey = '') {
  const key = String(bucketKey || '')
  const node = (graphData.classes || []).find(item => String(item.__canvas?.bucketKey || '') === key)
  return String(node?.class_name || '')
}
