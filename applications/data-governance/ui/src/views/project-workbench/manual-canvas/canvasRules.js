/**
 * 手动建模画布（表级映射版）· 映射规则模型（2026-10-29）。
 *
 * 画布上的一条「规则」= 若干源字段 → 若干处理步骤（由 mapping_type 表达）→ 若干本体属性。
 * 本模块只做三件事，不含任何渲染：
 *   1. 把后端 `mapping_definitions` 解析成规则（直接/转换/拆分/合并/派生/忽略）；
 *   2. 判定每条规则的状态与冲突（类型冲突、必填为空、重复写入），给画布上色和「修复」入口；
 *   3. 把规则翻译回可直接 PUT 给 `saveMappingDefinitions` 的定义数组。
 *
 * 改目标属性时必须复用原 `mappingId`：后端按 mapping_key 原地更新，
 * 换新 id 会留下一条指向旧属性的僵尸映射（后端只对 mapped/ignored 这类跨处置做 supersede）。
 */
import {
  buildCreatedMapping,
  buildDirectMapping,
  buildIgnoreField,
  buildMergeMapping,
  buildSplitMapping,
} from '../batchFieldMappingBuilder'
import { attributeKeyOf } from './manualCanvasData'
import { isSystemIdentityProjection } from '../systemIdentityEditor.js'
import { directWriteCompatibility, governanceTypeOf } from './canvasTypeRules'
import { compoundIssues } from './compoundSteps.js'
import { lookupDefault, lookupWithDefault } from './tableLookup.js'

/* ------------------------------------------------------------------ */
/* 词表                                                                */
/* ------------------------------------------------------------------ */

export const MODE_META = {
  direct: { label: '直接映射', kind: 'direct' },
  identity: { label: '身份规则', kind: 'direct', locked: true },
  type_cast: { label: '类型转换', kind: 'xform' },
  date_format: { label: '规范日期', kind: 'xform' },
  null_normalize: { label: '空值规范化', kind: 'xform' },
  enum_map: { label: '枚举映射', kind: 'xform' },
  lookup_map: { label: '查表映射', kind: 'xform' },
  regex_extract: { label: '正则提取', kind: 'xform' },
  json_extract: { label: 'JSON 取值', kind: 'xform' },
  expression: { label: '表达式', kind: 'xform' },
  clean: { label: '清洗字段', kind: 'xform' },
  classify: { label: '条件分类', kind: 'xform' },
  compound: { label: '多步处理', kind: 'xform' },
  merge: { label: '合并字段', kind: 'merge' },
  concat: { label: '拼接字段', kind: 'merge' },
  coalesce: { label: '兜底取值', kind: 'merge' },
  split: { label: '字段拆分', kind: 'split' },
  compute: { label: '派生计算', kind: 'derive' },
  reference_enrich: { label: '引用补全', kind: 'derive' },
  llm_structuring: { label: '文本结构化', kind: 'xform' },
  field_ignore: { label: '已忽略', kind: 'ignore' },
  field_unresolved: { label: '待定', kind: 'unresolved' },
}

export const KIND_COLOR = {
  direct: '#a5b4fc',
  xform: '#0ea5e9',
  split: '#8b5cf6',
  merge: '#14b8a6',
  derive: '#d946ef',
  ignore: '#cbd5e1',
  unresolved: '#f59e0b',
}

export const KIND_LABEL = {
  direct: '直接',
  xform: '转换',
  split: '拆分',
  merge: '合并',
  derive: '派生',
  ignore: '忽略',
  unresolved: '待定',
}

export const STATUS_META = {
  ok: { label: '已映射', color: '#10b981', soft: '#ecfdf5' },
  un: { label: '未映射', color: '#f59e0b', soft: '#fffbeb' },
  cf: { label: '冲突', color: '#f43f5e', soft: '#fef2f2' },
  ig: { label: '已忽略', color: '#cbd5e1', soft: '#f1f5f9' },
}

/** 画布检查器里可切换的映射方式（与后端 mapping_type 一一对应）。 */
export const SELECTABLE_MODES = [
  { value: 'direct', label: '直接映射' },
  { value: 'type_cast', label: '类型转换' },
  { value: 'date_format', label: '规范日期' },
  { value: 'enum_map', label: '枚举映射' },
  { value: 'null_normalize', label: '空值规范化' },
  { value: 'regex_extract', label: '正则提取' },
  { value: 'json_extract', label: 'JSON 取值' },
  { value: 'expression', label: '表达式' },
  { value: 'merge', label: '合并多字段' },
  { value: 'coalesce', label: '兜底取值' },
  { value: 'compute', label: '派生计算' },
]

/** 需要多源字段的方式。 */
const MULTI_SOURCE_MODES = new Set(['merge', 'concat', 'coalesce'])

export function modeMeta(mode = '') {
  return MODE_META[String(mode || '').toLowerCase()] || { label: mode || '字段映射', kind: 'xform' }
}

export function kindOfRule(rule = {}) {
  if (!rule) return 'unresolved'
  // 身份规则天生是「多个来源字段 → 一个身份属性」，不能被判成 merge（合并字段）：
  // 它的语义是对象身份，不是把几个值拼起来，节点与图例都按 direct 类展示。
  if (rule.mode === 'identity') return 'direct'
  if (rule.mode === 'split' || (rule.targets || []).length > 1) return 'split'
  if (MULTI_SOURCE_MODES.has(rule.mode) || (rule.sources || []).length > 1) return 'merge'
  return modeMeta(rule.mode).kind
}

export function methodLabel(rule = {}) {
  const meta = modeMeta(rule.mode)
  if (rule.mode === 'field_ignore') return '已忽略'
  if (kindOfRule(rule) === 'direct' && (rule.mode === 'direct' || !rule.mode)) return '直接映射'
  return meta.label
}

/* ------------------------------------------------------------------ */
/* 类型兼容                                                            */
/* ------------------------------------------------------------------ */

const NUMERIC = /^(int|bigint|smallint|tinyint|integer|decimal|double|float|numeric|number|serial|bigserial)$/
const TEXTUAL = /^(varchar|nvarchar|char|string|text|longtext|mediumtext|clob|uuid|enum|set)$/
const DATE_ONLY = /^date$/
const DATE_TIME = /^(timestamp|datetime|timestamptz)$/
const BOOLISH = /^(bool|boolean|bit)$/
const JSONISH = /^(json|jsonb|object|array)$/

function baseType(raw = '') {
  return String(raw || '')
    .toLowerCase()
    .replace(/\(.*?\)/g, '')
    .replace(/\s+unsigned$/, '')
    .trim()
}

function typeFamily(raw) {
  const type = baseType(raw)
  if (!type) return 'unknown'
  if (NUMERIC.test(type)) return 'number'
  if (TEXTUAL.test(type)) return 'text'
  if (DATE_ONLY.test(type)) return 'date'
  if (DATE_TIME.test(type)) return 'datetime'
  if (BOOLISH.test(type)) return 'boolean'
  if (JSONISH.test(type)) return 'json'
  return 'unknown'
}

function looksNumeric(value) {
  if (value === null || value === undefined) return true
  const text = String(value).trim().replace(/,/g, '')
  if (!text) return true
  return /^-?\d+(\.\d+)?$/.test(text)
}

/**
 * 源字段 → 目标属性是否可直接写入。
 * 返回 ok / lossy（能写但会丢精度或截断）/ conflict（后端契约会拒绝）。
 */
export function typeCompatibility(sourceType = '', targetType = '', samples = []) {
  // 口径直接照抄后端 field_type_contract（数值单向放宽表 + text 互认）：
  // 以前所有 number 归一家，`bigint → int` 被判 ok，实际后端会拒且不给转换。
  const actualSource = String(sourceType || '').trim()
  if (!actualSource || !String(targetType || '').trim()) return 'ok'
  const verdict = directWriteCompatibility(actualSource, targetType)
  if (verdict === 'ok') return 'ok'
  if (verdict === 'lossy') return 'lossy'
  // 文本值域恰好全是数字时，仍可按「能转换」给出 lossy 提示（不直接判冲突）
  const governanceTarget = governanceTypeOf(targetType)
  const numericTarget = ['int', 'bigint', 'decimal'].includes(governanceTarget)
  const from = governanceTypeOf(actualSource)
  if (from === 'varchar' && numericTarget) {
    const nonEmpty = (samples || []).filter(item => item !== null && item !== undefined && String(item).trim() !== '')
    if (nonEmpty.length && nonEmpty.every(looksNumeric)) return 'lossy'
  }
  return 'conflict'
}

/** 这些方式本身就是为类型不匹配兜底的，不再报类型冲突。 */
const TYPE_RESOLVING_MODES = new Set([
  'type_cast', 'date_format', 'enum_map', 'lookup_map', 'regex_extract',
  'json_extract', 'expression', 'llm_structuring', 'compute', 'reference_enrich', 'compound', 'classify',
])

/* ------------------------------------------------------------------ */
/* 规则解析                                                            */
/* ------------------------------------------------------------------ */

let localRuleSeq = 0
export function nextLocalRuleId() {
  localRuleSeq += 1
  return `local_${localRuleSeq}`
}

function sourcesOfDefinition(definition = {}) {
  const source = definition.source || {}
  const rows = []
  const seen = new Set()
  const push = (item = {}) => {
    const tableName = String(item.table_name || item.tableName || source.table_name || '').trim()
    const fieldName = String(item.field_name || item.fieldName || source.field_name || '').trim()
    if (!fieldName) return
    const datasourceId = Number(item.datasource_id ?? item.datasourceId ?? source.datasource_id ?? 0)
    const key = `${datasourceId}::${tableName.toLowerCase()}::${fieldName.toLowerCase()}`
    if (seen.has(key)) return
    seen.add(key)
    rows.push({
      key,
      datasourceId,
      tableName,
      fieldName,
      fieldType: String(item.field_type || source.field_type || '').trim(),
    })
  }
  push(source)
  for (const item of definition.source_fields || []) push(item)
  return rows
}

function targetOfDefinition(definition = {}) {
  const target = definition.target || {}
  const className = String(target.class_name || target.entity_key || '').trim()
  const attributeName = String(target.attribute_name || '').trim()
  if (!className || !attributeName) return null
  return {
    attrKey: attributeKeyOf(className, attributeName),
    className,
    attributeName,
    classAlias: String(target.class_alias || '').trim(),
    attributeAlias: String(target.attribute_alias || '').trim(),
  }
}

function paramsOfDefinition(definition = {}) {
  const semantic = definition.semantic_mapping || {}
  const params = {}
  if (Array.isArray(semantic.steps)) params.steps = JSON.parse(JSON.stringify(semantic.steps))
  for (const key of ['separator', 'index', 'expression', 'pattern', 'group', 'json_path', 'as_json', 'default', 'empty_values', 'input_format', 'output_format', 'enum_mappings', 'output_kind', 'lookup', 'classification', 'fields', 'priority']) {
    if (semantic[key] !== undefined && semantic[key] !== null && semantic[key] !== '') params[key] = semantic[key]
  }
  // 查表执行读取 lookup 内的缺省值，旧规则可能只在这里声明。
  const defaultValue = lookupDefault(params.lookup)
  if (defaultValue !== undefined) params.default = defaultValue
  // 文本结构化：契约在定义顶层（semantic_extraction_profile），不在 semantic_mapping 里
  const profile = definition.semantic_extraction_profile
  if (profile && typeof profile === 'object') {
    params.llm = paramsFromExtractionProfile(profile)
    params.extractionProfile = JSON.parse(JSON.stringify(profile))
  }
  return params
}

/**
 * 抽取契约 → 浮框里的扁平参数。
 * 契约本身就长这样（backend/app/schemas/field_mapping.py:SemanticExtractionProfile），
 * 这里只挑编辑用得上的几项，其余按默认补齐。
 */
function paramsFromExtractionProfile(profile = {}) {
  const contract = profile.output_contract || {}
  const field = (contract.fields || [])[0] || {}
  return {
    instruction: String((profile.extraction_policy || {}).instruction || ''),
    field_type: String(field.type || 'string'),
    value_schema: field.value_schema,
    required: field.required !== false,
    guidance: String(field.extraction_instruction || field.value_scope || field.evidence_criteria || ''),
    enum_values: Array.isArray(field.enum_values) ? field.enum_values.join('、') : '',
    label: String(field.label || ''),
    eligibility_reason: String(profile.eligibility_reason || ''),
    rejected_alternatives: Array.isArray(profile.rejected_alternatives) ? profile.rejected_alternatives.join('\n') : '',
    sample_evidence: Array.isArray(profile.sample_evidence) ? profile.sample_evidence.map(String) : [],
  }
}

/**
 * 扁平参数 → 抽取契约（保存时挂在定义顶层 `semantic_extraction_profile`）。
 * 后端约束：output_contract.fields 必须且只能有 1 个，且等于这条映射的目标属性；
 * 字段级至少要给 extraction_instruction / evidence_criteria / value_scope / enum_values 之一。
 */
export function buildExtractionProfile(rule = {}) {
  const params = rule.params?.llm || {}
  const target = (rule.targets || [])[0] || {}
  if (!target.className || !target.attributeName) return null
  const enumValues = String(params.enum_values || '')
    .split(/[、,，\n]/)
    .map(item => item.trim())
    .filter(Boolean)
  const guidance = String(params.guidance || '').trim()
  const instruction = String(params.instruction || '').trim()
  const outputField = {
    attribute: target.attributeName,
    label: params.label || target.attributeAlias || target.attributeName,
    type: params.field_type || 'string',
    ...(params.value_schema ? { value_schema: params.value_schema } : {}),
    required: params.required !== false,
    evidence_required: true,
    enum_values: enumValues,
    // 四选一即可，优先用"取值依据"，没有再退回抽取指令
    extraction_instruction: guidance || instruction || '',
  }
  if (!guidance && !instruction && !enumValues.length) return null
  const samples = (params.sample_evidence || [])
    .filter(Boolean)
    .slice(0, 3)
    .map(value => {
      const text = String(value)
      // 样本证据是给人看的一段原文，整段对话存进去只会把库和提示词撑爆
      return text.length > 240 ? `${text.slice(0, 240)}…` : text
    })
  // 后端编译要求「真实文本样本」(field_type_contract: llm_structuring_source_not_text)：
  // 没有样本就别造契约——宁可 422 报错，也不要存下一条编译不出规则的映射。
  if (!samples.length) return null
  return {
    eligibility_reason: String(params.eligibility_reason || '').trim()
      || `源字段 ${rule.sources?.[0]?.fieldName || ''} 的取值是成段文本，含可抽取的业务要素`,
    sample_evidence: samples,
    rejected_alternatives: String(params.rejected_alternatives || '').trim()
      ? String(params.rejected_alternatives).split('\n').map(item => item.trim()).filter(Boolean)
      : ['正则/模板抽取：文本形态不稳定，规则难覆盖同义表达', '枚举映射：取值不封闭，无法穷举'],
    output_contract: {
      target_class: target.className,
      fields: [outputField],
    },
    extraction_policy: {
      instruction: instruction || `从源字段中抽取「${outputField.label}」`,
    },
    automation_policy: {},
    validation_policy: { sample_required: true },
  }
}

/**
 * 后端定义 → 画布规则。
 * split 同一源字段的多条定义合成一条（一源多目标）；其余一条定义一条规则。
 */
export function rulesFromDefinitions(definitions = [], options = {}) {
  const rules = []
  const splitGroups = new Map()
  const identityGroups = new Map()

  const modeOf = (definition) => {
    const semantic = definition?.semantic_mapping || {}
    return String(
      semantic.mapping_type
      || definition?.rule_mapping_type
      || (definition?.status === 'ignored' ? 'field_ignore' : 'direct')
    ).toLowerCase()
  }

  /**
   * 身份属性的目标键集合：凡是有 `identity` 定义写到的属性，就是对象身份属性。
   * 后端会按类型证据把**其中某一条**身份定义改写成 `type_cast`（如 607 的 seq_no：
   * id 仍是 `identity_*` 前缀，但 mapping_type=type_cast），如果只按 identity 合并，
   * 那条 type_cast 仍单独写同一个身份属性 → 又被判「重复写入冲突」。
   * 所以先收集"哪些属性是身份属性"，再把 identity 和它派生出的 type_cast 一起归组。
   */
  /**
   * 身份属性目标集合。两种来源都要认：
   * 1) definitions 里有 mode=identity 的行；
   * 2) 调用方传进来的对象 identity_rule（dataset classes 的 isIdentity 属性）——
   *    后端会按类型证据把**唯一的那条** identity 行改写成 type_cast（268: id 的映射
   *    现在就是 type_cast），只靠 1) 会把身份属性当成普通类型转换，浮框里就没有
   *    「身份规则 / 配置身份规则」入口了。
   */
  const identityTargets = new Set()
  for (const definition of definitions) {
    if (isSystemIdentityProjection(definition, options.generatedIdentityTargets)) continue
    if (modeOf(definition) !== 'identity') continue
    const target = targetOfDefinition(definition)
    if (target) identityTargets.add(target.attrKey)
  }
  if (options.identityTargets instanceof Set) {
    for (const key of options.identityTargets) if (key) identityTargets.add(key)
  }

  for (const definition of definitions) {
    // 内部系统投影留给发布编译，画布只编辑普通字段映射。包括已退役的组件投影。
    if (isSystemIdentityProjection(definition, options.generatedIdentityTargets)) continue
    const sources = sourcesOfDefinition(definition)
    const target = targetOfDefinition(definition)
    const semantic = definition.semantic_mapping || {}
    const mode = modeOf(definition)
    const status = String(definition.status || '').toLowerCase()
    // 「待定」是系统留的待办标记（没有目标属性），不是一条可编辑映射：
    // 留在库里不动，但不进画布——否则同一个字段会既有正常映射又被判成"冲突"。
    if (mode === 'field_unresolved' || status === 'unresolved') continue
    const ignored = definition.status === 'ignored' || mode === 'field_ignore'

    if (!sources.length) continue
    const base = {
      id: `def_${String(definition.id || Math.random()).replace(/[^\w-]/g, '_')}`,
      mappingId: String(definition.id || ''),
      mode: ignored ? 'field_ignore' : mode,
      sources: sources.slice(),
      targets: target ? [target] : [],
      params: paramsOfDefinition(definition),
      note: String(semantic.transform_description || '').trim(),
      ruleSummary: String(definition.rule_summary || '').trim(),
      hasExecutableRule: Boolean(definition.has_executable_rule),
      ruleCanvasStatus: String(definition.rule_canvas_status || ''),
      origin: 'existing',
      dirty: false,
      removed: false,
    }

    if (mode === 'split' && !ignored) {
      const groupKey = sources[0].key
      const existing = splitGroups.get(groupKey)
      if (existing) {
        if (target) existing.targets.push(target)
        continue
      }
      splitGroups.set(groupKey, base)
      rules.push(base)
      continue
    }

    // 身份规则（identity）在库里是**一个来源字段一条定义**（如 unit_name + board_name 共同
    // 组成 id_expression），它们合起来才是「一条身份规则」。以前一条定义一条规则，
    // 同一个身份属性被 N 条规则写 → 画布判成「重复写入冲突」，并给出「改兜底取值」这种
    // 会把身份规则毁掉的动作。这里按目标属性合并成一条多来源身份规则。
    const identityTarget = target?.attrKey && identityTargets.has(target.attrKey)
    if (!ignored && identityTarget && (mode === 'identity' || mode === 'type_cast')) {
      const existing = identityGroups.get(target.attrKey)
      if (existing) {
        for (const source of sources) {
          if (!existing.sources.some(item => item.key === source.key)) existing.sources.push(source)
        }
        // 组里只要有一条真正的 identity 定义，整条规则就按身份规则展示
        if (mode === 'identity') existing.mode = 'identity'
        continue
      }
      // 只要目标是「对象身份属性」，整条规则就按身份规则展示：
      // 后端会把唯一那条 identity 行按类型证据改写成 type_cast（268: id），
      // 保留 type_cast 会让画布把它当普通转换，浮框里就看不到「身份规则」入口了。
      const groupBase = { ...base, mode: 'identity' }
      identityGroups.set(target.attrKey, groupBase)
      rules.push(groupBase)
      continue
    }

    rules.push(base)
  }
  return rules
}

/** 字段 / 属性 两个方向的索引，画布上每次交互都靠它取状态。 */
export function buildRuleIndex(rules = []) {
  const byField = new Map()
  const byAttribute = new Map()
  for (const rule of rules) {
    if (rule.removed) continue
    for (const source of rule.sources || []) {
      const list = byField.get(source.key) || []
      list.push(rule)
      byField.set(source.key, list)
    }
    for (const target of rule.targets || []) {
      const list = byAttribute.get(target.attrKey) || []
      list.push(rule)
      byAttribute.set(target.attrKey, list)
    }
  }
  return { byField, byAttribute }
}

/* ------------------------------------------------------------------ */
/* 状态与冲突                                                          */
/* ------------------------------------------------------------------ */

function fieldOfKey(fieldIndex, key) {
  return fieldIndex?.get(key)?.field || null
}

function samplesOfField(sampleIndex, key) {
  return sampleIndex?.get(key) || []
}

function sourceLocation(source, fieldIndex) {
  const table = fieldIndex?.get(source.key)?.table
  return [table?.datasourceName, table?.schemaName, source.tableName, source.fieldName].filter(Boolean).join('.')
}

function targetLocation(target, attribute) {
  return [attribute?.classAlias || target.classAlias || attribute?.className || target.className,
    attribute?.alias || target.attributeAlias || target.attributeName || attribute?.name].filter(Boolean).join('.')
}

/**
 * 单条规则的问题清单。
 * @returns {Array<{code:string,level:'error'|'warn',message:string,action?:string,fix?:string}>}
 */
export function ruleIssues(rule = {}, context = {}) {
  const { attributeIndex, fieldIndex, sampleIndex } = context
  const issues = []
  if (rule.mode === 'field_ignore') return issues
  if (!(rule.targets || []).length) {
    issues.push({ code: 'no_target', level: 'error', message: '这条映射还没有目标属性。', action: '选择要写入的本体属性，再保存映射。' })
    return issues
  }
  const kind = kindOfRule(rule)

  // 参数没配全的规则不该显示成「已映射」：保存时后端也会拒
  if (['compute', 'expression', 'reference_enrich'].includes(rule.mode) && !String(rule.params?.expression || '').trim()) {
    issues.push({ code: 'expression_required', level: 'error', message: '这条计算规则还没有表达式。', action: '在当前规则的「表达式」中填写计算公式，再保存。' })
  }
  // 已落库的映射，后端没编译出可执行规则（rule_canvas_status=missing）：
  // 画布上以前也是绿色「已映射」，但同步时这条映射不会执行。这里降级成 warn（不改状态色）。
  if (
    Boolean(rule.mappingId)
    && rule.hasExecutableRule === false
    && String(rule.ruleCanvasStatus || '').toLowerCase() === 'missing'
    && rule.mode !== 'field_ignore'
  ) {
    issues.push({
      code: 'rule_missing',
      level: 'warn',
      message: '映射已保存，但还没有可执行规则，同步时这条映射不会执行。',
      action: '检查映射方式和参数，保存后确认规则是否生成。',
    })
  }
  if (rule.mode === 'split' && (rule.targets || []).length < 2) {
    issues.push({ code: 'split_targets', level: 'error', message: '拆分规则目前只配置了一个目标属性。', action: '添加至少一个目标属性。如果只需要一个结果，请改用适合的映射方式。' })
  }
  if (MULTI_SOURCE_MODES.has(rule.mode) && (rule.sources || []).length < 2) {
    issues.push({ code: 'merge_sources', level: 'error', message: `「${modeMeta(rule.mode).label}」需要至少两个来源字段。`, action: '添加来源字段。如果只取一个字段，请改用适合的映射方式。' })
  }
  if (rule.mode === 'compound') {
    for (const problem of compoundIssues(rule.params?.steps, rule)) {
      issues.push({ code: 'compound_steps', level: 'error', message: problem, action: '打开「多步处理」检查步骤。' })
    }
  }

  for (const target of rule.targets) {
    const attribute = attributeIndex?.get(target.attrKey)
    const attributeName = targetLocation(target, attribute) || '目标属性'
    if (!attribute) {
      issues.push({
        code: 'missing_target',
        level: 'error',
        message: `「${attributeName}」在本体中已不存在。`,
        action: '重新选择目标属性，或移除这条已失效的映射。',
      })
      continue
    }
    const declaredTargetType = attribute.type || attribute.data_type || ''

    if (!TYPE_RESOLVING_MODES.has(rule.mode)) {
      for (const source of rule.sources || []) {
        const field = fieldOfKey(fieldIndex, source.key)
        const sourceType = source.fieldType || field?.type || ''
        const samples = samplesOfField(sampleIndex, source.key)
        const verdict = typeCompatibility(sourceType, declaredTargetType, samples)
        if (verdict !== 'ok') {
          const severity = verdict === 'conflict' ? 'error' : 'warn'
          const detail = verdict === 'conflict' ? '无法直接写入' : '写入时需要确认格式、精度和取值范围'
          issues.push({
            code: 'type',
            level: severity,
            message: `「${sourceLocation(source, fieldIndex)}」（${sourceType}）→「${attributeName}」（${declaredTargetType}）：${detail}。`,
            action: rule.mode === 'identity'
              ? '在「配置身份规则」中检查身份字段和生成方式。'
              : '确认这两个字段表达同一含义，再检查处理方式。需要转换时，用样例确认转换后的值。',
            ...(rule.mode === 'direct' && rule.sources.length === 1 && rule.targets.length === 1 ? { fix: 'type_cast' } : {}),
          })
          break
        }
      }
    }

    const required = Boolean(attribute.is_primary_key || attribute.isPrimaryKey) || attribute.nullable === false
    if (required && kind !== 'derive') {
      const emptyField = (rule.sources || []).find((source) => {
        const samples = samplesOfField(sampleIndex, source.key)
        if (!samples.length) return false
        return samples.every(value => value === null || value === undefined || String(value).trim() === '')
      })
      if (emptyField) {
        issues.push({
          code: 'required_empty',
          level: 'warn',
          message: `「${attributeName}」需要有值，但「${sourceLocation(emptyField, fieldIndex)}」在已检查的样本中全为空。`,
          action: '查看来源数据。若业务允许使用备用字段，请配置兜底取值。',
        })
      }
    }
  }

  // 重复写入：同一目标属性被多条规则写
  for (const target of rule.targets) {
    const siblings = (context.byAttribute?.get(target.attrKey) || []).filter(item => item !== rule && item.mode !== 'field_ignore')
    if (siblings.length) {
      const attribute = attributeIndex?.get(target.attrKey)
      const inputs = [rule, ...siblings].map(item => (
        (item.sources || []).map(source => sourceLocation(source, fieldIndex)).join(' + ') || '计算结果'
      ))
      issues.push({
        code: 'duplicate',
        level: 'error',
        message: `「${targetLocation(target, attribute)}」由 ${inputs.length} 条规则写入，分别来自 ${inputs.join('、')}。`,
        action: '确认保留哪条规则。如果需要备用来源，请在一条规则中配置「兜底取值」，按业务优先顺序排列字段。',
      })
    }
  }
  return issues
}

export function ruleStatus(rule = {}, context = {}) {
  if (rule.mode === 'field_ignore') return 'ig'
  const issues = ruleIssues(rule, context)
  if (!(rule.targets || []).length) return 'un'
  return issues.some(item => item.level === 'error') ? 'cf' : 'ok'
}

/**
 * 字段状态：一个字段可能同时喂多条规则，只要有一条是错的就标冲突。
 */
export function fieldStatus(fieldKey, index, context) {
  const rules = (index.byField.get(fieldKey) || []).filter(rule => !rule.removed)
  const active = rules.filter(rule => rule.mode !== 'field_ignore')
  const statuses = active.map(rule => ruleStatus(rule, context))
  if (statuses.includes('cf')) return 'cf'
  if (statuses.includes('ok') || context?.composition?.byField.has(fieldKey)) return 'ok'
  return rules.length && !active.length ? 'ig' : 'un'
}

export function preferredInspectorRule(rules = [], context = {}) {
  const active = rules.filter(rule => !rule.removed && rule.mode !== 'field_ignore')
  return active.find(rule => ruleStatus(rule, context) === 'cf') || active[0]
    || rules.find(rule => !rule.removed) || null
}

export function attributeStatus(attrKey, index, context) {
  const rules = (index.byAttribute.get(attrKey) || []).filter(rule => !rule.removed)
  if (!rules.length) return (context?.attributeIndex?.get(attrKey)?.systemGeneratedIdentity || context?.composition?.byAttribute.has(attrKey)) ? 'ok' : 'un'
  if (rules.some(rule => ruleStatus(rule, context) === 'cf')) return 'cf'
  return 'ok'
}

/** 表级统计（左侧队列与顶栏都用它）。 */
export function tableStats(table, index, context) {
  const stats = { ok: 0, un: 0, cf: 0, ig: 0, total: 0 }
  for (const field of table?.fields || []) {
    const status = fieldStatus(field.key, index, context)
    stats[status] += 1
    stats.total += 1
  }
  return stats
}

export function objectStats(className, attributes = [], index, context) {
  const stats = { ok: 0, un: 0, cf: 0, total: 0 }
  for (const attribute of attributes) {
    const key = attributeKeyOf(className, attribute.name)
    const status = attributeStatus(key, index, context)
    if (status === 'ig') continue
    stats[status] += 1
    stats.total += 1
  }
  return stats
}

/* ------------------------------------------------------------------ */
/* 规则 → 可提交的定义                                                  */
/* ------------------------------------------------------------------ */

function sourcePayload(source = {}) {
  return {
    datasource_id: source.datasourceId,
    table_name: source.tableName,
    field_name: source.fieldName,
    ...(source.fieldType ? { field_type: source.fieldType } : {}),
  }
}

function targetPayload(target = {}) {
  return {
    class_name: target.className,
    attribute_name: target.attributeName,
    ...(target.attributeAlias ? { attribute_alias: target.attributeAlias } : {}),
  }
}

function extraOfRule(rule = {}) {
  const params = rule.params || {}
  const extra = {}
  if (rule.mode === 'compound') extra.steps = params.steps
  if (rule.mode === 'classify' && params.classification) extra.classification = params.classification
  if (rule.mode === 'date_format') {
    if (params.input_format) extra.input_format = params.input_format
    if (params.output_format) extra.output_format = params.output_format
  }
  if (rule.mode === 'enum_map') {
    if (params.enum_mappings) extra.enum_mappings = params.enum_mappings
    if (['code', 'label'].includes(params.output_kind)) extra.output_kind = params.output_kind
  }
  if (rule.mode === 'lookup_map' && params.lookup) {
    // 执行器读取 lookup.default。未编辑缺省值时保留旧规则的描述结构。
    extra.lookup = params.default === undefined || Object.is(params.default, lookupDefault(params.lookup))
      ? { ...params.lookup }
      : lookupWithDefault(params.lookup, params.default)
  }
  if (rule.mode === 'regex_extract') {
    if (params.pattern) extra.pattern = params.pattern
    if (params.group !== undefined) extra.group = Number(params.group)
  }
  if (rule.mode === 'json_extract') {
    extra.json_path = String(params.json_path || '')
  }
  if (rule.mode === 'null_normalize') extra.empty_values = params.empty_values || ''
  if (rule.mode === 'expression' || rule.mode === 'compute' || rule.mode === 'reference_enrich') {
    extra.expression = String(params.expression || '')
  }
  if (rule.note) extra.transform_description = rule.note
  if (params.default !== undefined && params.default !== '') extra.default = params.default
  return extra
}

/**
 * 规则 → mapping_definitions 数组。
 * 已存在的规则复用原 mappingId（后端原地更新），新建规则让构建器按来源+目标生成稳定 id。
 */
export function ruleToDefinitions(rule = {}) {
  const sources = (rule.sources || []).map(sourcePayload)
  const targets = (rule.targets || []).map(targetPayload)
  if (!sources.length && !['compute', 'reference_enrich'].includes(rule.mode)) return []
  if (!targets.length && rule.mode !== 'field_ignore') return []

  let definitions = []
  if (rule.mode === 'field_ignore') {
    definitions = [buildIgnoreField({ source: sources[0], reason: rule.note || '手动建模画布中标记为忽略' })]
  } else if (rule.mode === 'split') {
    definitions = buildSplitMapping({
      source: sources[0],
      targets,
      separator: rule.params?.separator || '',
    }).map((definition, index) => ({
      ...definition,
      semantic_mapping: { ...definition.semantic_mapping, index },
    }))
  } else if (MULTI_SOURCE_MODES.has(rule.mode)) {
    definitions = [buildMergeMapping({
      sources,
      target: targets[0],
      mappingType: rule.mode,
      separator: rule.params?.separator || '',
      priority: rule.params?.priority || [],
    })]
  } else if (rule.mode === 'compute' || rule.mode === 'reference_enrich') {
    const definition = buildCreatedMapping({
      target: targets[0],
      mappingType: rule.mode,
      extra: extraOfRule(rule),
    })
    // 构建器会给 created 映射塞一个 datasource_id=0 的占位 source，而后端 MappingSource
    // 要求 datasource_id > 0（整批 422，且 RequestValidationError 没有 issues 可读）。
    // 画布上的派生规则现在必须带一个真实来源字段（拖字段到派生属性上即是），用它覆盖占位。
    if (sources.length) definition.source = sources[0]
    definitions = [definition]
  } else if (rule.mode === 'llm_structuring') {
    // 文本结构化的契约挂在定义**顶层**（semantic_mapping 是 extra=forbid，塞进去会被 422）
    const profile = buildExtractionProfile(rule)
    const definition = buildDirectMapping({
      source: sources[0],
      target: targets[0],
      mappingType: 'llm_structuring',
      extra: {},
    })
    if (profile) definition.semantic_extraction_profile = profile
    definitions = [definition]
  } else {
    definitions = [buildDirectMapping({
      source: sources[0],
      target: targets[0],
      mappingType: rule.mode === 'direct' ? 'direct' : rule.mode,
      extra: extraOfRule(rule),
    })]
    if (rule.mode === 'compound' && sources.length > 1) {
      definitions[0].source_fields = sources
      definitions[0].semantic_mapping.source_lineage_type = 'merge'
    }
    if (rule.mode === 'compound' && rule.params?.steps?.[0]?.type === 'llm_structuring' && rule.params.extractionProfile) {
      definitions[0].semantic_extraction_profile = rule.params.extractionProfile
    }
  }

  // 复用原 id：单条定义直接替换；拆分按顺序对齐原有 id，多出来的走新 id。
  if (rule.mappingId && definitions.length) {
    definitions[0] = { ...definitions[0], id: rule.mappingId }
    const extraIds = rule.mappingIds || []
    for (let index = 1; index < definitions.length; index += 1) {
      if (extraIds[index]) definitions[index] = { ...definitions[index], id: extraIds[index] }
    }
  }
  return definitions
}

/* ------------------------------------------------------------------ */
/* 快捷映射（纯函数：只产出待应用的本地改动，不落库）                   */
/* ------------------------------------------------------------------ */

/** 平台注入的系统列（行键/分区键一类），不作为业务字段建模 */
export function isPlatformSystemField(field = {}) {
  const name = String(field?.name || '').trim().toLowerCase()
  if (!name) return false
  if (name.startsWith('__datagov_') || name.startsWith('_datagov_')) return true
  return name === '__datagov_row_key' || name === '_datagov_row_key'
}

function normalizeName(value) {
  return String(value || '').trim().toLowerCase()
}

function safeAttributeName(fieldName = '', existing = new Set()) {
  let base = String(fieldName || '')
    .trim()
    .toLowerCase()
    .replace(/[^a-z0-9_]+/g, '_')
    .replace(/^_+|_+$/g, '')
  if (!base) base = `attr_${Date.now().toString(36).slice(-4)}`
  if (/^\d/.test(base)) base = `a_${base}`
  let name = base
  let index = 2
  while (existing.has(normalizeName(name))) {
    name = `${base}_${index}`
    index += 1
  }
  existing.add(normalizeName(name))
  return name
}

function attributeLookup(attributes = []) {
  const byName = new Map()
  const byAlias = new Map()
  for (const attribute of attributes) {
    byName.set(normalizeName(attribute.name), attribute)
    byAlias.set(normalizeName(attribute.alias), attribute)
  }
  return { byName, byAlias }
}

function matchAttribute(lookup, field) {
  const candidates = [
    normalizeName(field.name),
    normalizeName(field.alias),
    normalizeName(field.comment),
  ].filter(Boolean)
  for (const candidate of candidates) {
    if (lookup.byName.has(candidate)) return lookup.byName.get(candidate)
    if (lookup.byAlias.has(candidate)) return lookup.byAlias.get(candidate)
  }
  return null
}

function modeForMatch(field, attribute) {
  // ① 文件型数据来源有后端算好的 field_type_evidence/v1：直接采信结论（零误判）
  const evidence = field?.typeEvidence
  if (evidence?.contract === 'field_type_evidence/v1' && String(evidence.status || '').toLowerCase() === 'confirmed') {
    if (evidence.direct_mapping_safe === true) return 'direct'
    const suggested = (evidence.suggested_transform_types || []).find(item => item === 'date_format' || item === 'type_cast')
    return suggested || 'type_cast'
  }
  // ② 在线关系型/接口源没有落库证据（type 就是 DDL 权威）：按后端的 direct 判据
  const verdict = typeCompatibility(field.type, attribute?.type || attribute?.data_type || '', field.sampleValues || [])
  return verdict === 'ok' ? 'direct' : 'type_cast'
}

/**
 * 整表映射：未处理的字段逐个接到同名/同中文名的属性上，缺的属性按字段批量新建。
 * @returns {{rules:Array, newAttributes:Array, matched:number, created:number, converted:number, skipped:number}}
 */
export function planWholeTableMapping({ table, className, classAlias = '', attributes = [], index, options = {} }) {
  const createMissing = options.createMissing !== false
  const lookup = attributeLookup(attributes.filter(attribute => !attribute.systemGeneratedIdentity))
  const usedNames = new Set(attributes.map(attribute => normalizeName(attribute.name)))
  const rules = []
  const newAttributes = []
  let matched = 0
  let created = 0
  let converted = 0
  let skipped = 0

  for (const field of table?.fields || []) {
    // 平台注入的系统字段（__datagov_row_key 等）不是业务列：整表接入不该把它建成业务属性。
    // 直接写成 field_ignore（和 607 等项目的既有口径一致），避免出现「平台行键」这种属性。
    if (isPlatformSystemField(field)) {
      const alreadyIgnored = (index.byField.get(field.key) || []).some(rule => !rule.removed && rule.mode === 'field_ignore')
      if (!alreadyIgnored) {
        rules.push(makeRule({
          mode: 'field_ignore',
          sources: [sourceRefOf(field)],
          targets: [],
          note: '平台注入的系统字段，不参与业务建模',
        }))
      }
      skipped += 1
      continue
    }
    const existingRules = (index.byField.get(field.key) || []).filter(rule => !rule.removed)
    const active = existingRules.filter(rule => rule.mode !== 'field_ignore')
    if (active.length) {
      skipped += 1
      continue
    }
    let attribute = matchAttribute(lookup, field)
    if (!attribute) {
      if (!createMissing) {
        skipped += 1
        continue
      }
      const name = safeAttributeName(field.name, usedNames)
      attribute = {
        name,
        alias: field.alias || field.comment || field.name,
        type: '',
        dataType: '',
        pending: true,
      }
      newAttributes.push({
        className,
        name,
        alias: field.alias || field.comment || field.name,
        type: attributeTypeFromFieldRough(field),
        nullable: field.nullable !== false,
        isPrimaryKey: Boolean(field.isPrimaryKey),
        comment: field.comment || '',
      })
      lookup.byName.set(normalizeName(name), attribute)
      created += 1
    } else {
      matched += 1
    }
    const mode = modeForMatch(field, attribute)
    if (mode !== 'direct') converted += 1
    rules.push(makeRule({
      mode,
      sources: [sourceRefOf(field)],
      targets: [{
        attrKey: attributeKeyOf(className, attribute.name),
        className,
        attributeName: attribute.name,
        classAlias,
        attributeAlias: attribute.alias,
      }],
    }))
  }
  return { rules, newAttributes, matched, created, converted, skipped }
}

/** 按名称匹配：只接已有属性，不新建。 */
export function planNameMatch({ table, className, classAlias = '', attributes = [], index }) {
  const plan = planWholeTableMapping({
    table, className, classAlias, attributes, index, options: { createMissing: false },
  })
  return plan
}

/**
 * 批量只改明确的单字段直连冲突。重复来源的优先级由用户确认。
 */
export function planFixIssues({ rules = [], context = {} }) {
  let fixed = 0
  for (const rule of rules) {
    if (rule.removed || rule.mode !== 'direct') continue
    const errors = ruleIssues(rule, context).filter(issue => issue.level === 'error')
    if (errors.length !== 1 || errors[0].fix !== 'type_cast') continue
    rule.mode = 'type_cast'
    rule.dirty = true
    fixed += 1
  }
  return { fixed }
}

/**
 * 新建属性时的类型：必须保留源类型的「宽度」，不能把 bigint 收窄成 int。
 * 以前 `/^(int|bigint|...)/` 一律返回 int → `bigint unsigned` 源建成 int 属性，
 * 后端 `bigint → int` 既不能直连、又给不出确定性转换 → 规则编译被拒（has_executable_rule=false），
 * 画布却显示绿色已映射。568 的 8 条就是这么来的。
 */
export function attributeTypeFromField(field = {}) {
  const governance = governanceTypeOf(field?.type) || governanceTypeOf(field?.data_type) || ''
  if (governance === 'bigint') return 'bigint'
  if (governance === 'int') return 'int'
  if (governance === 'decimal') return 'decimal'
  if (governance === 'timestamp') return 'timestamp'
  if (governance === 'date') return 'date'
  if (governance === 'boolean') return 'boolean'
  if (governance === 'json') return 'json'
  return 'varchar'
}

function attributeTypeFromFieldRough(field = {}) {
  return attributeTypeFromField(field)
}

export function sourceRefOf(field = {}) {
  return {
    key: field.key,
    datasourceId: field.datasourceId,
    tableName: field.tableName,
    fieldName: field.name,
    fieldType: field.type || '',
  }
}

export function makeRule({ mode = 'direct', sources = [], targets = [], params = {}, note = '' } = {}) {
  return {
    id: nextLocalRuleId(),
    mappingId: '',
    mode,
    sources,
    targets,
    params,
    note,
    origin: 'local',
    dirty: true,
    removed: false,
  }
}

/** 一条规则的中文口径摘要，用于浮层与右侧树的副标题。 */
export function ruleSummaryText(rule = {}) {
  if (!rule) return ''
  if (rule.mode === 'field_ignore') return '忽略此字段'
  const kind = kindOfRule(rule)
  const label = methodLabel(rule)
  const sourceText = (rule.sources || []).map(source => source.fieldName).join(' + ') || '计算'
  const targetText = (rule.targets || []).map(target => target.attributeAlias || target.attributeName).join('、') || '待选择属性'
  if (kind === 'direct') return `${sourceText} → ${targetText}`
  return `${sourceText} → ${label} → ${targetText}`
}

/* ------------------------------------------------------------------ */
/* 文本结构化提示（纯函数）：这段文本里是不是「还有结构」              */
/* ------------------------------------------------------------------ */

/**
 * 判断一个字段的值能不能再往下结构化。只认四种能落到现有处理节点上的形态：
 *   JSON（json_extract）· 日期文本（date_format）· 多段值（split）· 数字带单位（regex_extract）
 * 判不出来就返回 null —— 宁可不提示，也不要给一堆假线索。
 *
 * @param {{name?:string,type?:string}} field
 * @param {string[]} samples 代表值（结构识别的 top_values / 样本首列都行）
 * @returns {null|{kind:string,mode:string,label:string,reason:string,fromName:boolean}}
 */
export function detectTextStructure(field = {}, samples = []) {
  const name = String(field?.name || '')
  const type = String(field?.type || '').toLowerCase()
  const values = (samples || [])
    .map(value => (value === null || value === undefined ? '' : String(value).trim()))
    .filter(Boolean)
  const textish = !type || /(char|text|string|clob|json)/.test(type)

  if (!textish) return null

  const ratio = (predicate) => {
    if (!values.length) return 0
    return values.filter(predicate).length / values.length
  }
  const first = values[0] || ''

  // ① JSON：样本以 { 或 [ 开头，这是最确定的信号
  const jsonRatio = ratio(value => /^[[{]/.test(value) && /[\]}]\s*$/.test(value))
  if (jsonRatio >= 0.6) {
    return {
      kind: 'json',
      mode: 'json_extract',
      label: 'JSON',
      reason: `样本是 JSON 文本（${first.slice(0, 32)}${first.length > 32 ? '…' : ''}），别直接当字符串映射`,
      fromName: false,
    }
  }

  // ② 日期文本：明明存的是日期，类型却是文本
  const dateRatio = ratio(value => /^\d{4}[-/年]\d{1,2}[-/月]\d{1,2}日?(?:[ T]\d{1,2}:\d{2}(?::\d{2}(?:\.\d+)?)?)?$/.test(value))
  if (dateRatio >= 0.6) {
    return {
      kind: 'date',
      mode: 'date_format',
      label: '日期',
      reason: `文本里存的是日期（${first}），映射到日期属性要加「日期格式化」`,
      fromName: false,
    }
  }

  // ③ 数字带单位：取值要抽数字，单位留着当描述
  const unitRatio = ratio(value => /^-?\d+(?:\.\d+)?\s*(?:kg|mg|g|km|cm|mm|ml|m|l|t|%|‰|万元|亿元|元|台|件|套|个|只|箱|包|吨|米|平方米|立方米|天|小时|分钟|秒|人|次)$/i.test(value))
  if (unitRatio >= 0.6) {
    return {
      kind: 'unit',
      mode: 'regex_extract',
      label: '带单位',
      reason: `取值是「数字 + 单位」（${first}），要用「正则提取」把数字抽出来`,
      fromName: false,
    }
  }

  // ④ 多段值：同一条记录里用固定分隔符塞了几段
  //    只认数据型分隔符（| ; , /），中文逗号顿号属于行文标点，不当分隔符；
  //    要求「段数在所有样本里一致」且每段都短——否则自由文本随便一句都会被当成可拆分。
  const freeTextName = /(summary|desc|remark|note|comment|memo|content|message|reason|说明|描述|备注|内容|简介|摘要)/i.test(name)
  if (!freeTextName) {
    for (const separator of ['|', ';', ',', '/']) {
      const partCounts = []
      let longest = 0
      let punctuated = false
      for (const value of values) {
        if (!value.includes(separator)) continue
        const parts = value.split(separator).map(part => part.trim()).filter(Boolean)
        partCounts.push(parts.length)
        for (const part of parts) {
          longest = Math.max(longest, part.length)
          if (/[。！？!?]$/.test(part)) punctuated = true
        }
      }
      if (punctuated || longest > 12) continue
      if (partCounts.length / values.length < 0.6) continue
      const counts = new Map()
      for (const count of partCounts) counts.set(count, (counts.get(count) || 0) + 1)
      const [topCount, topHits] = [...counts.entries()].sort((a, b) => b[1] - a[1])[0] || [0, 0]
      if (topCount < 2 || topCount > 5 || topHits / partCounts.length < 0.6) continue
      return {
        kind: 'split',
        mode: 'split',
        label: '可拆分',
        reason: `每条记录都由 ${topCount} 段值组成（用「${separator}」分隔），可以拆到多个属性`,
        fromName: false,
      }
    }
  }

  // ⑤ 没有样本时，只能靠字段名猜（说得含糊一点，别当成结论）
  if (!values.length) {
    if (/(^|_)(json|ext|extend|extra|payload|props|attributes|config|detail|raw)(_|$)/i.test(name)) {
      return {
        kind: 'json',
        mode: 'json_extract',
        label: '可能 JSON',
        reason: '字段名像扩展/明细字段，但没有样本可看，取值可能是一段 JSON',
        fromName: true,
      }
    }
  }

  return null
}
