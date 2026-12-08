/**
 * AI 对话框底部用量统计条的纯函数格式化（可单测，别把口径埋进模板）。
 *
 * 口径来源：后端 `/ai/conversations/{id}/usage-stats`
 * （services/ai_runtime/conversation_usage.py）。
 */

/**
 * 紧凑 token 计数：>=1M 用 M，>=1K 用 K，其余原样。
 * 超过 100 的缩放值不再保留小数（1.2K 有意义，123.4K 的 .4 没意义）。
 */
export function formatCompactTokens(value) {
  const number = Number(value)
  if (!Number.isFinite(number) || number <= 0) return '0'
  if (number < 1000) return String(Math.round(number))
  if (number < 1_000_000) {
    const scaled = number / 1000
    return `${scaled >= 100 ? Math.round(scaled) : Math.round(scaled * 10) / 10}K`
  }
  const scaled = number / 1_000_000
  return `${scaled >= 100 ? Math.round(scaled) : Math.round(scaled * 10) / 10}M`
}

/** 首 token 等待时长：<1s 用 ms，<60s 用秒（一位小数），再长用 m/s。 */
export function formatWaitDuration(value) {
  // null / undefined / 空串表示"没有这次记录"，不能当成 0ms（0ms 会被读成"首 token 秒回"）。
  if (value === null || value === undefined || value === '') return '--'
  const ms = Number(value)
  if (!Number.isFinite(ms) || ms < 0) return '--'
  if (ms < 1000) return `${Math.round(ms)}ms`
  const seconds = ms / 1000
  if (seconds < 60) return `${Math.round(seconds * 10) / 10}s`
  const whole = Math.round(seconds)
  return `${Math.floor(whole / 60)}m${whole % 60}s`
}

/** 上下文占用百分比：极小但非零的值显示 "<0.1"，避免被四舍五入成 0%。 */
export function formatUsagePercent(value) {
  const number = Number(value)
  if (!Number.isFinite(number) || number <= 0) return '0'
  if (number < 0.1) return '<0.1'
  return String(Math.round(number * 10) / 10)
}

/**
 * 输出速度读数（tok/s，解码口径）。
 *
 * `null` / `undefined` 表示"这段时间没有可计算的样本"（缺 duration/ttft），
 * 显示 `--` 而不是 0——把"没测到"说成"每秒 0 个 token"是错的。
 */
export function formatTokensPerSecond(value) {
  if (value === null || value === undefined || value === '') return '--'
  const number = Number(value)
  if (!Number.isFinite(number) || number <= 0) return number === 0 ? '0' : '--'
  if (number < 10) return String(Math.round(number * 100) / 100)
  return String(Math.round(number * 10) / 10)
}

/**
 * 圆环 dash：把百分比换算成 SVG stroke-dasharray（与 DSH 的 ContextMeter 同款几何）。
 */
export function resolveRingDash(percent, circumference) {
  const normalized = Math.min(Math.max(Number(percent) || 0, 0), 100)
  return `${(circumference * normalized) / 100} ${circumference}`
}
