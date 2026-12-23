/**
 * 字段映射操作面 —— 纯函数构建器。
 *
 * 把用户「四模式 + 负向」的选择确定性翻译成 save_ontology_field_mappings 的
 * MappingDefinition 契约（source / source_fields / target / semantic_mapping）。
 * 零 LLM：只做 UI 选择 → 结构化 payload 的机械翻译，结构化参数（separator/index/
 * fields/enum_mappings/expression/pattern/lookup）由本模块显式落盘，供下游确定性
 * 编译器 batch_compile_mapping_rules 直接消费。
 */
import { t } from '@/i18n'


function trim(value) {
  return String(value ?? '').trim()
}

function mappingId(prefix, ...parts) {
  const identity = [prefix, ...parts].map(part => trim(part).toLowerCase().replace(/[^a-z0-9_\u4e00-\u9fa5]+/gi, '_').replace(/^_+|_+$/g, '') || 'unknown')
  const readable = identity.join('_')
  return readable.length <= 240 ? readable : `${readable.slice(0, 230)}_${hashParts(parts)}`
}

function hashParts(parts) {
  let hash = 2166136261
  for (const part of parts) {
    for (const char of String(part ?? '')) {
      hash ^= char.codePointAt(0) || 0
      hash = Math.imul(hash, 16777619)
    }
  }
  return (hash >>> 0).toString(36)
}

/**
 * 归一化单个源字段 → MappingSource。
 * 输入兼容 {datasource_id, table_name, field_name} / {datasourceId, tableName, fieldName}。
 */
export function mappingSource(source = {}) {
  return {
    datasource_id: Number(source.datasource_id ?? source.datasourceId ?? 0),
    table_name: trim(source.table_name ?? source.tableName ?? source.table),
    field_name: trim(source.field_name ?? source.fieldName ?? source.field),
    ...(trim(source.field_type ?? source.fieldType ?? source.type) ? { field_type: trim(source.field_type ?? source.fieldType ?? source.type) } : {}),
    ...(trim(source.field_comment ?? source.fieldComment ?? source.comment) ? { field_comment: trim(source.field_comment ?? source.fieldComment ?? source.comment) } : {}),
  }
}

/**
 * 归一化目标属性 → MappingTarget。
 * 输入兼容 {class_name, attribute_name} / {className, attributeName}。
 */
export function mappingTarget(target = {}) {
  return {
    class_name: trim(target.class_name ?? target.className ?? target.entity_key ?? target.entityKey),
    attribute_name: trim(target.attribute_name ?? target.attributeName ?? target.attr_key ?? target.attrKey),
    ...(trim(target.attribute_alias ?? target.attributeAlias ?? target.alias) ? { attribute_alias: trim(target.attribute_alias ?? target.attributeAlias ?? target.alias) } : {}),
  }
}

function baseDefinition({ id, source, sourceFields, target, semanticMapping }) {
  return {
    id,
    source: source || mappingSource({}),
    source_fields: sourceFields || [],
    target,
    semantic_mapping: semanticMapping,
  }
}

/** ① 直连（1 源字段 → 1 属性）：direct / type_cast / date_format / enum_map 等转换方式。 */
export function buildDirectMapping({ source, target, mappingType = 'direct', extra = {} }) {
  return baseDefinition({
    id: mappingId('direct', source.datasource_id, source.table_name, source.field_name, target.class_name, target.attribute_name),
    source: mappingSource(source),
    target: mappingTarget(target),
    semanticMapping: {
      mapping_type: mappingType,
      confidence: 1,
      is_manual: true,
      source_lineage_type: 'direct',
      ...extra,
    },
  })
}

/** ② 合并（N 源字段 → 1 属性）：merge / concat / coalesce。 */
export function buildMergeMapping({ sources = [], target, mappingType = 'merge', separator = '', priority = [] }) {
  const normalizedSources = sources.map(mappingSource)
  const fields = priority.length ? priority : normalizedSources.map(item => `${item.table_name}.${item.field_name}`)
  return baseDefinition({
    id: mappingId('merge', target.class_name, target.attribute_name, mappingType),
    source: normalizedSources[0] || mappingSource({}),
    sourceFields: normalizedSources,
    target: mappingTarget(target),
    semanticMapping: {
      mapping_type: mappingType,
      confidence: 1,
      is_manual: true,
      source_lineage_type: 'merge',
      fields,
      ...(separator ? { separator } : {}),
    },
  })
}

/** ③ 拆分（1 源字段 → N 属性）：split，按 separator + index。 */
export function buildSplitMapping({ source, targets = [], separator = '' }) {
  return targets.map((target, index) => baseDefinition({
    id: mappingId('split', source.datasource_id, source.table_name, source.field_name, target.class_name, target.attribute_name, index),
    source: mappingSource(source),
    target: mappingTarget(target),
    semanticMapping: {
      mapping_type: 'split',
      confidence: 1,
      is_manual: true,
      source_lineage_type: 'split',
      separator,
      index,
    },
  }))
}

/** ④ 新建计算（0 源字段 → 1 属性）：compute / regex_extract / reference_enrich。 */
export function buildCreatedMapping({ target, mappingType = 'compute', extra = {} }) {
  return baseDefinition({
    id: mappingId('created', target.class_name, target.attribute_name, mappingType),
    target: mappingTarget(target),
    semanticMapping: {
      mapping_type: mappingType,
      confidence: 1,
      is_manual: true,
      source_lineage_type: 'created',
      ...extra,
    },
  })
}

/** 负向：忽略字段（技术字段不建模）。 */
export function buildIgnoreField({ source, reason = '技术字段，不建模' }) {
  return {
    id: mappingId('ignore', source.datasource_id, source.table_name, source.field_name),
    status: 'ignored',
    source: mappingSource(source),
    source_fields: [],
    // 字段级忽略是「无本体对象」的处置：target 用空对象而非 null（后端 MappingDefinition
    // 要求 target 必须是规范对象，class_name/attribute_name 为空字符串表示无归属）
    target: { class_name: '', attribute_name: '' },
    semantic_mapping: {
      mapping_type: 'field_ignore',
      confidence: 1,
      is_manual: true,
      source_lineage_type: 'direct',
      reasoning_summary: trim(reason),
      transform_description: t('该源字段已明确标记为忽略，不进入可执行映射规则。'),
    },
  }
}

/** 把一次批量操作翻译成一组 MappingDefinition（四模式 + 负向的入口收敛处）。 */
/**
 * 字段映射方式（**唯一清单**）：手动建模工作台与属性新增/编辑弹框共用。
 * 新增映射方式时改这里 + buildFieldMappingDefinitions + 后端契约，不要在页面里各抄一份下拉。
 */
/**
 * 字段映射方式说明（**唯一文案源**）：手动建模工作台与属性弹框共用，
 * 避免同一个方式在两处两种说法，也避免模型/用户看到互相矛盾的解释。
 */
export const fieldMappingModeDescriptions = {
  direct: t('直接把源字段值原样映射到目标属性（最常用）。'),
  type_cast: t('把源字段类型转成目标属性类型（如字符串→数字）。'),
  date_format: t('把源字段的日期/时间解析成目标日期类型。'),
  enum_map: t('把源字段的枚举值翻译成业务含义（如 A→有效）。'),
  null_normalize: t('把空串、None 等空值标记统一成空值。'),
  merge: t('把多个源字段拼成一个目标属性（用分隔符连接）。'),
  concat: t('把多个源字段首尾拼成一个目标属性（可不加分隔符）。'),
  coalesce: t('按字段顺序取第一个非空值（兜底取值）。'),
  split: t('把一个源字段按分隔符拆成多个目标属性。'),
  regex_extract: t('用正则表达式从源字段中提取内容。'),
  json_extract: t('从 JSON/半结构化字段里按键路径取值（如 $.user.name、items[0].id）；取到对象或数组时按 JSON 文本落库。'),
  lookup_map: t('按一张对照表把源值映射成目标值。'),
  expression: '用表达式计算目标值（如 upper({source})）。',
  ignore: t('标记该源字段不建模，跳过它。'),
  llm_structuring: t('用 AI 从文本抽取结构化字段（需要完整抽取契约，本页表单给不出）。'),
}

/**
 * 以**单个本体属性**为中心时无法表达的方式（属性弹框的字段映射页）：
 * 这些方式的目标不是"当前这一个属性"，或者需要额外的表/契约，硬放在本弹框会让人以为配了却没生效。
 * 值 = 为什么不支持 + 应该去哪里做（文案会直接展示给用户）。
 */
export const attributeEditorUnsupportedModes = {
  split: t('字段拆分是把一个源字段拆到多个本体属性，而本弹框的目标固定为当前属性，无法表达一拆多；请到「手动建模工作台 → 字段映射」里选择源字段后按段指定多个目标属性。'),
  // 文本结构化不是"目标不止一个属性"那么简单：后端契约（app/schemas/field_mapping.py
  // SemanticExtractionProfile）要求 eligibility_reason / sample_evidence /
  // rejected_alternatives / automation_policy / validation_policy 等建模阶段证据，
  // 简易表单编不出这些证据，硬配只会在保存时被后端拒绝。
  llm_structuring: t('文本结构化要落盘一份完整抽取契约（输出属性、抽取依据与样本证据、自动化与校验策略），证据来自建模阶段；本页表单编不出这些证据，配了也存不进。请在 AI 对话里让模型生成该文本结构化映射，或到「手动建模画布」配置抽取契约。'),
  lookup_map: t('查表映射需要指定外部对照表（表名与匹配列），本弹框只提供"源值→目标值"的枚举式输入，容易配出不对的结果；请到「手动建模工作台 → 字段映射」里配置对照表。'),
  ignore: t('「忽略」针对的是源字段（让它不参与建模），而本弹框以本体属性为中心，属性已经存在；请在数据来源结构画布里忽略该字段，或删除这个属性。'),
}

export const fieldMappingModeOptions = [
  { value: 'direct', label: t('直连（原样映射）') },
  { value: 'type_cast', label: t('类型转换') },
  { value: 'date_format', label: t('规范日期') },
  { value: 'enum_map', label: t('枚举映射') },
  { value: 'null_normalize', label: t('空值规范化') },
  { value: 'merge', label: t('合并多字段') },
  { value: 'concat', label: t('拼接多字段') },
  { value: 'coalesce', label: t('兜底取值') },
  { value: 'split', label: t('拆分字段') },
  { value: 'regex_extract', label: t('正则提取') },
  { value: 'json_extract', label: t('JSON 取值') },
  { value: 'lookup_map', label: t('查表映射') },
  { value: 'expression', label: t('表达式') },
  { value: 'ignore', label: t('忽略（不建模）') },
  { value: 'llm_structuring', label: t('文本结构化（AI 抽取）') },
]

export function fieldMappingModeLabel(mode = '') {
  const key = trim(mode)
  return fieldMappingModeOptions.find(option => option.value === key)?.label || key || t('字段映射')
}

/** 需要「多源字段」的映射方式（其余为单源） */
export const multiSourceMappingModes = ['merge', 'concat', 'coalesce']

/** 不需要目标属性/对象的映射方式（忽略字段、拆分由 targets 指定） */
export const targetlessMappingModes = ['ignore', 'split']

export function buildBatchFieldMappings(selection = {}) {
  const mode = trim(selection.mode || 'direct')
  const result = []
  const hasValue = (v) => v !== undefined && v !== null && v !== ''

  // 单源字段 → 单属性（带语义层结构化参数）
  if (['direct', 'type_cast', 'date_format', 'null_normalize', 'enum_map', 'lookup_map', 'expression', 'regex_extract', 'json_extract'].includes(mode)) {
    const extra = {}
    if (mode === 'enum_map') {
      extra.enum_mappings = selection.enumMappings || {}
      if (hasValue(selection.default)) extra.default = selection.default
    }
    if (mode === 'lookup_map') {
      extra.lookup = selection.lookup || {}
      if (hasValue(selection.default)) extra.default = selection.default
    }
    if (mode === 'expression') {
      extra.expression = selection.expression || ''
      if (hasValue(selection.description)) extra.transform_description = selection.description
    }
    if (mode === 'regex_extract') {
      extra.pattern = selection.pattern || ''
      if (hasValue(selection.group)) extra.group = Number(selection.group)
      if (hasValue(selection.default)) extra.default = selection.default
    }
    if (mode === 'json_extract') {
      // 半结构化取值（目标 ⑥）：路径是**必填**参数，缺路径编译不出可执行规则，
      // 后端会拒绝这条映射，所以这里宁可构造出空 path 让 canSave/校验拦住。
      extra.json_path = String(selection.jsonPath ?? selection.json_path ?? '').trim()
      if (selection.asJson ?? selection.as_json) extra.as_json = true
      if (hasValue(selection.default)) extra.default = selection.default
    }
    if (mode === 'date_format') {
      if (hasValue(selection.inputFormat)) extra.input_format = selection.inputFormat
      if (hasValue(selection.outputFormat)) extra.output_format = selection.outputFormat
    }
    if (mode === 'null_normalize') {
      if (hasValue(selection.emptyValues)) extra.empty_values = selection.emptyValues
    }
    for (const source of selection.sources || []) {
      result.push(buildDirectMapping({
        source,
        target: selection.target,
        mappingType: mode === 'direct' ? 'direct' : mode,
        extra: Object.keys(extra).length ? extra : (selection.extra || {}),
      }))
    }
  } else if (mode === 'merge' || mode === 'concat' || mode === 'coalesce') {
    result.push(buildMergeMapping({
      sources: selection.sources,
      target: selection.target,
      mappingType: mode,
      separator: selection.separator,
      priority: selection.priority,
    }))
  } else if (mode === 'split') {
    result.push(...buildSplitMapping({
      source: selection.source,
      targets: selection.targets,
      separator: selection.separator,
    }))
  } else if (mode === 'created' || mode === 'compute' || mode === 'reference_enrich') {
    result.push(buildCreatedMapping({
      target: selection.target,
      mappingType: mode === 'created' ? 'compute' : mode,
      extra: selection.extra,
    }))
  } else if (mode === 'llm_structuring') {
    for (const source of selection.sources || []) {
      result.push(buildDirectMapping({
        source,
        target: selection.target || null,
        mappingType: 'llm_structuring',
        extra: { llm_extraction_profile: selection.llmExtractionProfile || {} },
      }))
    }
  } else if (mode === 'ignore') {
    for (const source of selection.sources || []) {
      result.push(buildIgnoreField({ source, reason: selection.reason }))
    }
  }

  return result
}

/**
 * 按「映射方式」组装字段映射定义（**唯一实现**）。
 *
 * 手动建模工作台与属性新增/编辑弹框都必须走这里，不要在页面里各写一套 mode → 参数映射：
 * 两边一旦分叉，就会出现「同一映射方式在 A 能编译、在 B 被判缺参数」这类难查的 BUG。
 *
 * 支持的映射方式（与 UI 下拉一致）：
 *   direct / type_cast / date_format / null_normalize / enum_map / lookup_map /
 *   expression / regex_extract / json_extract / merge / concat / coalesce / split /
 *   ignore / llm_structuring
 *
 * 返回值为可直接提交给 `saveMappingDefinitions` 的 `mapping_definitions` 数组
 * （后端保存后会自动编译可执行映射规则并对中高风险规则跑一次样例试跑，前端不需要额外调用编译）。
 * 输入不足时返回空数组，由调用方提示用户补齐，不要提交半成品定义。
 */
export function buildFieldMappingDefinitions(selection = {}) {
  const mode = trim(selection.mode || 'direct')
  const single = selection.source || null
  const sources = (Array.isArray(selection.sources) && selection.sources.length)
    ? selection.sources
    : (single ? [single] : [])

  if (!['split', 'created', 'compute', 'reference_enrich'].includes(mode) && !sources.length) return []
  if (mode === 'split' && (!single || !(selection.targets || []).length)) return []

  return buildBatchFieldMappings({
    mode,
    sources,
    // split 走的是单源分支，必须把首个来源字段一并传下去（漏了会拿 undefined 去算 id）
    source: single || sources[0] || null,
    target: selection.target || null,
    targets: selection.targets || [],
    separator: selection.separator || '',
    priority: selection.priority || [],
    enumMappings: selection.enumMappings || {},
    lookup: selection.lookup || {},
    expression: selection.expression || '',
    description: selection.description || '',
    pattern: selection.pattern || '',
    group: selection.group,
    jsonPath: selection.jsonPath || selection.json_path || '',
    asJson: Boolean(selection.asJson ?? selection.as_json),
    default: selection.default,
    inputFormat: selection.inputFormat || '',
    outputFormat: selection.outputFormat || '',
    emptyValues: selection.emptyValues || '',
    reason: selection.reason || '',
    llmExtractionProfile: selection.llmExtractionProfile || null,
    extra: selection.extra || {},
  })
}
