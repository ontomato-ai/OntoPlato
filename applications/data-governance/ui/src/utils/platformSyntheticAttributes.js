/**
 * 平台合成属性判定（唯一口径，与后端
 * `services/synthetic_row_identity.is_platform_synthetic_attribute` 对齐）。
 *
 * `__datagov_row_key` / `__datagov_join_*` 是平台保留的存储簿记列：没有业务含义，
 * 按 `with_row_key_column` 的契约「非业务属性，不参与业务字段映射」。建模侧历史上
 * 把它们写成了属性（如「平台行键」），于是发布检查会要求用户给它们补映射、对象属性列表
 * 里也能看到 —— 用户明确表示「不该让用户感知到里面的任何东西」（2026-10-12）。
 *
 * 判据只看确定性事实（来源字段名 / 属性键），不猜语义。
 */

const SYNTHETIC_ROW_KEY = 'datagov_row_key'
const SYNTHETIC_JOIN_PREFIX = 'datagov_join_'

function normalizeToken(value) {
  return String(value || '').trim().replace(/^_+/, '')
}

export function isSyntheticSourceFieldName(value) {
  const token = normalizeToken(value)
  return token === SYNTHETIC_ROW_KEY || token.startsWith(SYNTHETIC_JOIN_PREFIX)
}

export function isPlatformSyntheticAttribute(attribute = {}) {
  const attr = attribute && typeof attribute === 'object' ? attribute : {}
  const refs = attr.source_field_refs
  const items = Array.isArray(refs)
    ? refs
    : (refs && typeof refs === 'object' ? (Array.isArray(refs.fields) ? refs.fields : [refs]) : [])
  const names = []
  for (const item of items) {
    const name = item && typeof item === 'object'
      ? (item.field_name || item.name || item.field || '')
      : item
    if (String(name || '').trim()) names.push(String(name).trim())
  }
  if (names.length) return names.every(isSyntheticSourceFieldName)
  return [attr.attr_key, attr.name_en, attr.name].some(isSyntheticSourceFieldName)
}
