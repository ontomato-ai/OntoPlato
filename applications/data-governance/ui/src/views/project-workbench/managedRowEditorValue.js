import { t } from '@/i18n'
const TRUE_BOOLEAN_TEXT_VALUES = new Set(['1', 'true', 'yes', 'y', t('是'), t('真')])
const FALSE_BOOLEAN_TEXT_VALUES = new Set(['0', 'false', 'no', 'n', t('否'), t('假')])

function normalizeBooleanText(value) {
  return String(value ?? '').trim().toLowerCase()
}

export function normalizeManagedRowEditorValue(column = {}, value) {
  if (value === null || value === undefined) {
    if (column.kind === 'boolean') return false
    return column.kind === 'number' ? null : ''
  }
  if (column.kind === 'boolean' && typeof value !== 'boolean') {
    const normalized = normalizeBooleanText(value)
    if (TRUE_BOOLEAN_TEXT_VALUES.has(normalized)) return true
    if (FALSE_BOOLEAN_TEXT_VALUES.has(normalized)) return false
  }
  if (column.kind === 'json' && typeof value === 'object') return JSON.stringify(value)
  return value
}

export function shouldUseBooleanSwitch(value) {
  return typeof value === 'boolean'
}
