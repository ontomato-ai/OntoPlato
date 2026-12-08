import { t } from '@/i18n'
function clone(value) {
  if (value === undefined) return undefined
  return JSON.parse(JSON.stringify(value))
}

export function isCapabilityValueEmpty(value) {
  if (value === undefined || value === null) return true
  if (typeof value === 'string') return !value.trim()
  if (Array.isArray(value)) return value.length === 0
  if (typeof value === 'object') return Object.keys(value).length === 0
  return false
}

export function isCapabilityAnchorReady(capability) {
  const values = capability && typeof capability === 'object' ? capability : {}
  const anchor = values.capability_anchor && typeof values.capability_anchor === 'object'
    ? values.capability_anchor
    : {}
  const refs = value => Array.isArray(value) && value.some(item => {
    if (typeof item === 'string') return item.trim().length > 0
    return item && typeof item === 'object' && String(item.ref || item.label || '').trim().length > 0
  })
  const implementation = anchor.implementation_ref && typeof anchor.implementation_ref === 'object'
    ? anchor.implementation_ref
    : {}
  const verification = String(anchor.verification?.status || '').trim().toLowerCase()
  const hasImplementationLocator = [
    implementation.key,
    implementation.provider_key,
    implementation.tool_key,
    implementation.version_id,
    implementation.function_version_id,
    implementation.content_hash,
  ].some(value => String(value ?? '').trim().length > 0)
  // 生效口径：业务问题（intent）与业务材料（evidence）属于发布完整度，
  // 不再阻塞生效；生效只要求对象语义、实现定位与验证通过。
  return refs(anchor.semantic_refs)
    && hasImplementationLocator
    && ['passed', 'verified'].includes(verification)
}

const PROVIDER_KEY_PATTERN = /^[a-z][a-z0-9_]{2,99}$/
const UNSAFE_PATH_ESCAPE_PATTERN = /%(?:2f|5c|2e)/i
const FORBIDDEN_BINDING_HEADERS = new Set([
  'authorization',
  'cookie',
  'host',
  'proxy-authorization',
  'x-api-key',
])
const STRUCTURED_BINDING_FIELDS = ['headers', 'query', 'body', 'response', 'input_mapping']

function isOptionalJsonObject(value) {
  return value === undefined
    || value === null
    || value === ''
    || (typeof value === 'object' && !Array.isArray(value))
}

export function isCompleteExecutionBinding(binding, capabilityKind = 'action') {
  if (!binding || typeof binding !== 'object' || Array.isArray(binding)) return false

  const datasourceId = binding.datasource_id
  const numericDatasourceId = typeof datasourceId === 'string' && /^\d+$/.test(datasourceId.trim())
    ? Number(datasourceId.trim())
    : datasourceId
  if (!Number.isInteger(numericDatasourceId) || numericDatasourceId <= 0) return false

  const providerKey = String(binding.provider_key || '').trim().toLowerCase()
  if (!PROVIDER_KEY_PATTERN.test(providerKey)) return false

  const kind = capabilityKind === 'function' ? 'function' : 'action'
  const method = String(binding.method || '').trim().toUpperCase()
  const allowedMethods = kind === 'function' ? new Set(['GET']) : new Set(['POST', 'PUT', 'PATCH'])
  if (!allowedMethods.has(method)) return false

  const path = String(binding.path || binding.resource_path || '').trim()
  if (!path || !path.startsWith('/') || path.startsWith('//')) return false
  if (path.includes('\\') || path.includes('?') || path.includes('#')) return false
  if ([...path].some(character => character.charCodeAt(0) < 0x20)) return false
  if (UNSAFE_PATH_ESCAPE_PATTERN.test(path)) return false
  if (path.split('/').some(segment => segment === '.' || segment === '..')) return false

  if (STRUCTURED_BINDING_FIELDS.some(field => !isOptionalJsonObject(binding[field]))) return false
  const headers = binding.headers && typeof binding.headers === 'object' ? binding.headers : {}
  if (Object.keys(headers).some(name => FORBIDDEN_BINDING_HEADERS.has(String(name).trim().toLowerCase()))) return false

  const inputMapping = binding.input_mapping && typeof binding.input_mapping === 'object'
    ? binding.input_mapping
    : {}
  if (Object.entries(inputMapping).some(([target, source]) => (
    !String(target).trim() || typeof source !== 'string' || !source.trim()
  ))) return false
  return true
}

function stableJsonValue(value) {
  if (Array.isArray(value)) return value.map(stableJsonValue)
  if (!value || typeof value !== 'object') return value
  return Object.fromEntries(
    Object.keys(value).sort().map(key => [key, stableJsonValue(value[key])]),
  )
}

function sameJsonValue(left, right) {
  return JSON.stringify(stableJsonValue(left ?? {})) === JSON.stringify(stableJsonValue(right ?? {}))
}

export function isGeneratedFunctionVersionCompatible(version, capability) {
  if (!version || typeof version !== 'object' || !capability || typeof capability !== 'object') return false
  const versionPurity = String(version.purity || '').trim().toLowerCase()
  const capabilityPurity = String(capability.purity || '').trim().toLowerCase()
  return Boolean(versionPurity)
    && versionPurity === capabilityPurity
    && sameJsonValue(version.input_schema, capability.input_schema)
    && sameJsonValue(version.output_schema, capability.output_schema)
}

export function applyFunctionReleasePointers(current, next) {
  const existing = clone(current || {}) || {}
  const result = clone(next || {}) || {}
  const compatible = sameJsonValue(existing.input_schema, result.input_schema)
    && sameJsonValue(existing.output_schema, result.output_schema)
    && String(existing.purity || 'pure') === String(result.purity || 'pure')
    && String(existing.execution_mode || '') === String(result.execution_mode || '')
    && sameJsonValue(existing.execution_binding, result.execution_binding)
  if (compatible) {
    result.draft_version_id = existing.draft_version_id || null
    result.published_version_id = existing.published_version_id || null
    return result
  }
  result.draft_version_id = null
  result.published_version_id = null
  if (result.status === 'active') result.status = 'draft'
  return result
}

export function capabilityDataScopeForPurity(purity) {
  return String(purity || 'pure').trim().toLowerCase() === 'context_dependent'
    ? { ontology_context: ['entity_schema'], platform_context: ['runtime_profile'] }
    : { ontology_context: [], platform_context: [] }
}

export function functionExecutionContractForPurity(purity, executionBinding = {}) {
  const normalizedPurity = String(purity || 'pure').trim().toLowerCase()
  if (normalizedPurity === 'external') {
    return {
      execution_mode: 'http_api',
      execution_binding: clone(executionBinding || {}) || {},
      data_scope: capabilityDataScopeForPurity(normalizedPurity),
    }
  }
  return {
    execution_mode: 'sandbox_code',
    execution_binding: {},
    data_scope: capabilityDataScopeForPurity(normalizedPurity),
  }
}

export function isFunctionActivationReady(capability) {
  const values = capability && typeof capability === 'object' ? capability : {}
  const purity = String(values.purity || 'pure').trim().toLowerCase()
  if (purity === 'external') {
    return String(values.execution_mode || '').trim().toLowerCase() === 'http_api'
      && isCompleteExecutionBinding(values.execution_binding, 'function')
  }
  return String(values.execution_mode || '').trim().toLowerCase() === 'sandbox_code'
    && !Object.keys(values.execution_binding || {}).length
    && Boolean(values.published_version_id)
}

export function findPublishedFunctionVersion(versions, publishedVersionId) {
  const expected = String(publishedVersionId || '').trim()
  if (!expected) return null
  return (Array.isArray(versions) ? versions : []).find(item => (
    String(item?.id || item?.version_id || item?.versionId || '').trim() === expected
  )) || null
}

export function normalizeCapabilityEditorScope(scope) {
  const values = scope && typeof scope === 'object' ? scope : {}
  return {
    projectId: Number(values.projectId || 0),
    ontologyId: Number(values.ontologyId || 0),
    objectKey: String(values.objectKey || '').trim(),
    capabilityKind: values.capabilityKind === 'function' ? 'function' : 'action',
    mode: values.mode === 'edit' ? 'edit' : values.mode === 'view' ? 'view' : 'create',
    capabilityKey: String(values.capabilityKey || '').trim(),
  }
}

export function sameCapabilityEditorScope(left, right) {
  return JSON.stringify(normalizeCapabilityEditorScope(left))
    === JSON.stringify(normalizeCapabilityEditorScope(right))
}

export function capabilityDataScopeSummary(scope, purity = 'pure') {
  const normalizedPurity = String(purity || 'pure').trim().toLowerCase()
  if (normalizedPurity === 'external') return t('由执行方式决定')
  if (!scope || typeof scope !== 'object' || Array.isArray(scope)) return t('仅使用本次输入')
  const count = ['ontology_context', 'platform_context']
    .flatMap(field => Array.isArray(scope[field]) ? scope[field] : [])
    .filter(Boolean)
    .length
  if (!count) return t('仅使用本次输入')
  const ontologyContext = Array.isArray(scope.ontology_context) ? scope.ontology_context : []
  const platformContext = Array.isArray(scope.platform_context) ? scope.platform_context : []
  if (ontologyContext.includes('entity_schema') && platformContext.includes('runtime_profile')) {
    return t('当前对象结构和运行环境')
  }
  return t('{0} 项受限上下文', [count])
}

function mergeGeneratedCapabilityAnchor(existingValue, proposedValue) {
  const existing = existingValue && typeof existingValue === 'object' && !Array.isArray(existingValue)
    ? existingValue
    : {}
  const proposed = proposedValue && typeof proposedValue === 'object' && !Array.isArray(proposedValue)
    ? proposedValue
    : {}
  const result = clone(proposed) || {}

  for (const field of ['intent_refs', 'semantic_refs', 'evidence_refs', 'origin']) {
    if (isCapabilityValueEmpty(result[field]) && !isCapabilityValueEmpty(existing[field])) {
      result[field] = clone(existing[field])
    }
  }
  // These values identify a governed executable implementation and the last
  // deterministic verification result. An AI candidate must never replace
  // them while a user is editing the business contract.
  for (const field of ['implementation_ref', 'verification']) {
    if (!isCapabilityValueEmpty(existing[field])) result[field] = clone(existing[field])
  }
  return result
}

export function applyCapabilityCandidate(current, candidate, options = {}) {
  const existing = clone(current || {}) || {}
  const proposed = clone(candidate || {}) || {}
  const mode = options.mode === 'blanks' ? 'blanks' : 'all'
  const capabilityKind = options.capabilityKind === 'action' ? 'action' : 'function'
  const keyField = capabilityKind === 'action' ? 'action_key' : 'function_key'
  const protectedFields = new Set()
  if (options.editMode) protectedFields.add(keyField)
  for (const field of ['permission_policy', 'execution_binding']) {
    if (!isCapabilityValueEmpty(existing[field])) protectedFields.add(field)
  }

  const result = { ...existing }
  for (const [field, value] of Object.entries(proposed)) {
    if (protectedFields.has(field)) continue
    if (mode === 'blanks' && !isCapabilityValueEmpty(existing[field])) continue
    if (options.editMode && field === 'capability_anchor') {
      result[field] = mergeGeneratedCapabilityAnchor(existing[field], value)
      continue
    }
    if (options.editMode && field === 'capability_evidence'
      && isCapabilityValueEmpty(value) && !isCapabilityValueEmpty(existing[field])) {
      result[field] = clone(existing[field])
      continue
    }
    result[field] = clone(value)
  }
  return result
}

function simpleSchemaProperty(property) {
  if (!property || typeof property !== 'object' || Array.isArray(property)) return false
  if (property.type !== undefined && typeof property.type !== 'string') return false
  const type = String(property.type || 'string')
  if (['object', 'array'].includes(type)) return false
  if (property.properties || property.items || property.oneOf || property.anyOf || property.allOf || property.$ref) return false
  return true
}

export function schemaToParameterRows(schema) {
  const original = clone(schema || {}) || {}
  if (Object.keys(original).length === 0) {
    return { supported: true, rows: [], original }
  }
  if (String(original.type || 'object') !== 'object' || !original.properties || typeof original.properties !== 'object' || Array.isArray(original.properties)) {
    return { supported: false, rows: [], original }
  }
  if (original.oneOf || original.anyOf || original.allOf || original.$ref || original.patternProperties) {
    return { supported: false, rows: [], original }
  }
  const supportedRootKeys = new Set(['type', 'properties', 'required'])
  if (Object.keys(original).some(key => !supportedRootKeys.has(key))) {
    return { supported: false, rows: [], original }
  }
  const required = new Set(Array.isArray(original.required) ? original.required : [])
  const rows = []
  for (const [key, property] of Object.entries(original.properties)) {
    if (!simpleSchemaProperty(property)) return { supported: false, rows: [], original }
    const { type = 'string', title = '', description = '', ...constraints } = property
    rows.push({
      key,
      title: String(title || ''),
      description: String(description || ''),
      type: String(type || 'string'),
      required: required.has(key),
      constraints: clone(constraints) || {},
    })
  }
  return { supported: true, rows, original }
}

export function parameterRowsToSchema(rows) {
  const properties = {}
  const required = []
  for (const raw of Array.isArray(rows) ? rows : []) {
    const key = String(raw?.key || '').trim()
    if (!key) throw new Error(t('参数标识不能为空'))
    if (Object.prototype.hasOwnProperty.call(properties, key)) throw new Error(t('参数标识重复：{0}', [key]))
    properties[key] = {
      type: String(raw?.type || 'string'),
      ...(String(raw?.title || '').trim() ? { title: String(raw.title).trim() } : {}),
      ...(String(raw?.description || '').trim() ? { description: String(raw.description).trim() } : {}),
      ...(raw?.constraints && typeof raw.constraints === 'object' ? clone(raw.constraints) : {}),
    }
    if (raw?.required) required.push(key)
  }
  return {
    type: 'object',
    properties,
    ...(required.length ? { required } : {}),
  }
}

export function summarizeCapabilityValue(value) {
  if (value === undefined || value === null || value === '') return t('未配置')
  if (Array.isArray(value)) return value.length ? t('{0} 项', [value.length]) : t('暂无条目')
  if (typeof value === 'object') return Object.keys(value).length ? t('{0} 项配置', [Object.keys(value).length]) : t('未配置')
  if (typeof value === 'boolean') return value ? t('是') : t('否')
  return String(value)
}

// ========== 结构化状态效果（effects）规则 ==========

export const EFFECT_SOURCES = Object.freeze([
  Object.freeze({ value: 'literal', label: t('固定值'), hint: t('填写变化后的固定值') }),
  Object.freeze({ value: 'input', label: t('输入参数'), hint: t('取值来自执行时的输入参数') }),
  Object.freeze({ value: 'object_field', label: t('对象属性'), hint: t('取值来自对象自身的另一个属性') }),
  Object.freeze({ value: 'current_user', label: t('当前用户'), hint: t('由系统在执行时提供当前操作人') }),
  Object.freeze({ value: 'now', label: t('当前时间'), hint: t('由系统在执行时提供当前时间') }),
])

export function effectSourceLabel(source = '') {
  const value = String(source || 'literal').trim().toLowerCase()
  return EFFECT_SOURCES.find(item => item.value === value)?.label || t('固定值')
}

export function normalizeEffect(effect) {
  if (!effect || typeof effect !== 'object' || Array.isArray(effect)) return { path: '', source: 'literal', value: '' }
  const source = String(effect.source || '').trim().toLowerCase()
  const resolvedSource = EFFECT_SOURCES.some(item => item.value === source) ? source : 'literal'
  const next = {
    path: String(effect.path || '').trim(),
    source: resolvedSource,
  }
  if (resolvedSource === 'literal') {
    next.value = effect.value === undefined || effect.value === null ? '' : effect.value
  } else if (resolvedSource === 'input' || resolvedSource === 'object_field') {
    next.value = String(effect.value || '').trim()
  }
  return next
}

export function normalizeEffects(effects) {
  if (!Array.isArray(effects)) return []
  return effects.map(normalizeEffect)
}

export function summarizeCapabilityEffects(effects) {
  const rows = normalizeEffects(effects)
  if (!rows.length) return t('暂无状态效果')
  return rows.map(item => {
    const target = item.path || t('未选择属性')
    if (item.source === 'current_user') return t('{0} ← 当前用户', [target])
    if (item.source === 'now') return t('{0} ← 当前时间', [target])
    if (item.source === 'input') return t('{0} ← 输入参数 {1}', [target, item.value])
    if (item.source === 'object_field') return t('{0} ← 对象属性 {1}', [target, item.value])
    return t('{0} ← {1}', [target, String(item.value ?? '') || t('未填值')])
  }).join('；')
}

export function capabilityBindingSummary(binding) {
  if (!binding || typeof binding !== 'object' || !Object.keys(binding).length) return t('执行方式待配置')
  const method = String(binding.method || '').toUpperCase()
  const path = String(binding.path || binding.resource_path || '')
  const provider = String(binding.provider_key || '')
  return [provider, method, path].filter(Boolean).join(' · ') || t('已配置执行方式')
}

export function capabilityPermissionSummary(policy) {
  if (!policy || typeof policy !== 'object' || !Object.keys(policy).length) return t('项目成员基础门禁')
  const permissions = policy.required_permissions || policy.permissions || []
  if (Array.isArray(permissions) && permissions.length) return t('需要 {0} 项平台权限', [permissions.length])
  return t('已配置权限策略')
}

// The editor keeps these projections deliberately small and business-facing.
// The persisted contract remains the richer, typed reference structure used by
// the runtime governance gates.
function referenceText(item) {
  if (typeof item === 'string') return item.trim()
  if (!item || typeof item !== 'object') return ''
  return String(item.label || item.name || item.ref || item.key || '').trim()
}

function referenceListText(items) {
  return (Array.isArray(items) ? items : [])
    .map(referenceText)
    .filter(Boolean)
    .join('、')
}

function splitReferenceText(value) {
  return String(value || '')
    .split(/[\n,，、;；]+/)
    .map(item => item.trim())
    .filter(Boolean)
}

function refsFromEditorText(value, previous, type) {
  const text = String(value || '').trim()
  if (!text) return []
  const previousText = referenceListText(previous)
  if (previousText === text) return clone(previous) || []
  return splitReferenceText(text).map(ref => ({ type, ref, label: ref }))
}

export function capabilityAnchorEditorFromValue(anchor = {}, evidence = []) {
  const source = anchor && typeof anchor === 'object' && !Array.isArray(anchor) ? anchor : {}
  const implementation = source.implementation_ref && typeof source.implementation_ref === 'object'
    ? source.implementation_ref
    : {}
  const verification = source.verification && typeof source.verification === 'object'
    ? source.verification
    : {}
  const implementationKind = String(implementation.kind || '').trim().toLowerCase()
  const implementationValue = implementation.provider_key
    || implementation.tool_key
    || implementation.function_version_id
    || implementation.version_id
    || implementation.key
    || ''
  return {
    intent: referenceListText(source.intent_refs),
    semantic: referenceListText(source.semantic_refs),
    evidence: referenceListText(Array.isArray(evidence) && evidence.length ? evidence : source.evidence_refs),
    implementation: String(implementationValue).trim(),
    implementationKind: ['provider', 'tool', 'function_version', 'human_task'].includes(implementationKind)
      ? implementationKind
      : 'provider',
    verificationStatus: String(verification.status || '').trim().toLowerCase() || 'pending',
    testCaseCount: Number.isFinite(Number(verification.test_case_count)) ? Number(verification.test_case_count) : 0,
    intentRefs: clone(source.intent_refs) || [],
    semanticRefs: clone(source.semantic_refs) || [],
    evidenceRefs: clone(Array.isArray(evidence) && evidence.length ? evidence : source.evidence_refs) || [],
    implementationRef: clone(implementation) || {},
    verification: clone(verification) || {},
  }
}

export function capabilityAnchorValueFromEditor(editor = {}) {
  const value = editor && typeof editor === 'object' ? editor : {}
  const implementationValue = String(value.implementation || '').trim()
  const implementationKind = ['provider', 'tool', 'function_version', 'human_task'].includes(value.implementationKind)
    ? value.implementationKind
    : 'provider'
  const previousImplementation = value.implementationRef && typeof value.implementationRef === 'object'
    ? value.implementationRef
    : {}
  const previousImplementationKind = String(previousImplementation.kind || implementationKind).trim().toLowerCase()
  const previousImplementationValue = String(
    previousImplementation.provider_key
      || previousImplementation.tool_key
      || previousImplementation.function_version_id
      || previousImplementation.version_id
      || previousImplementation.key
      || '',
  ).trim()
  const implementation = implementationValue
    ? (implementationValue === previousImplementationValue && previousImplementationKind === implementationKind
      ? clone(previousImplementation)
      : {
          kind: implementationKind,
          key: implementationValue,
          ...(implementationKind === 'provider' ? { provider_key: implementationValue } : {}),
          ...(implementationKind === 'tool' ? { tool_key: implementationValue } : {}),
          ...(implementationKind === 'function_version' ? { version_id: implementationValue, function_version_id: implementationValue } : {}),
        })
    : {}
  const status = String(value.verificationStatus || 'pending').trim().toLowerCase() || 'pending'
  const testCaseCount = Math.max(0, Number.parseInt(value.testCaseCount, 10) || 0)
  return {
    anchor: {
      intent_refs: refsFromEditorText(value.intent, value.intentRefs, 'business_intent'),
      semantic_refs: refsFromEditorText(value.semantic, value.semanticRefs, 'ontology'),
      ...(Object.keys(implementation).length ? { implementation_ref: implementation } : {}),
      verification: {
        ...clone(value.verification || {}),
        status,
        test_case_count: testCaseCount,
      },
    },
    evidence: refsFromEditorText(value.evidence, value.evidenceRefs, 'business_evidence'),
  }
}

export function executionBindingEditorFromValue(binding = {}, capabilityKind = 'action') {
  const source = binding && typeof binding === 'object' && !Array.isArray(binding) ? binding : {}
  const allowed = capabilityKind === 'function' ? 'GET' : ['POST', 'PUT', 'PATCH'].includes(String(source.method || '').toUpperCase()) ? String(source.method).toUpperCase() : 'POST'
  return {
    datasourceId: source.datasource_id ?? '',
    providerKey: String(source.provider_key || ''),
    method: allowed,
    path: String(source.path || source.resource_path || ''),
    inputMapping: clone(source.input_mapping) || {},
    responseMapping: clone(source.response) || {},
    headers: clone(source.headers) || {},
    query: clone(source.query) || {},
    body: clone(source.body) || {},
    original: clone(source) || {},
  }
}

export function executionBindingValueFromEditor(editor = {}, capabilityKind = 'action') {
  const value = editor && typeof editor === 'object' ? editor : {}
  const datasourceId = String(value.datasourceId ?? '').trim()
  const providerKey = String(value.providerKey || '').trim()
  const path = String(value.path || '').trim()
  if (!datasourceId || !providerKey || !path) return {}
  const method = capabilityKind === 'function' ? 'GET' : String(value.method || 'POST').toUpperCase()
  return {
    datasource_id: /^\d+$/.test(datasourceId) ? Number(datasourceId) : datasourceId,
    provider_key: providerKey,
    method,
    path,
    ...(value.headers && Object.keys(value.headers).length ? { headers: clone(value.headers) } : {}),
    ...(value.query && Object.keys(value.query).length ? { query: clone(value.query) } : {}),
    ...(value.body && Object.keys(value.body).length ? { body: clone(value.body) } : {}),
    ...(value.responseMapping && Object.keys(value.responseMapping).length ? { response: clone(value.responseMapping) } : {}),
    ...(value.inputMapping && Object.keys(value.inputMapping).length ? { input_mapping: clone(value.inputMapping) } : {}),
  }
}

export function capabilityImplementationEditorFromExecution(binding = {}, capabilityKind = 'action') {
  const providerKey = String(binding?.provider_key || '').trim()
  if (!providerKey || !['action', 'function'].includes(capabilityKind)) return {}
  return {
    kind: 'provider',
    key: providerKey,
    provider_key: providerKey,
  }
}
