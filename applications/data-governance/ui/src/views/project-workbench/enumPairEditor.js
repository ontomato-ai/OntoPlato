export const enumOutputOptions = [
  { value: 'legacy', label: '按原规则校验', hint: '继续使用系统的原有校验规则。已有映射可保持此选项。' },
  { value: 'code', label: '写入标准码', hint: '例如将源编码 05 转为标准码 D。结果会写入目标属性，可用于筛选和关联。' },
  { value: 'label', label: '写入业务名称', hint: '例如将源编码 20 转为「在运」。目标属性会存储名称。' },
]

const isEmpty = value => value == null || (typeof value === 'string' && !value.trim())

export function validateEnumPairs(rows) {
  const seen = new Set()
  return rows.flatMap(({ from, to, line }, index) => {
    const issues = []
    const add = code => issues.push({ line: line ?? index + 1, code })
    if (isEmpty(from)) add('empty_source')
    else if (seen.has(from)) add('duplicate')
    else seen.add(from)
    if (isEmpty(to)) add('empty_target')
    return issues
  })
}

// Excel 的 TSV 会用双引号包裹含制表符、换行或引号的单元格。
export function parseEnumPairs(text, parseSource = value => value) {
  const rows = []
  const issues = []
  const source = String(text ?? '')
  let line = 1
  let start = 1
  let columns = []
  let cell = ''
  let quoted = false
  const finishRow = () => {
    columns.push(cell)
    if (columns.length === 1) {
      const separator = cell.indexOf('=')
      if (separator >= 0) columns = [cell.slice(0, separator), cell.slice(separator + 1)]
    }
    if (columns.length === 2) rows.push({ from: parseSource(columns[0]), to: columns[1], line: start })
    else if (columns.length > 1 || cell.trim()) issues.push({ line: start, code: 'columns' })
    columns = []
    cell = ''
  }
  for (let i = 0; i < source.length; i += 1) {
    const char = source[i]
    const next = source[i + 1]
    if (char === '"' && quoted) {
      if (next === '"') { cell += '"'; i += 1 }
      else if (next === undefined || /[\t\r\n]/.test(next)) quoted = false
      else cell += char
    } else if (char === '"' && !cell && (columns.length || source.indexOf('\t', i) >= 0)) {
      quoted = true
    } else if (char === '\r' || char === '\n') {
      const newline = char === '\r' && next === '\n' ? '\r\n' : char
      if (newline.length === 2) i += 1
      line += 1
      if (quoted) cell += newline
      else { finishRow(); start = line }
    } else if (char === '\t' && !quoted) {
      columns.push(cell)
      cell = ''
    } else {
      cell += char
    }
  }
  if (quoted) issues.push({ line: start, code: 'unclosed_quote' })
  else finishRow()
  issues.push(...validateEnumPairs(rows))
  issues.sort((a, b) => a.line - b.line)
  return { rows, issues }
}

export function mergeEnumPairs(existing, incoming, overwrite) {
  const result = [...existing]
  const indices = new Map(existing.map((row, index) => [row.from, index]))
  for (const row of incoming) {
    if (!indices.has(row.from)) {
      indices.set(row.from, result.length)
      result.push(row)
    } else if (overwrite) {
      const index = indices.get(row.from)
      result[index] = { ...result[index], to: row.to }
    }
  }
  return result
}

export function enumPairsFromMapping(mapping) {
  if (!mapping || typeof mapping !== 'object' || Array.isArray(mapping)) return []
  return Object.entries(mapping).map(([from, to]) => ({ from, to }))
}

export function serializeEnumMappings(rows) {
  return Object.fromEntries(rows.map(({ from, to }) => [from, to]))
}

export function enumPairsFromDictionary(dictionary) {
  return (dictionary?.items || []).map(({ value, label, ...metadata }) => ({
    from: value, to: label, metadata,
  }))
}

export function serializeEnumDictionary(rows, completeness) {
  if (!rows.length) return null
  return {
    completeness,
    items: rows.map(({ from, to, metadata }) => ({ ...metadata, value: from, label: to })),
  }
}

export function enumScalarType(value) {
  if (typeof value === 'number') return 'number'
  if (typeof value === 'boolean') return 'boolean'
  if (typeof value === 'string' || value === undefined) return 'text'
  return 'legacy'
}

export function parseEnumScalar(value, type) {
  if (type === 'text') return String(value ?? '')
  if (type === 'number' || type === 'integer') {
    if (!String(value ?? '').trim()) return undefined
    const parsed = Number(value)
    return (type === 'integer' ? Number.isSafeInteger(parsed) : Number.isFinite(parsed)) ? parsed : undefined
  }
  if (type === 'boolean') return value === true || value === 'true' ? true : value === false || value === 'false' ? false : undefined
  return undefined
}
