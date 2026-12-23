import { inlineLookupMapping, tableLookupIssue, tableLookupOf } from './tableLookup.js'

export const COMPOUND_MIN_STEPS = 2
export const COMPOUND_MAX_STEPS = 8

export const compoundStepOptions = [
  ['clean', '清洗文本'], ['null_normalize', '空值规范化'], ['json_extract', 'JSON 取值'],
  ['regex_extract', '正则提取'], ['split', '按分隔符取一段'], ['enum_map', '枚举映射'],
  ['lookup_map', '查表映射'], ['type_cast', '类型转换'], ['date_format', '规范日期'],
  ['classify', '条件分类'], ['expression', '算术表达式'],
].map(([value, label]) => ({ value, label }))

const stepTypes = new Set(compoundStepOptions.map(({ value }) => value))
export const compoundStepLabel = type => type === 'llm_structuring' ? 'AI 文本抽取' : ([...compoundStepOptions, ...rowStepOptions].find(({ value }) => value === type)?.label || type)
const clone = value => JSON.parse(JSON.stringify(value))

export function newCompoundStep(type = 'clean') {
  return { type, params: ({
    clean: { trim: true, preserve_non_text: true },
    type_cast: { target_type: 'string' },
    split: { separator: ',', index: 0 },
    classify: { value_type: 'decimal', cases: [], on_null: 'null', on_unmatched: 'null' },
  })[type] || {} }
}

const tableLookupKeys = ['datasource_id', 'table', 'match_field', 'match_fields', 'return_field', 'table_ref', 'schema_name']
const isTableLookupStep = params => tableLookupKeys.some(key => Object.hasOwn(params, key))

const rowModes = new Set(['merge', 'concat', 'coalesce'])
export const rowStepOptions = [
  { value: 'concat', label: '字段拼接' }, { value: 'coalesce', label: '兜底取值' },
  { value: 'date_diff', label: '日期差' },
  { value: 'lookup_map', label: '复合键查表' },
]
const isRowStep = (type, params) => type === 'lookup_map' ? Array.isArray(params?.fields)
  : rowStepOptions.some(option => option.value === type)
const sameRow = ([first, ...others]) => first?.datasourceId > 0 && Boolean(first.tableName)
  && others.every(source => source.datasourceId === first.datasourceId && source.tableName === first.tableName && source.fieldName)
  && new Set([first, ...others].map(source => source.fieldName)).size === others.length + 1
const rowFields = sources => sources.map(({ tableName, fieldName }) => ({ table_name: tableName, field_name: fieldName }))

export const compoundStepHints = {
  clean: '整理文本中的空格，或将空字符串视为空值。',
  null_normalize: '把 NULL、- 等占位文本统一当作空值。',
  json_extract: '从结构化内容取一个字段，例如从 JSON 订单取订单号。',
  regex_extract: '按文本格式取出一部分，例如从 ID-123 提取 123。',
  split: '按分隔符截取一段，例如从 A/B 取出 B。',
  lookup_map: '用当前值查找另一列，例如用产品编码查产品名称。',
  type_cast: '改变值的存储格式，例如将文本「12」转成可计算的数字。',
  date_format: '把不同写法的日期统一为同一种格式。',
  classify: '按相等或区间条件给值分组，例如用时超过 30 分钟归为超时。',
  expression: '对上一步的数值做计算，例如将分换算为元。',
  concat: '把所选字段按顺序拼成一个值。',
}

export const dateDiffUnits = [
  { value: 'seconds', label: '秒' }, { value: 'minutes', label: '分钟' },
  { value: 'hours', label: '小时' }, { value: 'days', label: '天（24 小时）' },
]

export function createRowStep(type, sources, separator = '') {
  const fields = rowFields(sources)
  if (type === 'date_diff') {
    return { type, params: { fields, unit: 'minutes', timezone: '', on_null: 'null', on_invalid: 'fail' } }
  }
  return { type, params: { fields, ...(type === 'concat' ? { separator } : {}) } }
}

export function canEditCompound(rule) {
  const mode = rule?.mode
  const sources = rule?.sources || []
  if (rule?.targets?.length !== 1) return false
  if (sources.length > 1) return sameRow(sources) && (rowModes.has(mode) || mode === 'compound')
  return sources.length === 1
    && (mode === 'direct' || mode === 'compound' || stepTypes.has(mode) && mode !== 'split'
      || mode === 'llm_structuring' && Boolean(rule.params?.extractionProfile))
}

export function createCompoundSteps(rule = {}, targetType = '') {
  if (rule.mode === 'compound') return clone(rule.params?.steps || [])
  if (rowModes.has(rule.mode) && rule.sources?.length > 1) {
    return [createRowStep(rule.mode === 'merge' ? 'concat' : rule.mode, rule.sources, rule.params?.separator || '')]
  }
  if (rule.mode === 'llm_structuring' && rule.params?.extractionProfile) return [{ type: 'llm_structuring', params: {} }]
  if (!stepTypes.has(rule.mode) || rule.mode === 'split') return []
  const params = rule.params || {}
  const step = newCompoundStep(rule.mode)
  const copy = (...keys) => {
    for (const key of keys) if (params[key] !== undefined) step.params[key] = clone(params[key])
  }
  switch (rule.mode) {
    case 'enum_map':
      if (params.enum_mappings) step.params.mapping = clone(params.enum_mappings)
      copy('default', 'output_kind')
      break
    case 'lookup_map': {
      const table = tableLookupOf(params.lookup)
      if (table) {
        step.params = Object.fromEntries([...tableLookupKeys, 'default']
          .filter(key => table[key] !== undefined).map(key => [key, clone(table[key])]))
      } else {
        step.params.mapping = clone(inlineLookupMapping(params.lookup))
      }
      copy('default')
      break
    }
    case 'type_cast': {
      const base = String(targetType || '').toLowerCase().split('(')[0].trim()
      step.params.target_type = ({ int: 'integer', smallint: 'integer', bigint: 'integer', float: 'decimal',
        double: 'decimal', numeric: 'decimal', varchar: 'string', char: 'string', text: 'string',
        bool: 'boolean', timestamp: 'datetime', timestamptz: 'datetime' })[base] || base || 'string'
      break
    }
    case 'date_format': copy('input_format', 'output_format'); break
    case 'null_normalize': copy('empty_values'); break
    case 'json_extract':
    case 'regex_extract':
      if (rule.mode === 'json_extract' && params.json_path !== undefined) step.params.path = params.json_path
      copy(...(rule.mode === 'json_extract' ? ['as_json'] : ['pattern', 'group']))
      if (params.default !== undefined) Object.assign(step.params, { default: clone(params.default), use_default: true })
      break
    case 'expression': copy('expression'); break
    case 'classify':
      if (params.classification) step.params = clone(params.classification)
      break
  }
  return [step]
}

export function moveCompoundStep(steps, index, direction) {
  const to = index + direction
  if (index < 0 || index >= steps.length || to < 0 || to >= steps.length) return steps
  const moved = steps.slice()
  const [step] = moved.splice(index, 1)
  moved.splice(to, 0, step)
  return moved
}

export function expandCompoundOutputs(steps, rule, outputs = []) {
  const problems = compoundIssues(steps, rule)
  if (problems.length) throw new Error(problems[0])
  const extraction = steps[0].type === 'llm_structuring' ? rule.params.extractionProfile : null
  const primary = { mode: 'compound', targets: rule.targets, params: {
    steps: clone(steps), ...(extraction ? { extractionProfile: clone(extraction) } : {}),
  }, mappingId: rule.mappingId }
  if (extraction && outputs.length) throw new Error('此抽取配置只能写入原目标属性。')
  if (!outputs.length) return [primary]
  if (steps.at(-1).type !== 'split') throw new Error('增加拆分输出需要将按分隔符取一段设为最后一步。')

  const targetKeys = new Set([rule.targets[0].attrKey])
  const branches = outputs.map(({ target, index }) => {
    if (!target?.attrKey || targetKeys.has(target.attrKey)) throw new Error('请为各段选择不同目标属性。')
    if (!Number.isSafeInteger(index) || index < 0) throw new Error('请填写非负整数段索引。')
    targetKeys.add(target.attrKey)
    const branchSteps = clone(steps)
    branchSteps.at(-1).params.index = index
    return { mode: 'compound', targets: [target], params: { steps: branchSteps }, mappingId: '' }
  })
  return [primary, ...branches]
}

export function compoundIssues(steps, rule, minSteps = COMPOUND_MIN_STEPS) {
  const issues = []
  const sources = rule?.sources || []
  const multi = sources.length > 1
  if (rule && (!sources.length || rule.targets?.length !== 1)) issues.push('多步处理需要来源字段和一个目标属性。')
  if (multi && !sameRow(sources)) issues.push('多个来源字段必须属于同一数据来源的同一张表。')
  if (multi && !isRowStep(steps?.[0]?.type, steps?.[0]?.params)) issues.push('多个来源字段需要先配置同一行的多字段处理。')
  if (!Array.isArray(steps) || steps.length < minSteps || steps.length > COMPOUND_MAX_STEPS) {
    return [...issues, `请配置 ${minSteps} 至 ${COMPOUND_MAX_STEPS} 个步骤。`]
  }
  const hasText = value => typeof value === 'string' && Boolean(value.trim())
  steps.forEach(({ type, params = {} } = {}, index) => {
    const issue = text => issues.push(`第 ${index + 1} 步：${text}`)
    if (isRowStep(type, params)) {
      if (!multi || index !== 0) issue('多字段处理仅可用于同一行多字段的首步。')
      if (type === 'lookup_map') {
        if (Object.keys(params).some(key => ![...tableLookupKeys, 'fields', 'default'].includes(key))) issue('复合键查表不能与内联对照混用。')
        if (params.match_fields?.length !== sources.length || Object.hasOwn(params, 'match_field')) issue('请为每个来源字段配置一个不同的查找列。')
        else if (tableLookupIssue(params)) issue(`查找表${tableLookupIssue(params)}`)
      }
      if (type === 'date_diff') {
        if (sources.length !== 2) issue('日期差需要依次选择开始和结束两个字段。')
        if (!dateDiffUnits.some(option => option.value === params.unit)) issue('请选择日期差单位。')
        if (!hasText(params.timezone)) issue('请输入无偏移时间使用的 IANA 时区。')
        if (![params.on_null, params.on_invalid].every(policy => ['null', 'fail'].includes(policy))) issue('请配置空值和无效时间的处理方式。')
      }
      if (!Array.isArray(params.fields) || params.fields.length !== sources.length ||
        rowFields(sources).some(({ table_name, field_name }, i) =>
          params.fields[i]?.table_name !== table_name || params.fields[i]?.field_name !== field_name)) {
        issue('首步的字段必须与已选择的来源及其顺序一致。')
      }
      return
    }
    if (type === 'llm_structuring' && index === 0 && rule?.params?.extractionProfile) return
    if (!stepTypes.has(type)) { issue('请选择有效的处理方式。'); return }
    if (type === 'json_extract' && !hasText(params.path)) issue('请填写 JSON 路径。')
    if (type === 'regex_extract' && !hasText(params.pattern)) issue('请填写正则表达式。')
    if (type === 'expression' && !hasText(params.expression)) issue('请填写算术表达式。')
    if (type === 'split' && (!params.separator || !Number.isInteger(params.index) || params.index < 0)) issue('请填写分隔符与从 0 开始的段索引。')
    if (type === 'type_cast' && !['string', 'integer', 'decimal', 'boolean', 'date', 'datetime', 'time'].includes(params.target_type)) issue('请选择转换后的类型。')
    if (type === 'enum_map' && !Object.keys(params.mapping || {}).length) issue('请配置至少一条对照。')
    if (type === 'lookup_map') {
      if (isTableLookupStep(params)) {
        if (Object.keys(params).some(key => ![...tableLookupKeys, 'default'].includes(key))) issue('查找表不能与内联对照混用。')
        const problem = tableLookupIssue(params)
        if (problem) issue(`查找表${problem}`)
      } else if (!params.mapping || Array.isArray(params.mapping) || typeof params.mapping !== 'object' || !Object.keys(params.mapping).length) {
        issue('请配置查找表或添加至少一条内联对照。')
      } else if (Object.keys(params).some(key => !['mapping', 'default'].includes(key))) {
        issue('内联对照只支持对应值和默认值。')
      }
    }
    if (type === 'classify') {
      if (!Array.isArray(params.cases) || !params.cases.length) issue('请配置至少一条分类条件。')
      else if (params.cases.some(item => item?.result === undefined || (item.equals === undefined && item.min == null && item.max == null))) issue('每条条件都需要比较值和分类结果。')
      if ((params.on_null === 'default' || params.on_unmatched === 'default') && params.default === undefined) issue('请填写默认分类结果。')
    }
  })
  return issues
}
