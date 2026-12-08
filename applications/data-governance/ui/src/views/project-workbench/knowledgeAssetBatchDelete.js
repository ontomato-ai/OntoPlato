/**
 * 知识资产批量删除：把资源树的勾选 key 解析成各资产类型的真实 id，并按类型调用删除接口。
 *
 * 背景：知识资产树的节点 key 形如 ``knowledge-objects-123``（分类 key + 记录 id），
 * 分类节点本身是 ``knowledge-objects``。以前的批量删除直接 ``Number(key)``，
 * 全部得到 NaN 被过滤掉，于是接口收到空列表、却仍回「批量删除完成」——用户看到
 * 「删除成功但刷新还在」。
 */

// 树里的分类 key → 素材类型（与 workbenchResourceBuilders.buildKnowledgeWorkbenchTree 的
// group.key / group.assetType 对应）
const KNOWLEDGE_ASSET_TYPE_BY_TREE_GROUP = {
  objects: 'object',
  terms: 'term',
  rules: 'rule',
  relations: 'relation',
  flows: 'flow',
}

// 只接受「分类-数字 id」形态；带标题兜底（item.id 缺失时 key 尾段是标题）的节点不可删
const KNOWLEDGE_ASSET_KEY_RE = /^knowledge-(objects|terms|rules|relations|flows)-(\d+)$/

export function parseKnowledgeAssetKeys(keys = []) {
  const byType = { object: [], term: [], rule: [], relation: [], flow: [] }
  for (const rawKey of keys || []) {
    const match = KNOWLEDGE_ASSET_KEY_RE.exec(String(rawKey || '').trim())
    if (!match) continue
    const assetType = KNOWLEDGE_ASSET_TYPE_BY_TREE_GROUP[match[1]]
    const id = Number(match[2])
    if (!assetType || !Number.isFinite(id) || id <= 0) continue
    byType[assetType].push(id)
  }
  for (const assetType of Object.keys(byType)) {
    byType[assetType] = Array.from(new Set(byType[assetType]))
  }
  return byType
}

/**
 * 按类型删除知识资产。对象走批量接口，其余类型没有批量接口，逐个删除。
 * 返回真实删除数量与失败数量，供调用方给出如实反馈（不再无条件报成功）。
 */
export async function deleteKnowledgeAssets(api, projectId, keys = []) {
  const byType = parseKnowledgeAssetKeys(keys)
  const result = { deleted: 0, failed: 0, byType }

  const batchObjectIds = byType.object
  if (batchObjectIds.length) {
    try {
      const response = await api.knowledge.batchDeleteKnowledgeObjects(projectId, batchObjectIds)
      const payload = response?.data || response || {}
      const deleted = Number(payload.deleted)
      result.deleted += Number.isFinite(deleted) ? deleted : batchObjectIds.length
    } catch {
      result.failed += batchObjectIds.length
    }
  }

  const singleDeleters = [
    ...byType.term.map(id => () => api.knowledge.deleteTerm(projectId, id)),
    ...byType.rule.map(id => () => api.knowledge.deleteRule(projectId, id)),
    ...byType.relation.map(id => () => api.knowledge.deleteRelation(projectId, id)),
    ...byType.flow.map(id => () => api.knowledge.deleteFlow(projectId, id)),
  ]
  if (singleDeleters.length) {
    const settled = await Promise.allSettled(singleDeleters.map(run => run()))
    for (const item of settled) {
      if (item.status === 'fulfilled') result.deleted += 1
      else result.failed += 1
    }
  }

  return result
}
