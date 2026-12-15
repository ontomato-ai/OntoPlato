const terminalTypes = new Set(['task_completed', 'task_failed', 'task_cancelled'])

export function createNotificationArrivalTracker() {
  let initialized = false
  let baselineId = 0
  const seen = new Map()

  return function collect(items, { realtime = false } = {}) {
    const establishBaseline = !initialized && !realtime
    const arrivals = []
    for (const item of items) {
      if (!item.id) continue
      const id = String(item.id)
      const terminal = terminalTypes.has(item.type)
      const previous = seen.get(id)
      const numericId = Number(id)
      // 首次列表只建立基线。记住已收过的 ID，也允许后台任务用同一个 ID 报告完成。
      if (establishBaseline && Number.isSafeInteger(numericId)) baselineId = Math.max(baselineId, numericId)
      seen.set(id, terminal || previous === true)
      const isNew = previous === undefined && (realtime || numericId > baselineId)
      if (!establishBaseline && !item.is_read && (isNew || (terminal && previous === false))) {
        arrivals.push(item)
      }
    }
    if (establishBaseline) initialized = true
    return arrivals
  }
}

export function allowsNotificationBanner(preferences, now = new Date()) {
  if (preferences?.enabled === false) return false
  if (!preferences?.quiet_hours_enabled || !preferences.quiet_hours_start || !preferences.quiet_hours_end) return true
  const time = now.toTimeString().slice(0, 5)
  const start = preferences.quiet_hours_start.slice(0, 5)
  const end = preferences.quiet_hours_end.slice(0, 5)
  const quiet = start <= end ? time >= start && time <= end : time >= start || time <= end
  return !quiet
}
