export const APP_TIME_ZONE = import.meta.env?.VITE_APP_TIME_ZONE || 'Asia/Shanghai'
const LEGACY_LOCAL_OFFSET = '+08:00'

export function parseAppTimestamp(value, fallback = Date.now()) {
  if (value === null || value === undefined || value === '') return fallback
  if (typeof value === 'number') return value
  const numeric = Number(value)
  if (Number.isFinite(numeric)) return numeric
  const raw = String(value).trim()
  const normalized = /^\d{4}-\d{2}-\d{2}$/.test(raw)
    ? `${raw}T00:00:00${LEGACY_LOCAL_OFFSET}`
    : /^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d{1,6})?)?$/.test(raw)
      ? `${raw.replace(' ', 'T')}${LEGACY_LOCAL_OFFSET}`
      : raw
  const parsed = Date.parse(normalized)
  return Number.isFinite(parsed) ? parsed : fallback
}

export function formatAppDateTime(value, options = {}) {
  const timestamp = parseAppTimestamp(value, NaN)
  if (!Number.isFinite(timestamp)) return '-'
  return new Date(timestamp).toLocaleString('zh-CN', {
    hour12: false,
    timeZone: APP_TIME_ZONE,
    ...options,
  })
}
