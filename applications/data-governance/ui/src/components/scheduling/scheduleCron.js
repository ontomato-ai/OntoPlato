/** 友好定时模型与 5 段 Cron 表达式的双向转换。 */
import { t } from '@/i18n'


export const WEEKDAY_LABELS = [t('周一'), t('周二'), t('周三'), t('周四'), t('周五'), t('周六'), t('周日')]

export const SCHEDULE_TIMEZONE_OPTIONS = [
  { label: t('Asia/Shanghai（北京时间）'), value: 'Asia/Shanghai' },
  { label: 'UTC', value: 'UTC' },
  { label: 'Asia/Hong_Kong', value: 'Asia/Hong_Kong' },
  { label: 'Asia/Tokyo', value: 'Asia/Tokyo' },
  { label: 'Europe/London', value: 'Europe/London' },
  { label: 'America/New_York', value: 'America/New_York' },
]

/** 常用频率（秒），用于友好下拉；未命中的自定义值会动态追加。 */
export const FREQUENCY_OPTIONS = [
  { label: t('每 10 秒'), value: 10 },
  { label: t('每 30 秒'), value: 30 },
  { label: t('每 1 分钟'), value: 60 },
  { label: t('每 5 分钟'), value: 300 },
  { label: t('每 15 分钟'), value: 900 },
  { label: t('每 30 分钟'), value: 1800 },
  { label: t('每 1 小时'), value: 3600 },
  { label: t('每 2 小时'), value: 7200 },
  { label: t('每 6 小时'), value: 21600 },
  { label: t('每 12 小时'), value: 43200 },
  { label: t('每天'), value: 86400 },
]

export function frequencyOptionsWithCustom(seconds) {
  const value = Number(seconds || 0)
  if (!value) return FREQUENCY_OPTIONS
  const hit = FREQUENCY_OPTIONS.some(option => option.value === value)
  if (hit) return FREQUENCY_OPTIONS
  return [...FREQUENCY_OPTIONS, { label: t('每 {0}', [formatSeconds(value)]), value }].sort(
    (a, b) => a.value - b.value,
  )
}

export function formatSeconds(seconds) {
  const value = Math.max(0, Number(seconds || 0))
  if (value < 60) return t('{0} 秒', [value])
  if (value < 3600) return t('{0} 分钟', [Math.round(value / 60)])
  if (value < 86400) return t('{0} 小时', [Math.round(value / 3600)])
  return t('{0} 天', [Math.round(value / 86400)])
}

/** 前端星期下标（0=周一）转 Cron DOW（0=周日）。 */
function weekdayIndexToCronDow(index) {
  return Number(index) === 6 ? 0 : Number(index) + 1
}

/** Cron DOW 转前端星期下标（0=周一）。 */
function cronDowToWeekdayIndex(dow) {
  return Number(dow) === 0 ? 6 : Number(dow) - 1
}

export function emptyScheduleModel(timezone = 'Asia/Shanghai') {
  return {
    kind: 'interval',
    intervalSeconds: 3600,
    time: '02:00',
    weekdays: [],
    monthDay: 1,
    cron: '',
    timezone,
  }
}

/** 把 5 段 Cron 解析回友好模型；无法识别时保持原始 Cron。 */
export function cronToScheduleModel(cron, timezone = 'Asia/Shanghai', fallbackIntervalSeconds = 3600) {
  const parts = String(cron || '').trim().split(/\s+/)
  const model = emptyScheduleModel(timezone)
  if (parts.length !== 5) {
    model.intervalSeconds = Number(fallbackIntervalSeconds || 3600)
    return model
  }
  const [minute, hour, dom, month, dow] = parts
  const time = `${String(hour || '0').padStart(2, '0')}:${String(minute || '0').padStart(2, '0')}`
  const minuteIsNumber = /^\d+$/.test(minute)
  const hourIsNumber = /^\d+$/.test(hour)
  if (minuteIsNumber && hourIsNumber && dom === '*' && month === '*' && dow === '*') {
    return { ...model, kind: 'daily', time }
  }
  if (minuteIsNumber && hourIsNumber && dom === '*' && month === '*' && /^[\d,\-]+$/.test(dow)) {
    const indexes = []
    for (const item of String(dow).split(',')) {
      if (/^\d+$/.test(item)) {
        indexes.push(cronDowToWeekdayIndex(Number(item)))
        continue
      }
      const range = /^(\d+)-(\d+)$/.exec(item)
      if (range && Number(range[1]) <= Number(range[2])) {
        for (let day = Number(range[1]); day <= Number(range[2]); day += 1) {
          indexes.push(cronDowToWeekdayIndex(day))
        }
      }
    }
    if (indexes.length) {
      return { ...model, kind: 'weekly', time, weekdays: [...new Set(indexes)].sort((a, b) => a - b) }
    }
  }
  if (minuteIsNumber && hourIsNumber && /^\d+$/.test(dom) && month === '*' && dow === '*') {
    const monthDay = Number(dom)
    if (monthDay >= 1 && monthDay <= 28) {
      return { ...model, kind: 'monthly', time, monthDay }
    }
  }
  if (/^\*\/(\d+)$/.test(minute) && hour === '*' && dom === '*' && month === '*' && dow === '*') {
    return { ...model, kind: 'interval', intervalSeconds: Number(minute.slice(2)) * 60 }
  }
  if (minute === '0' && /^\*\/(\d+)$/.test(hour) && dom === '*' && month === '*' && dow === '*') {
    return { ...model, kind: 'interval', intervalSeconds: Number(hour.slice(2)) * 3600 }
  }
  return { ...model, kind: 'cron', cron: parts.join(' ') }
}

/** 把友好模型转成 5 段 Cron；interval 模式按每 N 秒/分/小时生成表达式。 */
export function scheduleModelToCron(model = {}) {
  const kind = String(model.kind || 'interval')
  if (kind === 'cron') return String(model.cron || '').trim()
  const [hour = '0', minute = '0'] = String(model.time || '00:00').split(':')
  if (kind === 'daily') return `${minute} ${hour} * * *`
  if (kind === 'weekly') {
    const days = [...(model.weekdays || [])].map(weekdayIndexToCronDow).sort((a, b) => a - b)
    return `${minute} ${hour} * * ${days.length ? days.join(',') : '1'}`
  }
  if (kind === 'monthly') {
    const monthDay = Math.min(Math.max(Number(model.monthDay || 1), 1), 28)
    return `${minute} ${hour} ${monthDay} * *`
  }
  const seconds = Math.max(Number(model.intervalSeconds || 3600), 10)
  if (seconds >= 3600 && seconds % 3600 === 0) return `0 */${seconds / 3600} * * *`
  if (seconds >= 60 && seconds % 60 === 0) return `*/${seconds / 60} * * * *`
  return `*/1 * * * *`
}

/** 友好模型的展示摘要。 */
export function scheduleSummary(model = {}) {
  const kind = String(model.kind || 'interval')
  const time = String(model.time || '02:00')
  if (kind === 'interval') return t('每 {0}', [formatSeconds(model.intervalSeconds || 3600)])
  if (kind === 'daily') return t('每天 {0}', [time])
  if (kind === 'weekly') {
    const labels = [...(model.weekdays || [])].sort((a, b) => a - b).map(index => WEEKDAY_LABELS[Number(index)]).filter(Boolean)
    return t('每周 {0} {1}', [labels.length ? labels.join('、') : t('（未选择）'), time])
  }
  if (kind === 'monthly') return t('每月 {0} 日 {1}', [Number(model.monthDay || 1), time])
  return String(model.cron || '')
}
