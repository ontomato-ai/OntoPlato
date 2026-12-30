import { normalizeMappingTargetAttributeName } from './workbenchMappingUtils.js'
import { t } from '@/i18n'


function firstNonEmpty(...values) {
  return values.find(value => value !== undefined && value !== null && String(value).trim() !== '') || ''
}

function normalizedIdentityValue(value = '') {
  return String(value || '').trim().toLowerCase()
}

function mappingDefinitionRaw(definition = {}) {
  if (!definition || typeof definition !== 'object') return {}
  return definition.rawDefinition || definition.raw || definition
}

function mappingDefinitionId(definition = {}) {
  const raw = mappingDefinitionRaw(definition)
  return String(firstNonEmpty(
    raw.mapping_key,
    raw.mappingId,
    raw.mapping_id,
    raw.id,
    definition.mappingKey,
    definition.mappingId,
    definition.id,
  )).trim()
}

function mappingSource(definition = {}) {
  const raw = mappingDefinitionRaw(definition)
  const source = raw.source && typeof raw.source === 'object' ? raw.source : {}
  const sourceFields = Array.isArray(raw.source_fields)
    ? raw.source_fields
    : (Array.isArray(raw.sourceFields) ? raw.sourceFields : [])
  const firstSourceField = sourceFields.find(item => item && typeof item === 'object') || {}
  return {
    datasourceId: firstNonEmpty(
      source.datasource_id,
      source.datasourceId,
      definition.datasourceId,
      definition.datasource_id,
      firstSourceField.datasource_id,
      firstSourceField.datasourceId,
    ),
    tableName: firstNonEmpty(
      source.table_name,
      source.tableName,
      definition.sourceTable,
      definition.source_table,
      firstSourceField.table_name,
      firstSourceField.tableName,
    ),
    fieldName: firstNonEmpty(
      source.field_name,
      source.fieldName,
      definition.sourceField,
      definition.source_field,
      firstSourceField.field_name,
      firstSourceField.fieldName,
    ),
  }
}

function mappingTarget(definition = {}) {
  const raw = mappingDefinitionRaw(definition)
  const target = raw.target && typeof raw.target === 'object' ? raw.target : {}
  const className = String(firstNonEmpty(
    target.entity_key,
    target.entityKey,
    target.class_name,
    target.className,
    definition.targetClass,
    definition.className,
  )).trim()
  return {
    className,
    attributeName: normalizeMappingTargetAttributeName(className, firstNonEmpty(
      target.attribute_name,
      target.attributeName,
      definition.targetAttribute,
      definition.attributeName,
    )),
  }
}

function identifierSegment(value = '') {
  return String(value || '')
    .trim()
    .toLowerCase()
    .replace(/[^a-z0-9_\u4e00-\u9fa5]+/gi, '_')
    .replace(/^_+|_+$/g, '') || 'unknown'
}

function stableHash(value = '') {
  let hash = 2166136261
  for (const character of String(value || '')) {
    hash ^= character.codePointAt(0) || 0
    hash = Math.imul(hash, 16777619)
  }
  return (hash >>> 0).toString(36)
}

function manualMappingId(source = {}, target = {}) {
  const identity = [
    source.datasourceId,
    source.tableName,
    source.fieldName,
    target.className,
    target.attributeName,
  ]
  const readable = `manual_${identity.map(identifierSegment).join('_')}`
  return readable.length <= 240
    ? readable
    : `${readable.slice(0, 230)}_${stableHash(identity.join('::'))}`
}

function normalizeDraft(draft = {}) {
  const sourceField = draft.sourceField && typeof draft.sourceField === 'object'
    ? draft.sourceField
    : {}
  const source = {
    datasourceId: Number(firstNonEmpty(sourceField.datasourceId, sourceField.datasource_id)),
    tableName: String(firstNonEmpty(sourceField.tableName, sourceField.table_name, sourceField.table)).trim(),
    fieldName: String(firstNonEmpty(sourceField.fieldName, sourceField.field_name, sourceField.field)).trim(),
    fieldType: String(firstNonEmpty(sourceField.fieldType, sourceField.field_type, sourceField.type)).trim(),
  }
  const className = String(firstNonEmpty(draft.targetClass, draft.target_class)).trim()
  const target = {
    className,
    attributeName: normalizeMappingTargetAttributeName(className, firstNonEmpty(
      draft.targetAttribute,
      draft.target_attribute,
    )),
  }
  if (!Number.isInteger(source.datasourceId) || source.datasourceId <= 0) {
    throw new Error(t('缺少有效的数据来源，无法保存字段映射'))
  }
  if (!source.tableName || !source.fieldName) {
    throw new Error(t('缺少来源表或字段，无法保存字段映射'))
  }
  if (!target.className || !target.attributeName) {
    throw new Error(t('请将来源字段拖拽到具体的本体属性后再保存'))
  }
  return { source, target }
}

function isSameMappingIdentity(definition = {}, source = {}, target = {}) {
  const candidateSource = mappingSource(definition)
  const candidateTarget = mappingTarget(definition)
  return (
    normalizedIdentityValue(candidateSource.datasourceId) === normalizedIdentityValue(source.datasourceId)
    && normalizedIdentityValue(candidateSource.tableName) === normalizedIdentityValue(source.tableName)
    && normalizedIdentityValue(candidateSource.fieldName) === normalizedIdentityValue(source.fieldName)
    && normalizedIdentityValue(candidateTarget.className) === normalizedIdentityValue(target.className)
    && normalizedIdentityValue(candidateTarget.attributeName) === normalizedIdentityValue(target.attributeName)
  )
}

function findSavedMapping(definitions = [], mappingId = '') {
  const normalizedId = String(mappingId || '').trim()
  return (Array.isArray(definitions) ? definitions : []).find(definition => (
    mappingDefinitionId(definition) === normalizedId
  )) || null
}

export function buildManualFieldMappingDefinition(draft = {}, existingMappings = []) {
  const { source, target } = normalizeDraft(draft)
  const mappings = Array.isArray(existingMappings) ? existingMappings : []
  const existing = mappings.find(definition => (
    isSameMappingIdentity(definition, source, target)
  ))
  const existingId = mappingDefinitionId(existing)
  const generatedId = manualMappingId(source, target)
  const conflictingId = !existingId && mappings.some(definition => (
    mappingDefinitionId(definition) === generatedId
    && !isSameMappingIdentity(definition, source, target)
  ))
  return {
    id: existingId || (conflictingId
      ? `${generatedId.slice(0, 220)}_${stableHash([source.datasourceId, source.tableName, source.fieldName, target.className, target.attributeName].join('::'))}`
      : generatedId),
    source: {
      datasource_id: source.datasourceId,
      table_name: source.tableName,
      field_name: source.fieldName,
      ...(source.fieldType ? { field_type: source.fieldType } : {}),
    },
    source_fields: [],
    target: {
      entity_key: target.className,
      class_name: target.className,
      attribute_name: target.attributeName,
    },
    semantic_mapping: {
      mapping_type: 'direct',
      confidence: 1,
      is_manual: true,
      source_lineage_type: 'direct',
    },
  }
}

export async function saveManualFieldMappingDraft({
  projectId,
  ontologyId,
  draft,
  existingMappings = [],
  saveMappingDefinitions,
  loadMappingDefinitions,
} = {}) {
  if (typeof saveMappingDefinitions !== 'function' || typeof loadMappingDefinitions !== 'function') {
    throw new Error(t('字段映射服务未就绪'))
  }
  const mappingDefinition = buildManualFieldMappingDefinition(draft, existingMappings)
  await saveMappingDefinitions(projectId, ontologyId, {
    mapping_definitions: [mappingDefinition],
  })
  const mappingDefinitions = await loadMappingDefinitions(projectId, ontologyId)
  const mapping = findSavedMapping(mappingDefinitions, mappingDefinition.id)
  if (!mapping) {
    throw new Error(t('字段映射已保存，但刷新后未找到该映射，请刷新后重试'))
  }
  return {
    mappingDefinition,
    mappingDefinitions: Array.isArray(mappingDefinitions) ? mappingDefinitions : [],
    mapping,
  }
}
