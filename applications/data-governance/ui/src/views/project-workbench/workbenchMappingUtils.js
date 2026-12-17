import { t } from '@/i18n'
export const internalMappingRuleLabels = {
  direct: t('直接映射'),
  merge: t('多字段合并'),
  merged: t('多字段合并'),
  concat: t('多字段合并'),
  combine: t('多字段合并'),
  many_to_one: t('多字段合并'),
  coalesce: t('取值优先级'),
  split: t('字段拆分'),
  one_to_many: t('字段拆分'),
  clean: t('清洗字段'),
  cleanse: t('清洗字段'),
  standardize: t('标准化'),
  compute: t('计算生成属性'),
  expression: '计算表达式',
  transform: t('类型转换'),
  condition: t('条件规则'),
  conditional: t('条件规则'),
  classify: t('条件分类'),
  compound: t('多步处理'),
  created: t('新建属性'),
  new: t('新建属性'),
  identity: t('身份规则'),
  id: '身份规则',
  primary_key: t('主键生成规则'),
  type_cast: t('类型转换'),
  enum_map: t('枚举值转换'),
  enum_mapping: t('枚举值转换'),
  enum_merge: t('枚举值合并'),
  date_format: t('日期格式转换'),
  null_normalize: t('空值标准化'),
  regex_extract: t('正则提取'),
  json_extract: t('JSON 取值'),
  json_path: t('JSON 取值'),
  lookup_map: t('查表映射'),
  lookup: t('查表映射'),
  lookup_mapping: t('查表映射'),
  reference_enrich: t('关联补全'),
  field_ignore: t('忽略字段'),
  field_delete: t('忽略字段'),
  field_unresolved: t('待处理字段'),
  relationship_only: t('仅用于关系'),
  llm_structuring: t('文本结构化'),
  text_structuring: t('文本结构化'),
  priority: t('取值优先级'),
  script: '脚本规则',
}

export const mappingTypeFilterDefinitions = Object.freeze([
  { key: 'all', label: t('全部类型') },
  { key: 'direct', label: t('直接映射') },
  { key: 'identity', label: t('身份规则') },
  { key: 'merge', label: t('多字段合并') },
  { key: 'split', label: t('字段拆分') },
  { key: 'text_structuring', label: t('文本结构化') },
  { key: 'transform_clean', label: t('转换与清洗') },
  { key: 'compute_condition', label: t('计算与条件') },
  { key: 'lookup_relation', label: t('查表与关联补全') },
  { key: 'created', label: t('新建属性') },
  { key: 'other', label: t('其他规则') },
])

const mappingTypeFilterGroups = Object.freeze({
  merge: new Set(['merge', 'merged', 'concat', 'combine', 'many_to_one', 'coalesce', 'priority']),
  split: new Set(['split', 'one_to_many']),
  text_structuring: new Set(['llm_structuring', 'text_structuring']),
  transform_clean: new Set([
    'clean', 'cleanse', 'standardize', 'transform', 'type_cast', 'enum_map',
    'enum_mapping', 'enum_merge', 'date_format', 'null_normalize', 'regex_extract',
    'json_extract', 'json_path', 'compound',
  ]),
  compute_condition: new Set(['compute', 'expression', 'condition', 'conditional', 'classify', 'script']),
  lookup_relation: new Set(['lookup_map', 'lookup', 'lookup_mapping', 'reference_enrich', 'relationship_only']),
  created: new Set(['created', 'new']),
})

export function normalizeMappingTypeKey(value) {
  return String(value || '').trim().toLowerCase()
}

function ontologyClassSources(value = {}) {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return []
  return [value, value.payload, value.target, value.raw]
    .filter(item => item && typeof item === 'object' && !Array.isArray(item))
}

function firstOntologyClassValue(value, fields = []) {
  const sources = ontologyClassSources(value)
  for (const source of sources) {
    for (const field of fields) {
      const candidate = source[field]
      if (candidate !== undefined && candidate !== null && String(candidate).trim() !== '') {
        return String(candidate).trim()
      }
    }
  }
  return ''
}

/** Return the authoritative stable ontology class key when one is present. */
export function resolveOntologyClassKey(value = '') {
  if (typeof value === 'string' || typeof value === 'number') return String(value).trim()
  return firstOntologyClassValue(value, [
    'entity_key',
    'entityKey',
    'class_key',
    'classKey',
    'class_name',
    'className',
    'name_en',
    'name',
  ])
}

function resolveOntologyStableClassKey(value = '') {
  return firstOntologyClassValue(value, [
    'entity_key',
    'entityKey',
    'class_key',
    'classKey',
  ])
}

/**
 * Build match candidates for an ontology class. Stable keys are included first;
 * display names are retained for payloads produced before the stable key was exposed.
 */
export function ontologyClassIdentityCandidates(value = '') {
  const values = []
  const addValue = candidate => {
    const text = String(candidate ?? '').trim()
    if (!text) return
    const normalized = text.toLowerCase()
    if (!values.includes(normalized)) values.push(normalized)
    const compact = normalized.replace(/\s+/g, '')
    if (compact && !values.includes(compact)) values.push(compact)
  }

  if (typeof value === 'string' || typeof value === 'number') {
    addValue(value)
  } else {
    const sources = ontologyClassSources(value)
    for (const source of sources) {
      for (const field of [
        'entity_key',
        'entityKey',
        'class_key',
        'classKey',
        'class_name',
        'className',
        'name_en',
        'name',
      ]) {
        addValue(source[field])
      }
    }
  }
  return values
}

export function ontologyClassMatches(left = '', right = '') {
  const leftStable = resolveOntologyStableClassKey(left)
  const rightStable = resolveOntologyStableClassKey(right)
  if (leftStable && rightStable) {
    return leftStable.toLowerCase() === rightStable.toLowerCase()
  }
  const rightCandidates = new Set(ontologyClassIdentityCandidates(right))
  return ontologyClassIdentityCandidates(left).some(candidate => rightCandidates.has(candidate))
}

export function buildOntologyMappingTargetKeys(className = '', attributeName = '') {
  const classCandidates = ontologyClassIdentityCandidates(className)
  if (!classCandidates.length) return []
  return classCandidates.map(candidate => (
    `${candidate}::${normalizeMappingTargetAttributeName(candidate, attributeName).toLowerCase()}`
  ))
}

export function ontologyMappingTargetMatches(
  targetClass = '',
  targetAttribute = '',
  className = '',
  attributeName = '',
) {
  if (!ontologyClassMatches(targetClass, className)) return false
  const classCandidates = Array.from(new Set([
    ...ontologyClassIdentityCandidates(targetClass),
    ...ontologyClassIdentityCandidates(className),
  ]))
  const attributeCandidates = value => Array.from(new Set([
    String(value || '').trim().toLowerCase(),
    ...classCandidates.map(candidate => normalizeMappingTargetAttributeName(candidate, value).toLowerCase()),
  ].filter(Boolean)))
  const leftCandidates = attributeCandidates(targetAttribute)
  const rightCandidates = attributeCandidates(attributeName)
  const rightSet = new Set(rightCandidates)
  return leftCandidates.some(candidate => candidate && rightSet.has(candidate))
}

export function hasMeaningfulOntologyIdentityRule(value = {}) {
  const ruleFields = [
    'identity_rule',
    'identityRule',
    'primary_key_rule',
    'primaryKeyRule',
    'id_rule',
    'idRule',
  ]
  const directRuleFields = [
    'strategy',
    'expression',
    'id_expression',
    'source_key_fields',
    'sourceKeyFields',
    'primary_source_table',
    'primarySourceTable',
    'primary_key_fields',
    'primaryKeyFields',
    'namespace',
    'prefix',
    'delimiter',
    'hash_fields',
    'hashFields',
    'components',
    'template',
  ]
  const isObject = value && typeof value === 'object' && !Array.isArray(value)
  const hasMeaningfulValue = candidate => {
    if (candidate === undefined || candidate === null) return false
    if (Array.isArray(candidate)) return candidate.length > 0
    if (typeof candidate === 'object') return Object.keys(candidate).length > 0
    const text = String(candidate).trim()
    return Boolean(text && !['null', '{}', '[]'].includes(text.toLowerCase()))
  }
  if (!isObject) return hasMeaningfulValue(value)

  const nestedRules = ruleFields
    .filter(field => Object.prototype.hasOwnProperty.call(value, field))
    .map(field => value[field])
  if (nestedRules.length) return nestedRules.some(hasMeaningfulValue)

  // Source metadata such as source_table/source_field is mapping evidence, not
  // an ontology identity rule. Only explicit identity-rule fields are valid.
  return directRuleFields.some(field => hasMeaningfulValue(value[field]))
}

export function isOntologyIdentityAttribute(value = {}) {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return false
  const role = String(value.role || value.attribute_role || '').trim().toLowerCase()
  return Boolean(
    value.is_primary_key
      || value.primary_key
      || value.is_pk
      || ['identity', 'primary_key', 'primary-key'].includes(role)
      || hasMeaningfulOntologyIdentityRule(value)
  )
}

/** 仅在点号前缀与目标类一致时剥离类名，避免误改真实的带点属性名。 */
export function normalizeMappingTargetAttributeName(className = '', attributeName = '') {
  const normalizedClass = String(className || '').trim()
  const normalizedAttribute = String(attributeName || '').trim()
  if (!normalizedClass || !normalizedAttribute.includes('.')) return normalizedAttribute

  const separatorIndex = normalizedAttribute.indexOf('.')
  const prefix = normalizedAttribute.slice(0, separatorIndex).trim()
  const suffix = normalizedAttribute.slice(separatorIndex + 1).trim()
  if (!suffix || prefix.toLowerCase() !== normalizedClass.toLowerCase()) return normalizedAttribute
  return suffix
}

export function buildMappingTargetIdentity(className = '', attributeName = '') {
  const normalizedClass = String(className || '').trim()
  return {
    className: normalizedClass,
    attributeName: normalizeMappingTargetAttributeName(normalizedClass, attributeName),
  }
}

/**
 * 本体属性的**稳定键**（与映射定义 target.attribute_name 对齐的那一个）。
 *
 * 结构化图谱的属性同时带稳定键 `attr_key`（snake_case，如 `dialogue_id`）与展示名
 * `name`/`name_en`（驼峰，如 `DialogueID`）；而映射定义的 `target.attribute_name`
 * 始终用**稳定键**。任何按属性名去匹配映射定义的地方都必须先取稳定键，否则
 * 「DialogueID vs dialogue_id」这类差异会让已有映射被误判成「未配置 / 未绑定来源字段 / 规则缺失」。
 *
 * 2026-09-17：原先对象树、映射规则树、对象结构图各自维护这套取值顺序，详情浮框漏了稳定键
 * （用了 `attr.name || attr.attr_key`）导致同一属性在树上显示「直接映射」、在浮框里显示
 * 「未配置」。现在统一走本函数，禁止再各处自写 `attr.name || attr.attr_key`。
 */
export function resolveOntologyAttributeKey(attribute = {}, index = 0) {
  const value = attribute || {}
  const candidates = [
    value.attr_key,
    value.attribute_name,
    value.attributeName,
    value.key,
    value.name,
    value.name_en,
    value.display_name,
  ]
  for (const candidate of candidates) {
    const text = String(candidate ?? '').trim()
    if (text) return text
  }
  return `attr_${index + 1}`
}

/**
 * 给「已有本体（结构化图谱）」的 class/attribute 补上稳定唯一键 `candidate_key`。
 *
 * `candidate_key` 原本只是「候选建模」阶段的临时键，直接使用已落库本体时它是缺失的
 * （图谱 class 的键是 `entity_key`/`class_name`，属性是 `attr_key`/`name`）。
 * 缺失会造成两个真实故障（2026-09-18 手动建模工作台反馈）：
 *   ① 左侧对象列表所有行 `:key` 都是 undefined（Vue 重复 key），且 `activeEntityKey`
 *      拿到 undefined 后 `entities.find(e => e.candidate_key === undefined)` 永远命中第一个
 *      对象 —— 点任何一个对象，中间编辑区都还是第一个对象，看起来就是「选不中/切不过去」；
 *   ② 展开/收起、滚动定位这类按 key 记账的交互全部互相串。
 *
 * 同时保证同一个列表内 key 唯一（历史数据可能有重名 class），并保留对象/属性的原有字段。
 */
export function ensureEntityCandidateKeys(entities = []) {
  const list = Array.isArray(entities) ? entities : []
  const usedKeys = new Set()
  return list.map((entity, index) => {
    if (!entity || typeof entity !== 'object' || Array.isArray(entity)) return entity
    const attributes = Array.isArray(entity.attributes)
      ? entity.attributes.map((attribute, attributeIndex) => {
        if (!attribute || typeof attribute !== 'object' || Array.isArray(attribute)) return attribute
        const existingAttributeKey = String(attribute.candidate_key || '').trim()
        if (existingAttributeKey) return attribute
        return {
          ...attribute,
          candidate_key: `attr_${resolveOntologyAttributeKey(attribute, attributeIndex)}_${attributeIndex}`,
        }
      })
      : entity.attributes

    const existingKey = String(entity.candidate_key || '').trim()
    const baseKey = existingKey
      || `ent_${resolveOntologyClassKey(entity) || `unresolved_${index + 1}`}`
    let candidateKey = baseKey
    let suffix = 1
    while (usedKeys.has(candidateKey)) {
      suffix += 1
      candidateKey = `${baseKey}_${suffix}`
    }
    usedKeys.add(candidateKey)
    return { ...entity, candidate_key: candidateKey, attributes }
  })
}

export function normalizeRuleCanvasStepShape(step = {}, index = 0) {
  const params = step.params ?? step.stepParams ?? step.step_params ?? {}
  return {
    id: step.id || step.node_key || step.step_key || '',
    name: step.name || step.title || step.step_name || t('规则步骤 {0}', [index + 1]),
    type: step.type || step.rule_type || step.transform_type || step.step_type || 'expression',
    description: step.description || step.summary || step.step_description || '',
    expression: step.expression || step.script || '',
    params: typeof params === 'object' && params && !Array.isArray(params) ? params : {},
    enabled: step.enabled !== false,
  }
}

function firstPresentSourceValue(...values) {
  return values.find(value => (
    value !== undefined
    && value !== null
    && String(value).trim() !== ''
  )) ?? ''
}

export function normalizeRuleCanvasStructuredSourceFields(sourceRef = {}, fallbackFields = []) {
  const fields = Array.isArray(sourceRef?.fields) ? sourceRef.fields : []
  const normalized = fields
    .map(field => {
      if (!field || typeof field !== 'object' || Array.isArray(field)) return null
      const datasourceId = firstPresentSourceValue(
        field.datasourceId,
        field.datasource_id,
        sourceRef.datasourceId,
        sourceRef.datasource_id,
      )
      const datasourceName = firstPresentSourceValue(
        field.datasourceName,
        field.datasource_name,
        sourceRef.datasourceName,
        sourceRef.datasource_name,
      )
      const tableName = firstPresentSourceValue(
        field.tableName,
        field.table_name,
        field.table,
        sourceRef.tableName,
        sourceRef.table_name,
        sourceRef.table,
      )
      const fieldName = firstPresentSourceValue(field.fieldName, field.field_name, field.field, field.name)
      const fieldType = firstPresentSourceValue(field.fieldType, field.field_type, field.type)
      const fieldComment = firstPresentSourceValue(field.fieldComment, field.field_comment, field.comment, field.label)
      return {
        ...field,
        datasourceId,
        datasource_id: datasourceId,
        datasourceName,
        datasource_name: datasourceName,
        tableName,
        table_name: tableName,
        fieldName,
        field_name: fieldName,
        fieldType,
        field_type: fieldType,
        fieldComment,
        field_comment: fieldComment,
      }
    })
    .filter(field => field?.fieldName)
  return normalized.length ? normalized : (Array.isArray(fallbackFields) ? fallbackFields : [])
}

export function resolveRuleCanvasLlmInputFields(params = {}) {
  const inputFields = Array.isArray(params?.input_fields) ? params.input_fields.filter(Boolean) : []
  if (inputFields.length) return inputFields
  return Array.isArray(params?.input_refs) ? params.input_refs.filter(Boolean) : []
}

export function normalizeRuleCanvasOutputContractField(field = {}, index = 0, targetClass = '') {
  if (!field || typeof field !== 'object') return null
  const attribute = normalizeMappingTargetAttributeName(targetClass, field.attribute || '')
  if (!String(attribute).trim()) return null
  return {
    id: field.id || `structuring-output-contract-${index}`,
    attribute,
    label: field.label || '',
    type: field.type || 'string',
    required: field.required !== false,
    evidenceRequired: field.evidence_required !== false,
    enumValues: normalizeRuleCanvasValueDomain(field.enum_values),
    extractionInstruction: field.extraction_instruction || '',
    evidenceCriteria: field.evidence_criteria || '',
    valueScope: field.value_scope || '',
  }
}

export function normalizeRuleCanvasOutputContractFields(contract = {}) {
  if (!contract || typeof contract !== 'object' || Array.isArray(contract) || !Array.isArray(contract.fields)) return []
  const targetClass = contract.target_class || contract.targetClass || ''
  return contract.fields
    .map((field, index) => normalizeRuleCanvasOutputContractField(field, index, targetClass))
    .filter(Boolean)
}

/** Resolve a mapping's display type from the rule projection and semantic mapping. */
export function resolveMappingDefinitionType(definition = {}) {
  const raw = definition.rawDefinition || definition.raw || definition
  const semantic = raw.semantic_mapping || definition.semanticMapping || {}
  const ir = raw._mapping_ir || definition.mappingIr || {}
  const steps = [
    ...(Array.isArray(definition.ruleSteps) ? definition.ruleSteps : []),
    ...(Array.isArray(definition.ruleCanvasNodes) ? definition.ruleCanvasNodes : []),
    ...(Array.isArray(ir.execution_plan) ? ir.execution_plan : []),
  ]
  if (steps.some(step => {
    const type = String(step?.type || step?.node_subtype || '').trim().toLowerCase()
    return type === 'llm_structuring'
  })) return 'llm_structuring'
  return normalizeMappingTypeKey(
    definition.rule_mapping_type
      || definition.ruleMappingType
      || definition.mapping_type
      || definition.mappingType
      || raw.rule_mapping_type
      || raw.mapping_type
      || raw.mappingType
      || semantic.mapping_type
      || 'direct',
  ) || 'direct'
}

function normalizeRuleCanvasValueDomain(value) {
  if (Array.isArray(value)) return value.map(item => String(item).trim()).filter(Boolean)
  if (typeof value !== 'string') return []
  return value.split(/[,，、|]/).map(item => item.trim()).filter(Boolean)
}

export function isInternalMappingRuleToken(value) {
  const text = normalizeMappingTypeKey(value)
  return Boolean(text && internalMappingRuleLabels[text])
}

export function isUserFacingMappingRule(value) {
  const text = String(value || '').trim()
  return Boolean(text && !isInternalMappingRuleToken(text))
}

export function mappingTypeDisplayLabel(type, fallback = t('字段映射')) {
  const text = normalizeMappingTypeKey(type)
  return internalMappingRuleLabels[text] || fallback
}

export function mappingTypeFilterLabel(key) {
  return mappingTypeFilterDefinitions.find(item => item.key === String(key || '').trim())?.label || t('其他规则')
}

export function resolveMappingTypeFilterKey(definition = {}, attribute = {}) {
  const presentation = definition?.mappingType !== undefined && definition?.statusKey !== undefined
    ? definition
    : resolveMappingPresentation(definition, attribute)
  if (presentation.isIdentity) return 'identity'
  if (!presentation.hasMapping && !presentation.hasExecutableRule) return ''
  const type = normalizeMappingTypeKey(presentation.mappingType || resolveMappingDefinitionType(definition))
  if (type === 'direct') return 'direct'
  for (const [filterKey, values] of Object.entries(mappingTypeFilterGroups)) {
    if (values.has(type)) return filterKey
  }
  return type ? 'other' : 'direct'
}

export function firstUserFacingMappingRule(candidates = []) {
  return candidates.find(value => isUserFacingMappingRule(value)) || ''
}

/**
 * Resolve the single user-facing mapping presentation used by the workbench.
 * Mapping type and execution status are separate: a direct mapping can still
 * be missing an executable rule, and source-field metadata alone never turns
 * an ordinary attribute into an identity rule.
 */
export function resolveMappingPresentation(mapping = null, attribute = {}) {
  const hasMapping = Boolean(
    mapping
      && typeof mapping === 'object'
      && !Array.isArray(mapping)
      && Object.keys(mapping).length,
  )
  const mappingType = resolveMappingDefinitionType(mapping || {})
  const raw = mapping?.rawDefinition || mapping?.raw || mapping || {}
  const ruleCanvasStatus = normalizeMappingTypeKey(
    mapping?.ruleCanvasStatus
      || mapping?.rule_canvas_status
      || raw.ruleCanvasStatus
      || raw.rule_canvas_status,
  )
  const ruleIrStatus = normalizeMappingTypeKey(
    mapping?.ruleIrStatus
      || mapping?.rule_ir_status
      || raw.ruleIrStatus
      || raw.rule_ir_status,
  )
  const explicitExecutable = mapping?.hasExecutableRule === true
    || mapping?.has_executable_rule === true
    || (['ready', 'published'].includes(ruleCanvasStatus)
      && ['ready', 'published'].includes(ruleIrStatus))
  const identityEvidence = hasMeaningfulOntologyIdentityRule(attribute)
    || hasMeaningfulOntologyIdentityRule(mapping)
  const isIdentity = isOntologyIdentityAttribute(attribute)
    || ['identity', 'id', 'primary_key'].includes(mappingType)
  const hasExecutableRule = Boolean(explicitExecutable || (isIdentity && identityEvidence))
  // 源字段被明确标记为忽略（field_ignore/field_delete 或 ignored 状态）：
  // 视为有意不映射，展示为「已忽略」，不再报“规则缺失/待补映射”
  const ignoredMapping = ['field_ignore', 'field_delete'].includes(mappingType)
    || ['ignored', 'deleted', 'rejected'].includes(
      normalizeMappingTypeKey(mapping?.status || raw.status || ''),
    )

  let statusKey = 'empty'
  if (ignoredMapping && hasMapping) {
    statusKey = 'ignored'
  } else if (hasExecutableRule) {
    statusKey = isIdentity ? 'identity' : mappingType === 'direct' ? 'direct' : 'configured'
  } else if (hasMapping) {
    statusKey = ruleCanvasStatus === 'draft' ? 'incomplete' : 'missing'
  } else if (isIdentity && identityEvidence) {
    statusKey = 'identity'
  }

  const mappingTypeLabel = mappingTypeDisplayLabel(
    isIdentity ? 'identity' : mappingType,
    t('字段映射'),
  )
  const statusLabels = {
    empty: t('未配置'),
    missing: isIdentity ? t('待生成身份规则') : t('待生成执行规则'),
    incomplete: t('配置不完整'),
    ignored: t('已忽略'),
    direct: t('直接映射'),
    identity: t('身份规则'),
    configured: mappingTypeLabel || t('已配置规则'),
  }

  return {
    mappingType,
    mappingTypeLabel,
    statusKey,
    statusLabel: statusLabels[statusKey] || t('未配置'),
    iconType: statusKey === 'identity'
      ? 'identity'
      : statusKey === 'ignored'
        ? 'ignored'
        : ['missing', 'incomplete'].includes(statusKey)
        ? 'missing'
        : statusKey === 'empty'
          ? 'empty'
          : statusKey === 'direct'
            ? 'direct'
            : 'rule',
    isIdentity,
    hasMapping,
    hasExecutableRule,
  }
}

function resolveRuleCanvasMappingTarget(definition = {}) {
  const raw = definition?.rawDefinition || definition?.raw || definition || {}
  const target = raw.target && typeof raw.target === 'object' ? raw.target : {}
  return buildMappingTargetIdentity(
    definition?.targetClass
      || definition?.className
      || target.entity_key
      || target.entityKey
      || target.class_name
      || target.className
      || '',
    definition?.targetAttribute
      || definition?.attributeName
      || target.attribute_name
      || target.attributeName
      || '',
  )
}

export function summarizeRuleCanvasCoverage(ontologyClasses = [], mappingDefinitions = []) {
  const mappings = Array.isArray(mappingDefinitions) ? mappingDefinitions : []
  const targets = []
  for (const ontologyClass of Array.isArray(ontologyClasses) ? ontologyClasses : []) {
    const className = resolveOntologyClassKey(ontologyClass)
    if (!className) continue
    const attributes = ontologyClass?.attributes || ontologyClass?.fields || ontologyClass?.properties || []
    for (const attribute of Array.isArray(attributes) ? attributes : []) {
      const attributeName = attribute?.attr_key
        || attribute?.name
        || attribute?.name_en
        || attribute?.attributeName
        || attribute?.attribute_name
        || ''
      if (!attributeName) continue
      targets.push({ className, attributeName, attribute })
    }
  }

  const mappingForTarget = target => mappings.find(definition => {
    const candidate = resolveRuleCanvasMappingTarget(definition)
    return ontologyMappingTargetMatches(
      candidate.className,
      candidate.attributeName,
      target.className,
      target.attributeName,
    )
  }) || null
  const presentations = targets.map(target => {
    const mapping = mappingForTarget(target)
    return {
      mapping,
      presentation: resolveMappingPresentation(mapping, target.attribute),
    }
  })
  const fallbackPresentations = mappings.map(mapping => ({
    mapping,
    presentation: resolveMappingPresentation(mapping),
  }))
  const effectivePresentations = targets.length ? presentations : fallbackPresentations
  const executablePresentations = effectivePresentations.filter(item => item.presentation.hasExecutableRule)
  const ignoredPresentations = effectivePresentations.filter(item => item.presentation.statusKey === 'ignored')
  // 生成规则能不能补上的两类缺口（门禁强度 A 用）：
  //   generatable —— 已有字段映射、但还没有可执行规则（missing/incomplete）→ 确定性编译能补；
  //   needsSource —— 属性压根没有来源字段（empty）→ 编译看不见它，点了也没用，要去补字段映射。
  const generatablePresentations = effectivePresentations.filter(item => ['missing', 'incomplete'].includes(String(item.presentation.statusKey || '')))
  const needsSourcePresentations = effectivePresentations.filter(item => item.presentation.statusKey === 'empty')
  const complexRuleCount = executablePresentations.filter(item => {
    const mappingType = normalizeMappingTypeKey(item.presentation.mappingType)
    return mappingType !== 'direct' && mappingType !== 'identity'
  }).length
  const targetAttributeCount = targets.length || mappings.length
  const executableRuleCount = executablePresentations.length
  const ignoredCount = ignoredPresentations.length

  return {
    mappingCount: mappings.length,
    targetAttributeCount,
    executableRuleCount,
    ignoredCount,
    // 统一口径：待生成只统计真正未处置的属性，已忽略属性不产生缺口。
    pendingRuleCount: Math.max(0, targetAttributeCount - executableRuleCount - ignoredCount),
    complexRuleCount,
    generatableCount: generatablePresentations.length,
    needsSourceCount: needsSourcePresentations.length,
  }
}
