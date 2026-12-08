/**
 * 对象身份表达式（ID expression）的唯一构造点。
 *
 * 谁在用同一份 identity_rule：
 *   - 1:1 直映提案（后端 `services/direct_mapping_proposal.py::_build_identity_rule`）；
 *   - 本体建模的对象弹框 `ObjectModal.vue`（身份字段多选 / 扩展来源表）；
 *   - 手动建模工作台 `WorkbenchManualModelingWorkbench.vue`（对象身份规则编辑）。
 *
 * 写入层按 `source_key_fields` + `id_expression` 成对校验（缺一即拒：
 * 「对象缺少可复现的身份规则」），所以表达式必须由同一份实现生成，否则三个入口
 * 会写出互不兼容的规则。
 *
 * 形态与后端一致：单字段 `{前缀}:{表.字段}`；多字段 `{前缀}:hash_v1({表.字段},...)`。
 */
export function buildIdentityExpression(rule = {}, options = {}) {
  const primaryTable = String(rule?.primary_source_table || '').trim()
  const fields = (Array.isArray(rule?.source_key_fields) ? rule.source_key_fields : [])
    .map(field => String(field || '').trim())
    .filter(Boolean)
  const head = String(options.prefix || '').trim() || String(options.fallbackPrefix || 'Object').trim()
  const parts = fields.map(field => `{${primaryTable}.${field}}`)
  // 扩展来源表的本地键参与复合主键（与 ObjectModal 的旧行为一致）
  const mappings = Array.isArray(rule?.source_key_mappings) ? rule.source_key_mappings : []
  for (const mapping of mappings) {
    if (!mapping || typeof mapping !== 'object') continue
    const table = String(mapping.table_name || '').trim()
    if (!table || table.toLowerCase() === primaryTable.toLowerCase()) continue
    for (const field of (Array.isArray(mapping.source_key_fields) ? mapping.source_key_fields : [])) {
      const name = String(field || '').trim()
      if (name) parts.push(`{${table}.${name}}`)
    }
  }
  if (!parts.length || !primaryTable) return ''
  return parts.length === 1 ? `${head}:${parts[0]}` : `${head}:hash_v1(${parts.join(',')})`
}


/**
 * 从已有 `id_expression` 取前缀（`{namespace}_{Class}` / `Class`）；没有表达式时回落 `fallback`。
 * 用途：编辑已有对象时**沿用原前缀**，不允许弹框按 class_name 覆盖平台口径。
 */
export function identityExpressionPrefix(expression = "", fallback = "") {
  const text = String(expression || "").trim()
  if (text) {
    const head = text.split(":")[0].trim()
    if (head) return head
  }
  return String(fallback || "").trim()
}

/**
 * 用户改「对象英文名」时前缀该怎么变（纯函数，供 ObjectModal 与单测共用）：
 * - 规则还没前缀 → 直接用新名；
 * - 前缀就是旧名（历史对象）→ 整段换成新名；
 * - 前缀以 `_旧名` 结尾（`{namespace}_Class` 平台口径）→ 保留前面部分，只替换结尾；
 * - 前缀与旧名无关（自定义）→ 原样保留。
 */
export function renameIdentityPrefix(prefix = "", previousClassName = "", nextClassName = "") {
  const current = String(prefix || "").trim()
  const previous = String(previousClassName || "").trim()
  const next = String(nextClassName || "").trim()
  if (!next) return current
  if (!current) return next
  if (!previous) return current
  if (current.toLowerCase() === previous.toLowerCase()) return next
  if (current.toLowerCase().endsWith(`_${previous.toLowerCase()}`)) {
    return `${current.slice(0, current.length - previous.length)}${next}`
  }
  return current
}
