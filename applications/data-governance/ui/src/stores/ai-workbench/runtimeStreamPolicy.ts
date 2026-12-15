const RETRYABLE_HTTP_STATUSES = new Set([408, 425, 429])

export function runtimeStreamHttpStatus(error: any): number | null {
  const status = Number(error?.status ?? error?.statusCode ?? error?.response?.status)
  return Number.isFinite(status) && status > 0 ? status : null
}

export function isRetriableRuntimeStreamError(error: any): boolean {
  if (String(error?.name || '') === 'AbortError') return false
  const status = runtimeStreamHttpStatus(error)
  if (status == null) return true
  return RETRYABLE_HTTP_STATUSES.has(status) || status >= 500
}

export function runtimeStreamReconnectDelayMs(failureCount: number): number {
  const exponent = Math.max(0, Math.min(Number(failureCount || 1) - 1, 4))
  return Math.min(400 * (2 ** exponent), 5000)
}
