/**
 * M3 自带（系统）命名空间的判定 —— 与后端 `app/targets/m3/builtin_namespaces.py` 同一个口径。
 *
 * 为什么需要：M3 服务器根命名空间里带一批系统命名空间（真实服务器实测：matrix、memory、
 * my_namespace_sys、my_namespace_sys_log），它们承载 M3 自身的元数据/记忆/系统日志。
 * 把它们导进本平台，用户就会对着系统数据建模、发布，甚至「清空数据 / 结构收敛」，
 * 很容易把 M3 基础设施数据写坏。
 *
 * 权威判据在**服务端**（候选列表已剔除、批量导入也会拒绝）；这里的导出只用于前端
 * 防御性过滤与提示文案，不单独承担安全职责。
 */

export const M3_BUILTIN_NAMESPACE_NAMES = Object.freeze([
  'matrix',
  'memory',
  'my_namespace_sys',
  'my_namespace_sys_log',
])

/** 系统命名空间前缀族：`<prefix>` 或 `<prefix>_*` */
export const M3_BUILTIN_NAMESPACE_PREFIXES = Object.freeze(['my_namespace_sys'])

/** 归一化：去空白、去前导 `/`、小写（M3 返回的 name 形如 `/matrix`） */
export function normalizeM3NamespaceName(value) {
  return String(value || '')
    .trim()
    .replace(/^\/+/, '')
    .toLowerCase()
}

export function isM3BuiltinNamespace(name) {
  const normalized = normalizeM3NamespaceName(name)
  if (!normalized) return false
  if (M3_BUILTIN_NAMESPACE_NAMES.includes(normalized)) return true
  return M3_BUILTIN_NAMESPACE_PREFIXES.some(
    (prefix) => normalized === prefix || normalized.startsWith(`${prefix}_`),
  )
}

/**
 * 过滤候选列表里的系统命名空间。
 * @param {Array<{name?: string}>} candidates
 * @returns {{ kept: Array, filteredNames: string[] }}
 */
export function rejectM3BuiltinNamespaceCandidates(candidates) {
  const kept = []
  const filtered = new Set()
  for (const item of Array.isArray(candidates) ? candidates : []) {
    if (isM3BuiltinNamespace(item?.name)) {
      filtered.add(normalizeM3NamespaceName(item?.name))
      continue
    }
    kept.push(item)
  }
  return { kept, filteredNames: Array.from(filtered) }
}
