import { isObjectRelationship } from '../ontology-modeling/objectRelationshipDefinition.js'

export function relationshipRealization(relation = {}) {
  const definition = relation.relationship_definition
  if (isObjectRelationship(definition)) {
    return String(definition.realization || '').trim() || 'materialize'
  }
  const mode = String(relation.materialization_mode || relation.materializationMode || '').trim()
  return mode === 'semantic_only' || mode === 'deferred' ? mode : 'materialize'
}

export function isSemanticOnlyRelationship(relation = {}) {
  return relationshipRealization(relation) === 'semantic_only'
}

export function isDeferredRelationship(relation = {}) {
  return relationshipRealization(relation) === 'deferred'
}

export function isDashedRelationship(relation = {}) {
  const realization = relationshipRealization(relation)
  return realization === 'deferred' || realization === 'semantic_only'
}

function persistedKey(relation) {
  // 校验路由接受持久关系键，不能用画布合成 ID 或数据库数字 ID 代替。
  return String(relation?.relationship_key || relation?.relation_key || '').trim()
}

export function relationshipValidationKeys(relations = []) {
  return [...new Set(relations.filter(relation => {
    const definition = relation?.relationship_definition
    return isObjectRelationship(definition)
      ? definition.realization === 'materialize'
      : !isSemanticOnlyRelationship(relation || {})
  }).map(persistedKey).filter(Boolean))]
}

function validationEvidence(relation) {
  return relation.validation_evidence || (Array.isArray(relation.evidence_refs)
    ? relation.evidence_refs.findLast(item => item?.evidence_type === 'relationship_source_validation')
    : null)
}

export function relationshipSampleMatchedCount(relation = {}) {
  const evidence = validationEvidence(relation)
  const isCurrent = evidence?.contract === 'relationship_source_validation/v2'
  const sample = isCurrent ? evidence.sample_join_evidence : evidence?.join_evidence
  if (!Array.isArray(sample) || !sample.length) return null
  let count = 0
  let verifiedSampleRows = 0
  for (const item of sample) {
    if (isCurrent && (item?.coverage_basis !== 'controlled_sample_intersection'
      || item?.verification_status !== 'sample_only_not_verified')) return null
    const matched = item?.[isCurrent ? 'sample_matched_row_count' : 'matched_row_count']
    const sourceRows = Number(item?.source_non_empty_row_count)
    const targetValues = Number(item?.target_distinct_value_count)
    if (!Number.isSafeInteger(matched) || matched < 0
      || !Number.isFinite(sourceRows) || sourceRows <= 0
      || !Number.isFinite(targetValues) || targetValues <= 0) return null
    count += matched
    verifiedSampleRows += 1
  }
  return verifiedSampleRows ? count : null
}

export function zeroSampleRelationshipKeys(relations = []) {
  const keys = new Set(relationshipValidationKeys(relations))
  return new Set(relations.filter(relation => keys.has(persistedKey(relation))
    && relationshipSampleMatchedCount(relation) === 0).map(persistedKey))
}

const ADVISORY_DATA_CONDITIONS = new Set(['not_verified', 'empty_driver', 'no_matches', 'partial_matches'])

export function relationshipDiagnosticOutcome(result = {}) {
  if (result.found === false || result.definition_valid === false) return 'failed'
  const evidence = validationEvidence(result)
  const fetch = evidence?.relation_fetch
  const issues = [result.issues, evidence?.issues, fetch?.issues].flatMap(items => Array.isArray(items) ? items : [])
  if (result.technical_issue || evidence?.technical_issue || fetch?.technical_issue || issues.some(issue =>
    issue?.technical_issue || issue?.blocking === true || ['error', 'critical', 'fatal'].includes(issue?.severity))) return 'failed'
  if (result.instances_verified === true || (result.instances_verified !== false
    && result.passed === true && result.materialization_status === 'validated')) return 'verified'
  const condition = result.data_condition || evidence?.data_condition || fetch?.data_condition
  if (condition?.blocking === false && ADVISORY_DATA_CONDITIONS.has(condition.status)) return 'dataCondition'
  if (result.passed === false || result.materialization_status === 'blocked') return 'failed'
  return 'pending'
}
