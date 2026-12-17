export const DEFAULT_API_SOURCE_ROW_LIMIT = 500
export const MAX_API_SOURCE_ROW_LIMIT = 10000

export function parseApiSourceRowLimit(value) {
  if (typeof value === 'string' && /^\d+$/.test(value.trim())) value = Number(value.trim())
  return Number.isInteger(value) && value >= 1 && value <= MAX_API_SOURCE_ROW_LIMIT ? value : null
}

export function apiSourceRunBody(rowLimit) {
  if (rowLimit == null) return undefined
  const limit = parseApiSourceRowLimit(rowLimit)
  if (limit == null) throw new RangeError(`读取行数上限须为 1–${MAX_API_SOURCE_ROW_LIMIT} 的整数`)
  return { row_limit: limit }
}
