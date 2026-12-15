import { t } from '@/i18n'
export const ATTRIBUTE_CONTRACT_VERSION = 'attribute_contract/v1'

const STRING_TYPES = new Set(['varchar', 'text', 'string'])
const NUMERIC_TYPES = new Set(['int', 'integer', 'bigint', 'double', 'float', 'number', 'decimal'])
const TEMPORAL_TYPES = new Set(['date', 'timestamp', 'datetime'])
const GENERATION_STRATEGY_LABELS = Object.freeze({
  enum_choice: t('从允许值中选择'),
  template_sequence: t('按序号生成'),
  uniform: t('在范围内随机生成'),
  boolean_weighted: t('按比例生成真假值'),
})

export function canonicalAttributeDataType(value) {
  const type = String(value || '').trim().toLowerCase()
  const aliases = {
    string: 'varchar',
    integer: 'int',
    float: 'double',
    number: 'double',
    datetime: 'timestamp',
    bool: 'boolean',
  }
  return aliases[type] || type
}

function clone(value) {
  if (value === undefined) return undefined
  return JSON.parse(JSON.stringify(value))
}

function hasValue(value) {
  return value !== null && value !== undefined && value !== ''
}

function comparableValue(value, dataType) {
  if (!hasValue(value)) return null
  if (visibleConstraintFields(dataType).numeric) return Number(value)
  return String(value)
}

/**
 * Normalize an enum item before it reaches the contract payload.  The editor
 * accepts comma/newline separated input, but keeps the stored value aligned
 * with the selected attribute type so duplicate values cannot be added under
 * different textual representations (for example `1` and `"1"`).
 */
export function normalizeAttributeEnumValue(value, dataType = '') {
  if (!hasValue(value)) return null
  const raw = String(value).trim()
  if (!raw) return null
  const visible = visibleConstraintFields(dataType)
  if (visible.numeric) {
    const parsed = Number(raw)
    return Number.isFinite(parsed) ? parsed : null
  }
  if (visible.boolean) {
    const normalized = raw.toLowerCase()
    if (['true', '1', 'yes', 'y', '是', '真'].includes(normalized)) return true
    if (['false', '0', 'no', 'n', '否', '假'].includes(normalized)) return false
    return null
  }
  return raw
}

export function appendAttributeEnumValues(existing = [], draft = '', dataType = '') {
  const current = []
  const seen = new Set()
  const append = value => {
    const normalized = normalizeAttributeEnumValue(value, dataType)
    if (normalized === null) return
    const key = `${typeof normalized}:${String(normalized)}`
    if (seen.has(key)) return
    seen.add(key)
    current.push(normalized)
  }
  ;(Array.isArray(existing) ? existing : []).forEach(append)
  String(draft || '')
    .split(/[,，;；\n\r]+/)
    .forEach(append)
  return current
}

export function hydrateAttributeContractForm(attribute = {}) {
  const constraints = attribute.constraint_spec || {}
  const generation = attribute.generation_spec || {}
  const enumValues = Array.isArray(constraints.enum)
    ? constraints.enum
    : Array.isArray(constraints.enum?.values)
      ? constraints.enum.values
      : []
  return {
    allowNull: constraints.null_policy?.allowed ?? attribute.nullable ?? !attribute.required,
    unique: Boolean(constraints.cardinality?.unique),
    enumValues: clone(enumValues) || [],
    enumDictionary: clone(constraints.enum_dictionary),
    enumInput: '',
    min: constraints.range?.min ?? null,
    max: constraints.range?.max ?? null,
    minInclusive: constraints.range?.min_inclusive ?? true,
    maxInclusive: constraints.range?.max_inclusive ?? true,
    minLength: constraints.physical?.min_length ?? null,
    // Preserve imported governance evidence and existing hidden metadata on unrelated edits.
    constraintExtensions: Object.fromEntries(Object.entries(clone(constraints)).filter(
      ([key]) => !['schema_version', 'null_policy', 'cardinality', 'enum', 'enum_dictionary', 'range', 'format', 'physical'].includes(key),
    )),
    physicalExtensions: Object.fromEntries(Object.entries(clone(constraints.physical || {})).filter(
      ([key]) => !['min_length', 'max_length'].includes(key),
    )),
    maxLength: constraints.physical?.max_length ?? null,
    pattern: constraints.format?.pattern || '',
    strategy: generation.strategy || '',
    template: generation.template || '',
    nullRate: generation.null_rate ?? 0,
    trueRate: generation.true_rate ?? 0.5,
    candidateValues: clone(generation.candidate_values || generation.value_pool || []) || [],
  }
}

export function visibleConstraintFields(dataType) {
  const type = String(dataType || '').trim().toLowerCase()
  return {
    string: STRING_TYPES.has(type),
    numeric: NUMERIC_TYPES.has(type),
    temporal: TEMPORAL_TYPES.has(type),
    boolean: type === 'boolean' || type === 'bool',
  }
}

function formatPercent(value) {
  const number = Number(value)
  if (!Number.isFinite(number)) return ''
  return `${Math.round(number * 100)}%`
}

function formatBoundary(value, inclusive, side) {
  if (!hasValue(value)) return ''
  const prefix = side === 'min' ? (inclusive ? t('不小于') : t('大于')) : (inclusive ? t('不大于') : t('小于'))
  return `${prefix} ${value}`
}

/**
 * Convert the persisted contract object into a compact business-facing summary.
 * Storage keys remain available to the API and editor, but never become the
 * primary explanation shown beside an AI suggestion.
 */
export function formatAttributeContractSummary(form = {}, dataType = '') {
  const visible = visibleConstraintFields(dataType)
  const parts = [form.allowNull ? t('允许空值') : t('不允许空值')]
  if (form.unique) parts.push(t('值不重复'))

  const enumValues = (Array.isArray(form.enumValues) ? form.enumValues : [])
    .map(value => String(value).trim())
    .filter(Boolean)
  if (enumValues.length) {
    const shown = enumValues.slice(0, 5).join('、')
    parts.push(t('允许值：{0}{1}', [shown, enumValues.length > 5 ? t('等') : '']))
  }

  if (visible.numeric || visible.temporal) {
    const boundaries = [
      formatBoundary(form.min, form.minInclusive !== false, 'min'),
      formatBoundary(form.max, form.maxInclusive !== false, 'max'),
    ].filter(Boolean)
    if (boundaries.length) parts.push(t('取值范围：{0}', [boundaries.join('，')]))
  }

  if (visible.string) {
    const lengths = []
    if (hasValue(form.minLength)) lengths.push(t('至少 {0} 个字符', [form.minLength]))
    if (hasValue(form.maxLength)) lengths.push(t('最多 {0} 个字符', [form.maxLength]))
    if (lengths.length) parts.push(t('长度：{0}', [lengths.join('，')]))
    if (String(form.pattern || '').trim()) parts.push(t('已设置格式要求'))
  }

  const strategy = String(form.strategy || '').trim()
  if (strategy) parts.push(GENERATION_STRATEGY_LABELS[strategy] || t('按类型默认方式生成'))
  if (form.allowNull && Number(form.nullRate || 0) > 0) {
    parts.push(t('约 {0} 为空', [formatPercent(form.nullRate)]))
  }
  if (visible.boolean && hasValue(form.trueRate)) {
    parts.push(t('真值约占 {0}', [formatPercent(form.trueRate)]))
  }
  return parts.join('；')
}

export function incompatibleConstraintFields(form = {}, fromType, toType) {
  const from = visibleConstraintFields(fromType)
  const to = visibleConstraintFields(toType)
  const fields = []
  if ((form.enumValues || []).length && JSON.stringify(from) !== JSON.stringify(to)) fields.push('enum')
  if ((hasValue(form.min) || hasValue(form.max)) && !(to.numeric || to.temporal)) fields.push('range')
  if ((hasValue(form.minLength) || hasValue(form.maxLength)) && !to.string) fields.push('physical')
  if (String(form.pattern || '').trim() && !to.string) fields.push('format')
  if (String(form.template || '').trim() && !to.string) fields.push('template')
  if (String(form.strategy || '') === 'boolean_weighted' && !to.boolean) fields.push('strategy')
  return [...new Set(fields)]
}

export function clearIncompatibleConstraints(form = {}, dataType) {
  const next = { ...form }
  if (next.physicalExtensions && !allowsWriteRole(next.physicalExtensions.postgresql_write_role, dataType)) {
    next.physicalExtensions = { ...next.physicalExtensions }
    delete next.physicalExtensions.postgresql_write_role
  }
  const visible = visibleConstraintFields(dataType)
  if (!(visible.numeric || visible.temporal)) {
    next.min = null
    next.max = null
    next.minInclusive = true
    next.maxInclusive = true
  }
  if (!visible.string) {
    next.minLength = null
    next.maxLength = null
    next.pattern = ''
    next.template = ''
  }
  if (!visible.boolean) next.trueRate = 0.5
  return next
}

function allowsWriteRole(role, dataType) {
  if (!role) return true
  const type = canonicalAttributeDataType(dataType)
  if (role === 'logical_delete') return type === 'boolean'
  if (role === 'sync_revision') return ['int', 'bigint'].includes(type)
  return ['stable_uuid', 'write_origin'].includes(role) && ['text', 'varchar'].includes(type)
}

export function validateAttributeContractForm(form = {}, dataType = '') {
  const errors = []
  const minimum = comparableValue(form.min, dataType)
  const maximum = comparableValue(form.max, dataType)
  if (minimum !== null && maximum !== null && minimum > maximum) {
    errors.push(t('最小值不能大于最大值'))
  }
  if (!form.allowNull && Number(form.nullRate || 0) > 0) {
    errors.push(t('禁止空值时空值率必须为 0'))
  }
  if (Number(form.nullRate || 0) < 0 || Number(form.nullRate || 0) > 1) {
    errors.push(t('空值率必须在 0 到 1 之间'))
  }
  if (hasValue(form.minLength) && hasValue(form.maxLength) && Number(form.minLength) > Number(form.maxLength)) {
    errors.push(t('最小长度不能大于最大长度'))
  }
  const dictionary = form.enumDictionary
  if (dictionary?.items?.length) {
    const allowed = typedEnumValues(form.enumValues, dataType)
    if (allowed.length) {
      const dictionaryValues = new Set(dictionary.items.map(item => item.value))
      if (dictionary.items.some(item => !allowed.includes(item.value))) {
        errors.push(t('枚举字典包含不在允许值中的编码'))
      } else if (dictionary.completeness === 'confirmed' && allowed.some(value => !dictionaryValues.has(value))) {
        errors.push(t('已确认完整的枚举字典必须覆盖所有允许值'))
      }
    }
    const type = canonicalAttributeDataType(dataType)
    const invalidType = dictionary.items.some(({ value }) => {
      if (type === 'boolean') return typeof value !== 'boolean'
      if (['int', 'bigint'].includes(type)) return !Number.isInteger(value)
      if (['double', 'decimal'].includes(type)) return !Number.isFinite(value)
      return typeof value !== 'string'
    })
    if (invalidType) errors.push(t('枚举字典的编码类型必须与属性类型一致'))
  }
  if (String(form.pattern || '').trim()) {
    try {
      new RegExp(form.pattern)
    } catch {
      errors.push(t('正则格式无效'))
    }
  }
  return errors
}

function typedEnumValues(values, dataType) {
  const visible = visibleConstraintFields(dataType)
  return (values || []).map(value => {
    if (visible.numeric) return Number(value)
    if (visible.boolean) return value === true || String(value).toLowerCase() === 'true'
    return value
  })
}

export function buildAttributeContractPayload(form = {}, dataType = '') {
  const visible = visibleConstraintFields(dataType)
  const constraintSpec = {
    ...clone(form.constraintExtensions || {}),
    schema_version: ATTRIBUTE_CONTRACT_VERSION,
    null_policy: { allowed: Boolean(form.allowNull) },
    cardinality: { unique: Boolean(form.unique) },
  }
  if ((form.enumValues || []).length) {
    constraintSpec.enum = typedEnumValues(form.enumValues, dataType)
  }
  if (form.enumDictionary !== undefined) {
    constraintSpec.enum_dictionary = clone(form.enumDictionary)
  }
  if ((visible.numeric || visible.temporal) && (hasValue(form.min) || hasValue(form.max))) {
    constraintSpec.range = {
      min: hasValue(form.min) ? comparableValue(form.min, dataType) : null,
      max: hasValue(form.max) ? comparableValue(form.max, dataType) : null,
      min_inclusive: Boolean(form.minInclusive),
      max_inclusive: Boolean(form.maxInclusive),
    }
  }
  if (visible.string && (hasValue(form.minLength) || hasValue(form.maxLength))) {
    constraintSpec.physical = {
      ...(hasValue(form.minLength) ? { min_length: Number(form.minLength) } : {}),
      ...(hasValue(form.maxLength) ? { max_length: Number(form.maxLength) } : {}),
    }
  }
  if (visible.string && String(form.pattern || '').trim()) {
    constraintSpec.format = { kind: 'regex', pattern: String(form.pattern).trim() }
  }

  if (Object.keys(form.physicalExtensions || {}).length) {
    constraintSpec.physical = { ...clone(form.physicalExtensions), ...constraintSpec.physical }
  }
  const generationSpec = {}
  if (String(form.strategy || '').trim()) {
    generationSpec.schema_version = ATTRIBUTE_CONTRACT_VERSION
    generationSpec.strategy = String(form.strategy).trim()
    generationSpec.null_rate = Number(form.nullRate || 0)
    if (visible.string && String(form.template || '').trim()) generationSpec.template = String(form.template).trim()
    if (visible.boolean) generationSpec.true_rate = Number(form.trueRate ?? 0.5)
    if ((form.candidateValues || []).length) generationSpec.candidate_values = clone(form.candidateValues)
  }
  return {
    nullable: Boolean(form.allowNull),
    required: !Boolean(form.allowNull),
    constraint_spec: constraintSpec,
    generation_spec: generationSpec,
  }
}

export function buildWorkbenchAttributePayload(form, contractForm) {
  const contract = buildAttributeContractPayload(contractForm, form.type)
  return {
    name: form.name,
    alias: form.alias,
    type: form.type,
    is_pk: form.is_pk,
    nullable: contract.nullable,
    constraint_spec: contract.constraint_spec,
    generation_spec: contract.generation_spec,
    description: form.description,
    enabled: form.enabled !== false,
  }
}

export function applyAttributeContractSuggestion(form = {}, suggestion = {}) {
  return {
    ...clone(form),
    ...clone(suggestion.proposed || suggestion.suggested || {}),
  }
}
