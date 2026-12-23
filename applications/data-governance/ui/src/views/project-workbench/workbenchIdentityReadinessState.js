/**
 * 身份就绪（主键候选）**全量扫描结果**的会话级缓存（2026-10-11）。
 *
 * 为什么要缓存：`GET .../identity-readiness?scan=true` 会按已落库的**全部行**逐列
 * `count distinct`（本机 22k 行约 24s，且是**整个数据来源**一起扫），不可能在建数据来源树时
 * 为每个数据来源都跑一遍。所以建树只用 `scan=false`（只回传声明主键，轻量）：
 * 未扫描时徽标显示「N 表身份未扫描」；用户在「编辑表信息 → 身份就绪」里主动点过
 * 「扫描全量」后把结果写进这里，之后重建数据来源树（刷新资源）时徽标就显示真实的
 * `candidate_count` / `no_identity_count`。
 *
 * 刻意不做持久化：扫描是只读事实，刷新页面重新扫即可，避免与后端事实源漂移。
 */
const scanResults = new Map()

/** 记录某个数据来源的整份身份就绪扫描结果（scan=true 的 payload） */
export function setIdentityScanResult(datasourceId, payload) {
  const key = String(datasourceId || '')
  if (!key || !payload || typeof payload !== 'object') return
  scanResults.set(key, payload)
}

/** 取某个数据来源最近一次全量扫描结果（没扫过返回 null） */
export function getIdentityScanResult(datasourceId) {
  const key = String(datasourceId || '')
  return key ? scanResults.get(key) || null : null
}

/** 清掉某个数据来源的扫描缓存（数据重新解析后调用，避免用过期的唯一性事实） */
export function clearIdentityScanResult(datasourceId) {
  const key = String(datasourceId || '')
  if (key) scanResults.delete(key)
}

/**
 * 采用候选键后**同步缓存**：把该表标成"已声明主键"，并按表重算 summary。
 * 不这么做的后果：缓存里它还挂着 `candidate_single`，用户采用完再刷新，
 * 弹框与树徽标会把它又说成"有候选待采用"（与刚写下的声明自相矛盾）。
 */
export function markIdentityTableDeclared(datasourceId, tableName, columns = []) {
  const key = String(datasourceId || '')
  const wanted = String(tableName || '').trim().toLowerCase()
  if (!key || !wanted) return
  const payload = scanResults.get(key)
  if (!payload || !Array.isArray(payload.tables)) return
  const declared = (Array.isArray(columns) ? columns : []).map(String).filter(Boolean)
  const tables = payload.tables.map((item) => {
    if (String(item?.table_name || '').trim().toLowerCase() !== wanted) return item
    return {
      ...item,
      declared_primary_key: declared,
      candidates: [],
      conclusion: 'declared',
      decision_source: 'declared',
    }
  })
  const countBy = (conclusions) => tables.filter(item => conclusions.includes(String(item?.conclusion || ''))).length
  scanResults.set(key, {
    ...payload,
    tables,
    summary: {
      ...(payload.summary || {}),
      table_count: tables.length,
      declared_count: countBy(['declared']),
      candidate_count: countBy(['candidate_single', 'candidate_composite']),
      no_identity_count: countBy(['no_stable_identity']),
      empty_table_count: countBy(['empty_table']),
    },
  })
}
