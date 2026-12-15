/** 后台任务的开始时间与耗时格式化（顶栏任务浮框与各任务弹框共用）。 */
import { t } from '@/i18n'


function pad(value) {
  return String(value).padStart(2, '0')
}

/**
 * 后端 datetime.isoformat() 输出不带时区的 UTC 时间；浏览器按本地解析会把
 * 时刻整体偏移。无时区后缀时按 UTC 处理。
 */
function parseTaskTime(iso) {
  if (!iso) return NaN
  const text = String(iso)
  const normalized = /(Z|[+-]\d{2}:?\d{2})$/i.test(text) ? text : `${text}Z`
  return new Date(normalized).getTime()
}

export function formatTaskClock(iso) {
  if (!iso) return '-'
  const time = parseTaskTime(iso)
  if (Number.isNaN(time)) return '-'
  const date = new Date(time)
  return `${pad(date.getHours())}:${pad(date.getMinutes())}`
}

/**
 * 耗时：startIso 到 endIso；endIso 缺省表示任务仍在进行，用 now 实时计算。
 */
export function formatTaskDuration(startIso, endIso, now = Date.now()) {
  if (!startIso) return '-'
  const start = parseTaskTime(startIso)
  if (Number.isNaN(start)) return '-'
  const endMs = endIso ? parseTaskTime(endIso) : now
  if (Number.isNaN(endMs)) return '-'
  const total = Math.max(0, Math.floor((endMs - start) / 1000))
  const hours = Math.floor(total / 3600)
  const minutes = Math.floor((total % 3600) / 60)
  const seconds = total % 60
  if (hours) return t('{0}时{1}分', [hours, minutes])
  if (minutes) return t('{0}分{1}秒', [minutes, seconds])
  return t('{0}秒', [seconds])
}

/** 任务开始/结束时间点：进行中用 created_at 起算、当前时间截止；结束后用完成/更新时间截止。 */
export function taskDurationEndIso(item = {}, now = Date.now()) {
  const completedAt = item.completed_at || item.completedAt || null
  const updatedAt = item.updated_at || item.updatedAt || null
  if (completedAt) return completedAt
  // 终态（完成/失败/取消）用最后更新时间截止，避免显示成「一直跑到现在」
  const status = String(item.status || '')
  if (['completed', 'failed', 'cancelled'].includes(status)) return updatedAt || completedAt
  return null
}
