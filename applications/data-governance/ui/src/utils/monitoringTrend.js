/**
 * 监测中心趋势分桶的纯函数（可单测，别把分桶解析埋进图里）。
 *
 * 后端 `/ai-monitoring/trend` 按筛选窗口决定分桶粒度（口径见
 * `backend/services/ai_runtime/monitoring_query.py::_trend_bucket`，阶梯 1/5/15 分钟 → 小时 → 天）：
 *
 * - `granularity === 'minute'`：`date` 形如 `2026-10-01T13:05:00`（短窗口，桶宽看 `bucket_seconds`）；
 * - `granularity === 'hour'`：`date` 形如 `2026-10-01T13:00:00`；
 * - `granularity === 'day'`：`date` 形如 `2026-10-01`。
 *
 * 三种形状都要能画在同一条时间轴上，所以这里统一解析成 Date，并按粒度出标签。
 * **桶宽（秒）是标签的唯一依据**：1/5/15 分钟都叫 `minute`，靠 `bucketSeconds` 区分文案。
 */
import { t } from '@/i18n'


/** 把后端桶值解析成本地时间 Date；无法解析时返回 null。
 *
 * 契约（与后端 `monitoring_query._bucket_iso` 一致）：
 * - 带时间的桶是 **UTC 时刻**（通常显式带 `Z`；缺时区后缀时按 UTC 解释，不要再当本地时间）；
 * - 纯日期桶是"哪一天"的语义，按本地零点解析，不做时区换算。
 */
export function trendBucketDate(value) {
  const text = String(value ?? '').trim()
  if (!text) return null
  const hasTime = text.includes('T')
  if (!hasTime) {
    const dateOnly = new Date(`${text}T00:00:00`)
    return Number.isNaN(dateOnly.getTime()) ? null : dateOnly
  }
  const hasZone = /(Z|[+-]\d{2}:?\d{2})$/.test(text)
  const date = new Date(hasZone ? text : `${text}Z`)
  return Number.isNaN(date.getTime()) ? null : date
}

/** 由桶宽（秒）推出粒度名；后端没给 `bucket_seconds` 时用返回的 `granularity`。 */
export function granularityForBucketSeconds(bucketSeconds) {
  const seconds = Number(bucketSeconds)
  if (!Number.isFinite(seconds) || seconds <= 0) return 'day'
  if (seconds < 3600) return 'minute'
  if (seconds < 86_400) return 'hour'
  return 'day'
}

/** 桶宽的中文说明（给标题旁的"当前粒度"提示）。 */
export function bucketSizeLabel(bucketSeconds) {
  const seconds = Number(bucketSeconds)
  if (!Number.isFinite(seconds) || seconds <= 0) return ''
  if (seconds % 86_400 === 0) return t('按天')
  if (seconds % 3600 === 0) return t('每 {0} 小时', [seconds / 3600])
  const minutes = Math.round(seconds / 60)
  return t('每 {0} 分钟', [minutes])
}

/** 桶的横轴标签：按天 `MM-DD`、按小时 `MM-DD HH:00`、按分钟 `HH:mm`。 */
export function trendBucketLabel(value, granularity = 'day') {
  const date = trendBucketDate(value)
  if (!date) return ''
  const two = number => String(number).padStart(2, '0')
  const day = `${two(date.getMonth() + 1)}-${two(date.getDate())}`
  const kind = String(granularity)
  if (kind === 'minute') return `${two(date.getHours())}:${two(date.getMinutes())}`
  if (kind === 'hour') return `${day} ${two(date.getHours())}:00`
  return day
}

/** 桶的悬浮说明（完整到分钟，便于对时间）。 */
export function trendBucketTooltip(value, granularity = 'day') {
  const date = trendBucketDate(value)
  if (!date) return ''
  const two = number => String(number).padStart(2, '0')
  const stamp = `${date.getFullYear()}-${two(date.getMonth() + 1)}-${two(date.getDate())}`
  const kind = String(granularity)
  if (kind === 'minute') return `${stamp} ${two(date.getHours())}:${two(date.getMinutes())}`
  if (kind === 'hour') return `${stamp} ${two(date.getHours())}:00`
  return stamp
}
