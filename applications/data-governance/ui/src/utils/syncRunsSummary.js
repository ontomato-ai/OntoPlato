/**
 * 「同步任务」胶囊的数据归一（2026-10-21）。
 *
 * 后端 `/v1/data-sync/runs` 现在有两类来源：
 * - ReleaseBatch 批次（一键同步里的「对象/关系数据」步骤才会创建）；
 * - ONN 一键同步运行（`onn_sync_runs`：本体结构 / ontomap / 术语 / 知识步骤只有它，
 *   结构阶段根本没有批次）。
 *
 * 用户 2026-10-21 反馈（三条，逐条落到本文件）：
 * 1. 结构同步跑了十几分钟，左栏却看不到任何「同步任务」胶囊（只数批次）；
 * 2. 左栏与插件「一键同步历史」对不上：
 *    - 单步 / 子项同步（`run_mode=single_step`）不该出现在胶囊里；
 *    - ONN「对象/关系数据」步骤创建的内嵌批次（name=「一键数据同步」）会再列一条，
 *      同一次同步显示两遍、进行中计数变 2；
 * 3. **失败不能一直挂在胶囊上**：历史失败属于「同步历史」的内容，不该让左栏长期常驻红色提示。
 *
 * 因此这里承担三件事：口径对齐（只保留 one_click + 排除内嵌批次）、统一计数
 * （从最终清单算）、**胶囊失败提示的时效规则**（只提示"最近一次就是失败"且发生在
 * 30 分钟内的连续失败；一旦有更新的成功/取消或已经过时，胶囊就不显示失败）。
 */
const BATCH_ACTIVE_STATUSES = ['running', 'queued', 'pending']
const FAILED_STATUSES = ['failed', 'partially_completed']
/** ONN「对象/关系数据」步骤内部创建的 ReleaseBatch 名称（与 data-sync 侧一致）。 */
const ONN_INTERNAL_BATCH_NAME = '一键数据同步'
/** 胶囊只提示 30 分钟内的"最新一次同步失败"；更早的失败留在同步历史里看。 */
const CAPSULE_FAILURE_WINDOW_MS = 30 * 60 * 1000

function isActiveStatus(status) {
  return BATCH_ACTIVE_STATUSES.includes(String(status || ''))
}

function isFailedStatus(status) {
  return FAILED_STATUSES.includes(String(status || ''))
}

function runTimestamp(run) {
  const raw = run?.completed_at
    || run?.updated_at
    || run?.started_at
    || run?.created_at
    || ''
  const parsed = Date.parse(raw)
  return Number.isFinite(parsed) ? parsed : 0
}

function isOnnInternalBatch(batch, onnItems) {
  if (String(batch?.name || '') !== ONN_INTERNAL_BATCH_NAME) return false
  const created = String(batch?.created_at || '')
  if (!created) return false
  return onnItems.some((run) => {
    const start = String(run?.started_at || run?.created_at || '')
    if (!start || created < start) return false
    const end = String(run?.completed_at || '')
    // 运行中的 run completed_at 为空：窗口到"现在"，其内创建的内嵌批次都要排除。
    if (end && created > end) return false
    const runNamespace = run?.namespace_id
    const batchNamespace = batch?.namespace_id
    return (
      runNamespace === null
      || runNamespace === undefined
      || batchNamespace === null
      || batchNamespace === undefined
      || Number(runNamespace) === Number(batchNamespace)
    )
  })
}

/**
 * 胶囊失败提示只覆盖「最近一次同步失败、且还没过时」的连续失败：
 * - 有进行中的运行 → 胶囊显示进行中，不叠加失败；
 * - 最近一次是成功/取消/部分完成之外的状态 → 失败属历史，不提示；
 * - 最近一次是失败但已超过 30 分钟 → 不再常驻提示；
 * - 否则统计从最新往前连续失败的条数（中间隔一次成功/取消就停）。
 */
export function computeCapsuleFailureCount(merged, now = Date.now()) {
  if (merged.some(run => isActiveStatus(run?.status))) return 0
  const sorted = [...merged].sort((a, b) => runTimestamp(b) - runTimestamp(a))
  const latest = sorted[0]
  if (!latest || !isFailedStatus(latest?.status)) return 0
  if (now - runTimestamp(latest) > CAPSULE_FAILURE_WINDOW_MS) return 0
  let count = 0
  for (const run of sorted) {
    if (!isFailedStatus(run?.status)) break
    count += 1
  }
  return count
}

export function normalizeSyncRunsSummary(rawSummary) {
  const summary = rawSummary && typeof rawSummary === 'object' ? rawSummary : {}
  const allBatches = Array.isArray(summary.items) ? summary.items : []
  const allOnnItems = Array.isArray(summary.onn_items) ? summary.onn_items : []
  const executionItems = Array.isArray(summary.execution_items) ? summary.execution_items : []
  // 只保留「一键同步」口径：与插件「一键同步历史」（run_mode=one_click）一致。
  const onnItems = allOnnItems.filter(
    item => !item?.run_mode || String(item.run_mode) === 'one_click',
  )
  // 内嵌批次的排除要用**全部 ONN 运行**（含 single_step）：单步运行也不在历史里，
  // 只把它的批次留在胶囊同样会造成"左栏有、历史没有"。
  const items = allBatches.filter(batch => !isOnnInternalBatch(batch, allOnnItems))
  const merged = [...onnItems, ...items, ...executionItems]
  return {
    items,
    onnItems,
    executionItems,
    /** 胶囊与弹框标题用的统一计数（批次 + ONN 一键同步）。 */
    activeCount: merged.filter(run => isActiveStatus(run?.status)).length,
    /** 历史视角的失败数：弹框清单/统计用，不受 30 分钟窗口限制。 */
    recentFailedCount: merged.filter(run => isFailedStatus(run?.status)).length,
    /** 胶囊是否显示失败提示：只提示"最近一次失败且 30 分钟内"的连续失败。 */
    capsuleFailedCount: computeCapsuleFailureCount(merged),
    unavailable: Boolean(summary.unavailable),
    unavailableReason: String(summary.unavailable_reason || ''),
  }
}

export {
  BATCH_ACTIVE_STATUSES,
  FAILED_STATUSES,
  ONN_INTERNAL_BATCH_NAME,
  CAPSULE_FAILURE_WINDOW_MS,
}
