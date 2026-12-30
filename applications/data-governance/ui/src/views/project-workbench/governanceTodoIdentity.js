/**
 * 本体治理待办的「这份数据属于谁、是否已到位」判据。
 *
 * `governanceTodoSummary` 是模块级共享 ref，会跨项目/本体复用。它里面的
 * `stats.can_publish`、计数都是**上一个项目**残留值时，任何「据此自动触发的 UI」
 * （首个正式版本弹框、发布按钮可用性）都会误判。真机事故：从可发布项目切进一个
 * 有 5 条阻断的项目，新项目的治理待办请求还没回来，「发布第一个正式版本」弹框
 * 就被弹出来了（文案还写着「本体已通过发布检查」）。
 *
 * 判据只有一条：数据必须是**当前项目 + 当前本体**加载成功后写入的，且此刻不在加载中。
 *
 * 注意 `summary` 是**必传**参数：本模块刻意不默认读共享 ref（那样在单测里就没法喂
 * 假数据，也容易让调用点漏参数后「恒为 false」而悄无声息地把功能挡死——这正是
 * 首次实现时的真实缺陷）。共享 ref 的便利包装见 `governanceTodoState.js`。
 */

export function governanceTodosLoadedFor(
  projectId,
  ontologyId,
  summary,
) {
  const pid = Number(projectId || 0)
  const oid = Number(ontologyId || 0)
  if (!pid || !oid) return false
  if (!summary || summary.loading || !summary.loaded) return false
  return Number(summary.projectId || 0) === pid && Number(summary.ontologyId || 0) === oid
}

/**
 * 一条质量发现待办对应的全部留痕 id。
 *
 * 后端会把「同一数据来源 + 同一问题码 + 同一阻断级别」的多条发现聚成一条待办
 * （2026-09-17：用户要求同类多条合一、右侧栏展示明细列表），聚成一条时带
 * `finding_ids`。标记已处理/忽略必须覆盖整组，否则处理掉第一条后其余同类项
 * 会继续留在待办里造成"处理了还在"。
 */
export function governanceTodoFindingTargets(item, locator) {
  const ids = Array.isArray(item?.finding_ids) ? item.finding_ids : []
  const normalized = ids.map(value => String(value || '').trim()).filter(Boolean)
  if (normalized.length) return Array.from(new Set(normalized))
  const fallback = String(locator?.finding_id || '').trim()
  return fallback ? [fallback] : []
}