export const COLLAPSED_SOURCE_FIELD_LIMIT = 8
export const EXPANDED_SOURCE_FIELD_VIEWPORT_LIMIT = 18

export function visibleSourceFields(fields = [], { compact = false, expanded = false } = {}) {
  if (compact) return []
  const normalizedFields = Array.isArray(fields) ? fields : []
  return expanded
    ? normalizedFields
    : normalizedFields.slice(0, COLLAPSED_SOURCE_FIELD_LIMIT)
}

export function sourceFieldViewportRowCount(fieldCount = 0, { compact = false, expanded = false } = {}) {
  if (compact) return 0
  const normalizedCount = Math.max(0, Number(fieldCount) || 0)
  return Math.min(
    normalizedCount,
    expanded ? EXPANDED_SOURCE_FIELD_VIEWPORT_LIMIT : COLLAPSED_SOURCE_FIELD_LIMIT,
  )
}
