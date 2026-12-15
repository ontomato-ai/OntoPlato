import { getIntlLocale, t } from '@/i18n'
export const APP_TIME_ZONE = import.meta.env?.VITE_APP_TIME_ZONE || 'Asia/Shanghai'
const LEGACY_LOCAL_OFFSET = '+08:00'

function normalizeTimestampString(value) {
  const raw = String(value).trim()
  if (/^\d{4}-\d{2}-\d{2}$/.test(raw)) return `${raw}T00:00:00${LEGACY_LOCAL_OFFSET}`
  if (/^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d{1,6})?)?$/.test(raw)) {
    return `${raw.replace(' ', 'T')}${LEGACY_LOCAL_OFFSET}`
  }
  return raw
}

export function parseAppTimestamp(value, fallback = Date.now()) {
  if (value === null || value === undefined || value === '') return fallback
  if (typeof value === 'number') return value
  const numeric = Number(value)
  if (Number.isFinite(numeric)) return numeric
  // 历史 API 的无偏移字符串表示北京时间墙上时间；带 Z/偏移的新字段表示绝对瞬时点。
  const parsed = Date.parse(normalizeTimestampString(value))
  return Number.isFinite(parsed) ? parsed : fallback
}

export function formatAppTime(value, options = {}) {
  const timestamp = parseAppTimestamp(value, NaN)
  if (!Number.isFinite(timestamp)) return ''
  return new Date(timestamp).toLocaleTimeString(getIntlLocale(), {
    hour: '2-digit',
    minute: '2-digit',
    timeZone: APP_TIME_ZONE,
    ...options,
  })
}

export function formatAppDateTime(value, options = {}) {
  const timestamp = parseAppTimestamp(value, NaN)
  if (!Number.isFinite(timestamp)) return ''
  return new Date(timestamp).toLocaleString(getIntlLocale(), {
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    timeZone: APP_TIME_ZONE,
    ...options,
  })
}

export function formatAppDate(value, options = {}) {
  const timestamp = parseAppTimestamp(value, NaN)
  if (!Number.isFinite(timestamp)) return ''
  return new Date(timestamp).toLocaleDateString(getIntlLocale(), {
    month: 'short',
    day: 'numeric',
    timeZone: APP_TIME_ZONE,
    ...options,
  })
}

function getAppTimeZoneYear(timestamp) {
  const yearPart = new Intl.DateTimeFormat(getIntlLocale(), {
    year: 'numeric',
    timeZone: APP_TIME_ZONE,
  }).formatToParts(new Date(timestamp)).find(part => part.type === 'year')
  return Number(yearPart?.value)
}

export function formatRelativeAppTime(value, now = Date.now()) {
  const timestamp = parseAppTimestamp(value, NaN)
  if (!Number.isFinite(timestamp)) return ''

  const nowTimestamp = parseAppTimestamp(now, Date.now())
  const elapsed = Math.max(0, nowTimestamp - timestamp)
  const minute = 60 * 1000
  const hour = 60 * minute
  const day = 24 * hour

  if (elapsed < minute) return t('刚刚')
  if (elapsed < hour) return t('{0}分钟前', [Math.floor(elapsed / minute)])
  if (elapsed < day) return t('{0}小时前', [Math.floor(elapsed / hour)])
  if (elapsed < 7 * day) return t('{0}天前', [Math.floor(elapsed / day)])

  const sameYear = getAppTimeZoneYear(timestamp) === getAppTimeZoneYear(nowTimestamp)
  return new Date(timestamp).toLocaleDateString(getIntlLocale(), {
    ...(sameYear ? {} : { year: 'numeric' }),
    month: 'short',
    day: 'numeric',
    timeZone: APP_TIME_ZONE,
  })
}
