import { t } from '@/i18n'
const QUALITY_DIMENSIONS = new Set([
  'completeness',
  'accuracy',
  'consistency',
  'uniqueness',
  'validity',
  'identifiability',
])

const CHECK_STATUSES = new Set(['pass', 'warn', 'fail', 'error', 'not_checked'])
const COVERAGE_METADATA_KEYS = new Set(['summary', 'metadata', 'meta', 'totals', 'counts', 'status'])
const DIMENSION_PROFILE_LABELS = Object.freeze({
  completeness: t('必填/身份字段缺失检查'),
  accuracy: t('业务规则/权威清单核验'),
  consistency: t('跨字段/跨表一致性核验'),
  uniqueness: t('整行完全重复检查'),
  validity: t('Schema 类型/格式有效性检查'),
  identifiability: t('主键/业务键稳定性检查'),
})

function isObject(value) {
  return value && typeof value === 'object' && !Array.isArray(value)
}

function objectValue(value) {
  return isObject(value) ? value : {}
}

function firstText(...values) {
  for (const value of values) {
    const text = String(value ?? '').trim()
    if (text) return text
  }
  return ''
}

function nonNegativeCount(value) {
  const count = Number(value)
  return Number.isFinite(count) && count >= 0 ? count : null
}

function normalizeStatus(value) {
  const status = String(value || '').trim().toLowerCase()
  if (status === 'passed') return 'pass'
  if (status === 'warning') return 'warn'
  if (status === 'failed') return 'fail'
  if (status === 'skipped') return 'not_checked'
  return CHECK_STATUSES.has(status) ? status : 'unknown'
}

function normalizeExecutionState(raw, status) {
  const rawStatus = String(raw.status || raw.result_status || raw.resultStatus || '').trim().toLowerCase()
  if (['skipped', 'skip'].includes(rawStatus)) return 'skipped'
  if (['pending', 'planned', 'queued'].includes(rawStatus)) return 'pending'
  const state = String(
    raw.execution_status
    || raw.executionStatus
    || raw.state
    || raw.execution_state
    || raw.executionState
    || '',
  ).trim().toLowerCase()
  if (['executed', 'completed', 'complete', 'running'].includes(state)) return 'executed'
  if (['skipped', 'skip'].includes(state)) return 'skipped'
  if (['not_checked', 'not-checked'].includes(state)) return 'not_checked'
  if (['pending', 'planned', 'queued'].includes(state)) return 'pending'
  if (status === 'not_checked' && firstText(raw.skip_reason, raw.skipReason)) return 'skipped'
  if (status === 'not_checked') return 'not_checked'
  if (['pass', 'warn', 'fail', 'error'].includes(status)) return 'executed'
  if (raw.score != null || raw.proxy_score != null || raw.proxyScore != null) return 'executed'
  if (firstText(raw.evidence_gap, raw.evidenceGap, raw.not_checked_reason, raw.notCheckedReason)) return 'not_checked'
  return 'unknown'
}

function normalizeCoverageList(value) {
  if (Array.isArray(value)) return value.filter(isObject)
  const source = objectValue(value)
  for (const key of ['checks', 'items', 'results', 'coverage']) {
    if (Array.isArray(source[key])) return source[key].filter(isObject)
  }
  return Object.entries(source)
    .filter(([key, item]) => isObject(item) && !COVERAGE_METADATA_KEYS.has(key))
    .map(([key, item]) => ({ ...item, __coverage_key: key }))
}

function readExplicitCoverage(run, report) {
  const reportData = objectValue(report?.report_data)
  const reportSummary = objectValue(report?.summary)
  const runSummary = objectValue(run?.summary)
  const reportCoverage = objectValue(report?.coverage)
  const runCoverage = objectValue(run?.coverage)
  const candidates = [
    reportCoverage.check_results,
    reportCoverage.checkResults,
    report?.check_results,
    report?.checkResults,
    runCoverage.check_results,
    runCoverage.checkResults,
    run?.check_results,
    run?.checkResults,
    reportData.check_coverage,
    reportData.checkCoverage,
    report?.check_coverage,
    report?.checkCoverage,
    reportSummary.check_coverage,
    reportSummary.checkCoverage,
    runSummary.check_coverage,
    runSummary.checkCoverage,
    run?.checkCoverage,
  ]
  for (const candidate of candidates) {
    const rows = normalizeCoverageList(candidate)
    if (rows.length) return rows
  }
  return []
}

function hasProfileFact(profile) {
  return [
    'metric_key', 'metricKey', 'check_key', 'checkKey', 'status', 'score', 'proxy_score', 'proxyScore',
    'scan_scope', 'scanScope', 'evidence_basis', 'evidenceBasis', 'evidence_gap', 'evidenceGap',
    'affected_count', 'affectedCount', 'issue_count', 'issueCount',
  ].some(key => profile[key] !== undefined && profile[key] !== null && profile[key] !== '')
}

function readProfileCoverage(run, report) {
  const reportData = objectValue(report?.report_data)
  const reportSummary = objectValue(report?.summary)
  const runSummary = objectValue(run?.summary)
  const candidates = [
    reportData.profiles,
    reportData.dimension_facts,
    reportSummary.profiles,
    runSummary.profiles,
  ]
  for (const candidate of candidates) {
    const profiles = objectValue(candidate)
    const rows = Object.entries(profiles)
      .filter(([dimension, profile]) => {
        const value = objectValue(profile)
        return hasProfileFact(value) && (QUALITY_DIMENSIONS.has(dimension) || firstText(value.metric_key, value.metricKey, value.check_key, value.checkKey))
      })
      .map(([dimension, profile]) => ({ ...profile, __profile_dimension: dimension }))
    if (rows.length) return rows
  }
  return []
}

function findingFacts(report, findings) {
  const loaded = Array.isArray(findings) ? findings.filter(isObject) : []
  if (loaded.length) return loaded
  return Array.isArray(report?.issues) ? report.issues.filter(isObject) : []
}

function countFindingsForDimension(facts, dimension) {
  if (!dimension) return 0
  return facts.filter((finding) => {
    const sourceRef = objectValue(finding.source_ref || finding.sourceRef)
    return firstText(finding.dimension, sourceRef.dimension).toLowerCase() === dimension.toLowerCase()
  }).length
}

function normalizeProblemTypes(value) {
  if (!Array.isArray(value)) return []
  return value.filter(isObject).map(item => ({
    issueKind: firstText(item.issue_kind, item.issueKind, item.check_type, item.checkType),
    dimension: firstText(item.dimension, item.dimension_key, item.dimensionKey),
    tableName: firstText(item.table_name, item.tableName, item.table),
    fieldName: firstText(item.field_name, item.fieldName, item.field, item.column),
    severity: firstText(item.severity),
    status: firstText(item.status),
    affectedCount: nonNegativeCount(item.affected_count ?? item.affectedCount ?? item.affected_row_count ?? item.affectedRowCount),
    title: firstText(item.title),
    source: firstText(item.source),
  }))
}

function readCoverageContainers(run, report) {
  const reportData = objectValue(report?.report_data)
  const reportSummary = objectValue(report?.summary)
  const runSummary = objectValue(run?.summary)
  return [
    objectValue(report?.coverage),
    objectValue(run?.coverage),
    objectValue(reportData.coverage),
    objectValue(reportSummary.coverage),
    objectValue(runSummary.coverage),
  ]
}

function displayLabelForCheck(checkType, dimension) {
  if (checkType === 'dimension_profile') return DIMENSION_PROFILE_LABELS[dimension] || t('维度整体检查')
  return ''
}

function checkCoverageRow(raw, { source, report, run, facts }) {
  const reportData = objectValue(report?.report_data)
  const reportSummary = objectValue(report?.summary)
  const rawDimension = firstText(raw.dimension, raw.dimension_key, raw.dimensionKey, raw.__profile_dimension)
  const fallbackKey = firstText(raw.__coverage_key, raw.__profile_dimension)
  const checkKey = firstText(raw.check_key, raw.checkKey, raw.metric_key, raw.metricKey, fallbackKey)
  const dimension = rawDimension || (QUALITY_DIMENSIONS.has(fallbackKey) ? fallbackKey : '')
  const checkType = firstText(raw.check_type, raw.checkType)
  const status = normalizeStatus(raw.status || raw.result_status || raw.resultStatus)
  const directIssueCount = nonNegativeCount(
    raw.issue_count ?? raw.issueCount ?? raw.finding_count ?? raw.findingCount ?? raw.hit_count ?? raw.hitCount,
  )
  const fallbackFindingCount = directIssueCount == null ? countFindingsForDimension(facts, dimension) : 0
  const scanScope = firstText(
    raw.scan_scope,
    raw.scanScope,
    reportData.scan_scope,
    reportData.scanScope,
    reportSummary.scan_scope,
    reportSummary.scanScope,
    run?.scanScope,
    run?.scan_scope,
  )
  const dimensionEvidence = objectValue(reportSummary.dimension_evidence || reportSummary.dimensionEvidence)
  const dimensionConfidence = objectValue(reportSummary.dimension_confidence || reportSummary.dimensionConfidence)

  return {
    source,
    dimension,
    checkKey,
    checkType,
    displayLabel: displayLabelForCheck(checkType, dimension),
    tableName: firstText(raw.table_name, raw.tableName, raw.table),
    fieldName: firstText(raw.field_name, raw.fieldName, raw.field, raw.column),
    context: objectValue(raw.context || raw.check_context || raw.checkContext),
    status,
    executionState: normalizeExecutionState(raw, status),
    scanScope: scanScope || 'unknown',
    evidenceBasis: firstText(
      raw.evidence_basis,
      raw.evidenceBasis,
      raw.evidence_level,
      raw.evidenceLevel,
      dimensionEvidence[dimension],
    ),
    confidence: firstText(raw.confidence, raw.evidence_confidence, raw.evidenceConfidence, dimensionConfidence[dimension]),
    basis: firstText(raw.basis),
    issueCount: directIssueCount ?? (fallbackFindingCount || null),
    issueCountSource: directIssueCount != null ? 'returned' : fallbackFindingCount ? 'findings' : 'unavailable',
    affectedCount: nonNegativeCount(raw.affected_count ?? raw.affectedCount ?? raw.affected_row_count ?? raw.affectedRowCount),
    reason: firstText(
      raw.not_checked_reason,
      raw.notCheckedReason,
      raw.skip_reason,
      raw.skipReason,
      raw.evidence_gap,
      raw.evidenceGap,
      raw.error,
      raw.message,
    ),
  }
}

export function buildQualityRunCheckCoverage({ run = {}, report = {}, findings = [] } = {}) {
  const explicitCoverage = readExplicitCoverage(run, report)
  const source = explicitCoverage.length ? 'check_coverage' : 'profiles'
  const rawRows = explicitCoverage.length ? explicitCoverage : readProfileCoverage(run, report)
  const facts = findingFacts(report, findings)
  return rawRows.map(raw => checkCoverageRow(raw, { source, report, run, facts }))
}

export function buildQualityRunProblemTypes({ run = {}, report = {} } = {}) {
  for (const coverage of readCoverageContainers(run, report)) {
    const rows = normalizeProblemTypes(coverage.problem_types || coverage.problemTypes)
    if (rows.length) return rows
  }
  return []
}
