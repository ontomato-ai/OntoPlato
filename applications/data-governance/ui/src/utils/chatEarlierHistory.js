/** Shared decision for optional scroll-near-top loading of older chat history. */
export function earlierHistoryTopThreshold(clientHeight = 0) {
  const height = Number(clientHeight)
  if (!Number.isFinite(height) || height <= 0) return 120
  return Math.max(96, Math.min(180, height * 0.18))
}

/**
 * Keep auto-paging explicit and opt-in. Initialization, programmatic scrolling,
 * a read failure, an in-flight page, and concurrent polling guards all fail closed.
 */
export function shouldRequestEarlierHistory({
  enabled = false,
  armed = false,
  hasEarlierHistory = false,
  pending = false,
  loadingEarlier = false,
  historyLoading = false,
  loading = false,
  failed = false,
  positioning = false,
  scrollTop = 0,
  clientHeight = 0,
} = {}) {
  if (!enabled || !armed || !hasEarlierHistory || pending || loadingEarlier || historyLoading || loading || failed || positioning) return false
  const top = Number(scrollTop)
  if (!Number.isFinite(top) || top < 0) return false
  return top <= earlierHistoryTopThreshold(clientHeight)
}
