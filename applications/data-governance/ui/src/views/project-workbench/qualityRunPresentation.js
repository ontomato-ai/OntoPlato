// 质量运行结果的通用展示文案（执行明细/检查覆盖），供数据质量中心与原质量评估弹框共用。
import { t } from '@/i18n'


export const QUALITY_DIMENSION_LABELS = {
  completeness: t('完整性'),
  accuracy: t('准确性'),
  consistency: t('一致性'),
  uniqueness: t('唯一性'),
  validity: t('有效性'),
  identifiability: t('可识别性'),
}

export function displayScope(value) {
  return ({ full: t('全量'), sample: t('样本'), partial: t('部分范围') }[String(value || '').toLowerCase()] || t('范围待确认'))
}

export function displayCount(value) {
  const count = Number(value)
  return Number.isFinite(count) ? count.toLocaleString('zh-CN') : '0'
}

export function coverageCheckTypeLabel(value) {
  const raw = String(value || '').trim()
  return ({
    dimension_profile: t('维度整体检查'),
    key_candidate: t('业务键验证'),
    grain_uniqueness: t('业务记录唯一性'),
    functional_dependency: t('字段决定关系一致性'),
    referential_integrity: t('外键引用完整性'),
    join_cardinality: t('关联数量关系'),
    temporal_consistency: t('时间先后一致性'),
    value_pattern: t('值格式校验'),
    domain_distribution: t('取值范围校验'),
    text_profile: t('文本画像'),
    duplicate_group: t('重复组检查'),
    candidate_key_duplicate: t('候选键重复'),
    missing_value: t('缺失值检查'),
    invalid_value: t('无效值检查'),
  }[raw] || raw)
}

export function coverageTitle(check) {
  const dimension = QUALITY_DIMENSION_LABELS[check.dimension] || check.dimension || t('未返回维度')
  const checkLabel = check.displayLabel
    || coverageCheckTypeLabel(check.checkType)
    || QUALITY_DIMENSION_LABELS[check.checkKey]
    || check.checkKey
    || ''
  return checkLabel && check.checkKey !== check.dimension ? `${dimension} / ${checkLabel}` : dimension
}

export function coverageCheckIdentifier(check) {
  const parts = []
  const checkType = check.displayLabel || coverageCheckTypeLabel(check.checkType)
  if (checkType) parts.push(t('检查类型 {0}', [checkType]))
  const checkKey = String(check.checkKey || '').trim()
  const isInternalKey = /^(profile_|investigation_)/i.test(checkKey)
  if (checkKey && !isInternalKey && checkKey !== check.checkType) {
    parts.push(t('检查 {0}', [coverageCheckTypeLabel(checkKey) || checkKey]))
  }
  return parts.join(' · ') || t('未返回检查项标识')
}

export function coverageContextLabel(check) {
  const parts = []
  if (check.tableName && check.fieldName) parts.push(t('对象 {0}.{1}', [check.tableName, check.fieldName]))
  else if (check.tableName) parts.push(t('表 {0}', [check.tableName]))
  else if (check.fieldName) parts.push(t('字段 {0}', [check.fieldName]))
  const context = check.context && typeof check.context === 'object' ? check.context : {}
  const keyFields = Array.isArray(context.key_fields) ? context.key_fields.filter(Boolean) : []
  const dependentFields = Array.isArray(context.dependent_fields) ? context.dependent_fields.filter(Boolean) : []
  if (keyFields.length) parts.push(t('键 {0}', [keyFields.join(', ')]))
  if (dependentFields.length) parts.push(t('依赖 {0}', [dependentFields.join(', ')]))
  if (context.business_object) parts.push(t('对象 {0}', [context.business_object]))
  return parts.join(' · ')
}

export function coverageProblemTypeLabel(problem) {
  return problem.title || coverageCheckTypeLabel(problem.issueKind) || t('未返回问题类型')
}

export function coverageProblemContextLabel(problem) {
  const context = coverageContextLabel({
    tableName: problem.tableName,
    fieldName: problem.fieldName,
    context: {},
  })
  const affected = problem.affectedCount != null ? t('影响 {0}', [displayCount(problem.affectedCount)]) : ''
  return [context, affected].filter(Boolean).join(' · ') || t('未返回对象范围')
}

export function coverageExecutionLabel(value) {
  return ({
    executed: t('已执行'),
    skipped: t('已跳过'),
    not_checked: t('待评估'),
    pending: t('待执行'),
    unknown: t('未返回执行状态'),
  }[value] || t('未返回执行状态'))
}

export function coverageExecutionColor(value) {
  return ({ executed: 'blue', skipped: 'default', not_checked: 'gold', pending: 'default', unknown: 'default' }[value] || 'default')
}

export function coverageStatusLabel(value) {
  return ({
    pass: t('通过'),
    warn: t('警告'),
    fail: t('失败'),
    error: t('执行异常'),
    not_checked: t('未检查'),
    unknown: t('未返回结果状态'),
  }[value] || t('未返回结果状态'))
}

export function coverageStatusColor(value) {
  return ({ pass: 'green', warn: 'gold', fail: 'red', error: 'red', not_checked: 'default', unknown: 'default' }[value] || 'default')
}

export function coverageEvidenceLabel(check) {
  const raw = String(check.evidenceBasis || '').trim().toLowerCase()
  const labels = {
    persisted_full_scan: t('依据 全量数据检查'),
    columnar_full_scan: t('依据 全量数据检查'),
    source_aggregate: t('依据 全量数据检查'),
    source_constraint: t('依据 表结构约束'),
    business_rule: t('依据 已确认业务规则'),
    reference_dataset: t('依据 权威清单比对'),
    reconciliation: t('依据 跨源对账'),
    sample_proxy: t('依据 样本（不作为打分依据）'),
  }
  if (labels[raw]) return labels[raw]
  if (check.evidenceBasis) return t('依据 {0}', [check.evidenceBasis])
  if (check.confidence) return t('依据 {0}', [check.confidence])
  if (check.basis) return t('依据 {0}', [check.basis])
  return t('未返回依据说明')
}

export function coverageIssueLabel(check) {
  if (check.issueCount != null) {
    return t('{0} {1} 项', [check.issueCountSource === 'findings' ? t('已定位') : t('命中问题'), displayCount(check.issueCount)])
  }
  return t('未返回逐项问题数')
}

export function coverageReasonLabel(executionState) {
  return executionState === 'skipped' || executionState === 'not_checked' ? t('未执行原因：') : t('运行说明：')
}
