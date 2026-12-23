/**
 * 类型口径：把「库里声明的物理类型」规范成后端 governance 类型，并按后端的
 * "数值单向放宽表" 判断 direct 能不能成立。
 *
 * 为什么必须照抄后端：后端 `field_type_contract.py` 的 direct 判据是
 * `source==target` 或两者都在 {varchar,text} 或 `target ∈ NUMERIC_DIRECT[source]`。
 * 画布以前把所有 number 归成一家 → `bigint → int` 判成 ok → 生成 direct →
 * 后端判 direct_mapping_type_mismatch 且给不出确定性转换 → 规则不生成
 * （has_executable_rule=false，画布却显示绿色已映射）。568 的 8 条 bigint unsigned 就是这个。
 */
/** 物理类型去参数、去 unsigned 后的基础名（canvasRules.baseType 抽出本模块时漏带，运行时炸 baseType is not defined）。 */
function baseType(raw = '') {
  return String(raw || '')
    .toLowerCase()
    .replace(/\(.*?\)/g, '')
    .replace(/\s+unsigned$/, '')
    .trim()
}

const NUMERIC_DIRECT_TARGETS = {
  int: ['bigint', 'double', 'decimal'],
  bigint: ['double', 'decimal'],
  double: ['decimal'],
  decimal: ['double'],
}

/** 物理类型 → 治理类型（只收录本项目数据来源里真实会出现的那批别名）。 */
export function governanceTypeOf(rawType = '') {
  const raw = String(rawType || '')
    .toLowerCase()
    .replace(/\(.*?\)/g, '')
    .replace(/\s+/g, ' ')
    .trim()
  if (!raw) return ''
  if (/^big(big)?int/.test(raw) || raw === 'bigint unsigned' || raw === 'bigint') return /unsigned$/.test(raw) ? 'bigint' : (raw.startsWith('bigint') ? 'bigint' : 'int')
  if (/^(int|integer|mediumint|smallint|tinyint|serial|int4|int8)/.test(raw)) {
    if (/^int8/.test(raw)) return 'bigint'
    return 'int'
  }
  if (/^(decimal|numeric|double|float|real|money|number)/.test(raw)) return 'decimal'
  if (/^(timestamp|datetime)/.test(raw)) return 'timestamp'
  if (/^date$/.test(raw)) return 'date'
  if (/^(bool|boolean|bit)/.test(raw)) return 'boolean'
  if (/^(json|jsonb|object|array)/.test(raw)) return 'json'
  if (/^(varchar|nvarchar|char|string|text|longtext|mediumtext|clob|uuid|enum|set)/.test(raw)) return 'varchar'
  return baseType(raw)
}

/**
 * direct 是否成立（与后端同一张表）。`lossy` 仍按"能写但会丢精度"返回，
 * 只有 `ok` 才生成 direct；其余统一 type_cast（后端对 type_cast 全部放行）。
 */
export function directWriteCompatibility(sourceType = '', targetType = '') {
  const from = governanceTypeOf(sourceType)
  const to = governanceTypeOf(targetType)
  if (!from || !to) return 'ok'
  if (from === to) return 'ok'
  if (from === 'varchar' && to === 'varchar') return 'ok'
  if (from === 'json' && to === 'varchar') return 'ok'
  if (from === 'date' && to === 'timestamp') return 'lossy'
  if (from === 'timestamp' && to === 'date') return 'lossy'
  const allowed = NUMERIC_DIRECT_TARGETS[from] || []
  if (allowed.includes(to)) return 'lossy'
  return 'conflict'
}
