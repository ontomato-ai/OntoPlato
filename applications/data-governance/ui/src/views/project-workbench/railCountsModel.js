/**
 * 左栏统计的纯逻辑（合并 / 缓存新鲜度 / 新接口响应映射）。
 *
 * 拆出来便于单测：改动计数口径或失败合并策略时，先在这里加一条断言，不依赖浏览器。
 */

/**
 * 合并两次统计结果：
 *   - 新值有效（数字或数字字符串）→ 用新值；
 *   - 新值缺失 / null（本次请求该接口失败，或后端未返回）→ 保留旧值；
 *   - 两边都没有 → null（徽章不显示，不显示假数）。
 * 目的：一次部分失败不能把已经显示正确的数字改小或清空。
 */
export function mergeRailCounts(previous = {}, incoming = {}) {
  const prev = previous && typeof previous === 'object' ? previous : {}
  const next = incoming && typeof incoming === 'object' ? incoming : {}
  const keys = new Set([...Object.keys(prev), ...Object.keys(next)])
  const merged = {}
  const usable = value => value !== null && value !== undefined && value !== ''
    && Number.isFinite(Number(value))
  for (const key of keys) {
    const nextValue = next[key]
    if (usable(nextValue)) {
      merged[key] = Number(nextValue)
      continue
    }
    const prevValue = prev[key]
    merged[key] = usable(prevValue) ? Number(prevValue) : null
  }
  return merged
}

/** 会话内按项目缓存是否还新鲜（用于决定要不要后台重新校准）。 */
export function isRailCountsFresh(cached, now = Date.now(), ttlMs = 5 * 60 * 1000) {
  if (!cached || !cached.loadedAt) return false
  const loadedAt = Number(cached.loadedAt)
  if (!Number.isFinite(loadedAt) || loadedAt <= 0) return false
  return Number(now) - loadedAt < Math.max(0, Number(ttlMs) || 0)
}

/** 后端合并计数（library/datasources/knowledge/analytics）→ 左栏面板键。 */
export function normalizeMenuCountsPayload(payload) {
  const counts = payload?.counts || payload?.data?.counts
  if (!counts || typeof counts !== 'object') return null
  const mapping = {
    'files.library': 'library',
    'ontology.data': 'datasources',
    'ontology.knowledge': 'knowledge',
    'ontology.analytics': 'analytics',
  }
  const result = {}
  for (const [railKey, apiKey] of Object.entries(mapping)) {
    const value = counts[apiKey]
    result[railKey] = Number.isFinite(Number(value)) && value !== null ? Number(value) : null
  }
  // 数据同步目标数由 data-sync 服务持有（前端无接口）：显式置空，避免沿用错误来源。
  result['data.sync'] = null
  return result
}
