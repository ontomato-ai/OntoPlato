import { isSyncActive } from './syncProgress.js'
import { parseAppTimestamp } from './time.js'

const timestamp = value => parseAppTimestamp(value, null)

export function syncTiming(run, now, estimate = null) {
  const start = timestamp(run?.started_at)
  const active = isSyncActive(run)
  const end = active ? now : timestamp(run?.completed_at || run?.finished_at || run?.ended_at)
  const elapsed = start === null || end === null || end < start ? null : Math.floor((end - start) / 1000)
  return {
    elapsed,
    total: active ? null : elapsed,
    remaining: active && elapsed !== null ? estimate : null,
    estimatedTotal: active && elapsed !== null && estimate !== null ? elapsed + estimate : null,
  }
}

export function estimateSyncRemaining(previous, latest, now) {
  if (!previous || !latest || previous.total !== latest.total) return null
  const interval = latest.at - previous.at
  const synced = latest.synced - previous.synced
  const age = Math.max(0, now - latest.at)
  if (interval < 3000 || synced <= 0 || age > 15000 || latest.synced >= latest.total) return null
  const remainingMs = (latest.total - latest.synced) * interval / synced - age
  return remainingMs > 0 ? Math.ceil(remainingMs / 1000) : null
}

export function formatSyncDuration(seconds) {
  if (seconds === null) return '—'
  const hours = Math.floor(seconds / 3600)
  const minutes = Math.floor(seconds % 3600 / 60)
  return `${hours ? `${hours} 小时 ` : ''}${hours || minutes ? `${minutes} 分 ` : ''}${seconds % 60} 秒`
}
