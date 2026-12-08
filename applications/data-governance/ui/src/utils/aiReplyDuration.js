import { parseAppTimestamp } from './time.js'
import { t } from '@/i18n'


export function formatAiReplyDuration(value) {
  const durationMs = Number(value)
  if (!Number.isFinite(durationMs) || durationMs < 0) return ''
  if (durationMs < 1000) return t('< 1 秒')

  const totalSeconds = Math.max(1, Math.round(durationMs / 1000))
  const hours = Math.floor(totalSeconds / 3600)
  const minutes = Math.floor((totalSeconds % 3600) / 60)
  const seconds = totalSeconds % 60

  if (hours > 0) return t('{0} 小时{1}', [hours, minutes > 0 ? t(' {0} 分', [minutes]) : ''])
  if (minutes > 0) return t('{0} 分{1}', [minutes, seconds > 0 ? t(' {0} 秒', [seconds]) : ''])
  return t('{0} 秒', [seconds])
}

export function resolveAiReplyDuration({
  startedAt,
  completedAt,
  now = Date.now(),
  running = false,
} = {}) {
  const startedMs = parseAppTimestamp(startedAt, Number.NaN)
  if (!Number.isFinite(startedMs)) return null

  const completedMs = parseAppTimestamp(completedAt, Number.NaN)
  const completed = Number.isFinite(completedMs)
  if (!completed && !running) return null

  const endedMs = completed ? completedMs : Number(now)
  if (!Number.isFinite(endedMs) || endedMs < startedMs) return null

  const durationMs = endedMs - startedMs
  const formatted = formatAiReplyDuration(durationMs)
  if (!formatted) return null
  return {
    durationMs,
    completed,
    label: t('{0} {1}', [completed ? t('耗时') : t('已用时'), formatted]),
  }
}
