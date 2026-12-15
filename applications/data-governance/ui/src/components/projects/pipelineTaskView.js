/**
 * 后台任务弹框的列表模型（纯函数，便于单测）。
 *
 * 背景（2026-09-30 用户拍板）：弹框原来分「文件接入 / 待确认」两个 TAB，但其中
 * `file_onboarding_jobs.status='awaiting_decision'` 这条分支**全仓没有任何写入点**
 * （常量只在 file_onboarding.py 声明、生产库 138 个 job 状态只有 cancelled/completed/failed），
 * （`human_review_tasks.review_type='file_import_admission'` + pending + blocking）。
 * 因此合并成一个列表：待确认准入排在前，文件接入任务排在后，不再需要 TAB 栏。
 */

// 仍在推进的文件接入任务状态（不再包含 awaiting_decision —— 该 job 状态不会产生）
export const ACTIVE_ONBOARDING_STATUSES = new Set(['queued', 'running', 'paused'])

function createdTime(item = {}) {
  const raw = item.created_at || item.createdAt || item.started_at || item.startedAt || ''
  const parsed = Date.parse(raw)
  return Number.isNaN(parsed) ? 0 : parsed
}

/**
 * 合并出弹框要展示的行 + 徽标计数。
 *
 * 2026-10-15（S6）：文件行准入待确认机器已退役（合格行照常入库、问题行自动排除 + 如实报告），
 * 这类「待确认」行不再存在——弹框只剩文件接入任务一种。
 *
 * - 没有 `job_id` 的任务一律丢弃（脏数据防御）；
 * - 按创建时间倒序，最多取 `limit` 条。
 */
export function buildPipelineTaskRows({ onboardingItems = [], limit = 8 } = {}) {
  const validJobs = (Array.isArray(onboardingItems) ? onboardingItems : [])
    .filter(item => item && item.job_id)
    .slice()
    .sort((a, b) => createdTime(b) - createdTime(a))

  const jobs = validJobs.slice(0, limit).map(item => ({ ...item, kind: 'onboarding' }))

  // 计数用全量（徽标不该被展示上限截断），展示用切片
  const activeCount = validJobs.filter(item => ACTIVE_ONBOARDING_STATUSES.has(String(item.status || ''))).length
  return {
    rows: jobs,
    jobRows: jobs,
    activeCount,
    totalCount: validJobs.length,
  }
}

/** 触发按钮/徽标文案用的提示（纯函数，避免在模板里写判断）。 */
export function pipelineTaskTriggerSummary({ activeCount = 0 } = {}) {
  if (activeCount > 0) return { tone: 'active', activeCount }
  return { tone: 'idle', activeCount: 0 }
}
