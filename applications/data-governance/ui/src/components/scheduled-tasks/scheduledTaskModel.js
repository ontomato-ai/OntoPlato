import { t } from '@/i18n'
const PLAN_STATUS = Object.freeze({
  enabled: { label: t('已启用'), tone: 'success' },
  paused: { label: t('已暂停'), tone: 'muted' },
  blocked: { label: t('已阻断'), tone: 'danger' },
  deleted: { label: t('已删除'), tone: 'muted' },
})

const RUN_STATUS = Object.freeze({
  scheduled: { label: t('待调度'), tone: 'default' },
  dispatching: { label: t('调度中'), tone: 'processing' },
  queued: { label: t('排队中'), tone: 'processing' },
  running: { label: t('执行中'), tone: 'processing' },
  retrying: { label: t('重试中'), tone: 'warning' },
  succeeded: { label: t('已完成'), tone: 'success' },
  failed: { label: t('失败'), tone: 'danger' },
  cancelled: { label: t('已取消'), tone: 'muted' },
  missed: { label: t('已错过'), tone: 'warning' },
  blocked: { label: t('已阻断'), tone: 'danger' },
  coalesced: { label: t('已合并'), tone: 'muted' },
  timed_out: { label: t('已超时'), tone: 'danger' },
})

const ACTIVE_RUN_STATUSES = new Set(['scheduled', 'dispatching', 'queued', 'running', 'retrying'])

const WEEKDAY_LABELS = [t('周一'), t('周二'), t('周三'), t('周四'), t('周五'), t('周六'), t('周日')]

export function planStatusMeta(status) {
  return PLAN_STATUS[String(status || '').toLowerCase()] || { label: status || t('未知'), tone: 'default' }
}

export function runStatusMeta(status) {
  return RUN_STATUS[String(status || '').toLowerCase()] || { label: status || t('未知'), tone: 'default' }
}

export function scheduleSummary(plan = {}) {
  if (plan.schedule_summary) return plan.schedule_summary
  const kind = plan.schedule_kind || plan.kind || 'daily'
  const start = plan.local_time || '--:--'
  const end = plan.window_end_time || plan.window_end || '--:--'
  const deadline = end <= start ? t('最晚次日 {0}', [end]) : t('最晚 {0}', [end])
  const prefix = {
    once: t('执行一次'),
    daily: t('每天'),
    weekdays: t('工作日'),
    weekly: t('每周 {0}', [(plan.weekdays || []).map(day => WEEKDAY_LABELS[Number(day)] || day).join('、')]),
    monthly: t('每月 {0} 日', [plan.month_day || '-']),
    cron: `Cron ${plan.cron_expression || ''}`.trim(),
  }[kind] || kind
  if (kind === 'once') return t('{0} {1}，{2} 开始', [prefix, plan.run_at || '', deadline]).replace(/\s+/g, ' ').trim()
  return t('{0} {1}，{2} 开始', [prefix, start, deadline])
}

export function planActionKeys(plan = {}) {
  const status = String(plan.status || '').toLowerCase()
  if (status === 'enabled') return ['run_now', 'pause', 'edit', 'history', 'delete']
  if (status === 'paused') return ['run_now', 'resume', 'edit', 'history', 'delete']
  if (status === 'blocked') return ['validate', 'edit', 'history', 'delete']
  return ['history']
}

export function runActionKeys(run = {}) {
  const status = String(run.status || '').toLowerCase()
  const actions = []
  if (['scheduled', 'dispatching', 'queued', 'running', 'retrying'].includes(status)) actions.push('cancel')
  if (['failed', 'missed', 'blocked', 'timed_out'].includes(status)) actions.push('retry')
  if (run.conversation_id || run.result_target) actions.push('result')
  return actions
}

export function runResultActionLabel(run = {}) {
  return ACTIVE_RUN_STATUSES.has(String(run.status || '').toLowerCase()) ? t('查看进度') : t('查看结果')
}

export function buildScheduledTaskQuery(projectId, params = {}) {
  const normalized = Number(projectId)
  if (!Number.isInteger(normalized) || normalized <= 0) throw new Error(t('定时任务需要有效项目'))
  return {
    projectId: normalized,
    params: { project_id: normalized, ...params },
  }
}

export function buildScheduledResultTarget(run = {}) {
  if (run.result_target) {
    return {
      name: run.result_target.route_name || 'project-workbench',
      params: run.result_target.params || run.result_target.route_params || { projectId: run.project_id },
      query: run.result_target.query || run.result_target.route_query || {},
    }
  }
  if (!run.project_id || !run.conversation_id) return null
  return {
    name: 'project-workbench',
    params: { projectId: Number(run.project_id) },
    query: { conversation_id: run.conversation_id },
  }
}

export function statusTagColor(tone) {
  return {
    success: 'green',
    processing: 'blue',
    warning: 'orange',
    danger: 'red',
    muted: 'default',
  }[tone] || 'default'
}

export const scheduledTaskWeekdayLabels = WEEKDAY_LABELS
