import { t } from '@/i18n'
const QUALITY_RUN_STATUS_LABELS = {
  queued: t('排队中'),
  running: t('扫描中'),
  paused: t('已暂停'),
  completed: t('已完成'),
  partial: t('部分完成'),
  failed: t('执行失败'),
  cancelled: t('已取消'),
}

export function qualityRunStatusLabel(status) {
  return QUALITY_RUN_STATUS_LABELS[String(status || '').toLowerCase()] || t('待处理')
}


const QUALITY_RESULT_STATUS_LABELS = {
  blocked: t('已阻断'),
  partial: t('部分评估'),
  assessed: t('已评估'),
  ready: t('可继续治理'),
  needs_review: t('需要复核'),
}

export function qualityRunQualityStatusLabel(status, qualityStatus = '') {
  const normalizedStatus = String(status || '').toLowerCase()
  if (normalizedStatus === 'failed') return t('执行失败')
  if (normalizedStatus === 'cancelled') return t('已取消')
  if (normalizedStatus === 'paused') return t('已暂停')
  if (['queued', 'running'].includes(normalizedStatus)) return t('评估中')
  const resultLabel = QUALITY_RESULT_STATUS_LABELS[String(qualityStatus || '').toLowerCase()]
  if (resultLabel) return resultLabel
  return normalizedStatus === 'partial' ? t('结果生成不完整') : t('已评估')
}

export function extractQualityFindingItems(response = {}) {
  if (Array.isArray(response?.items)) return response.items
  if (Array.isArray(response?.data?.items)) return response.data.items
  return []
}

export function qualityRunDisplayProgress(status, progress, completedPartitions = 0, totalPartitions = 0) {
  const normalizedStatus = String(status || '').toLowerCase()
  const completed = Number(completedPartitions || 0)
  const total = Number(totalPartitions || 0)
  if (normalizedStatus === 'failed' && total > 0 && completed >= total) return 100
  return Math.max(0, Math.min(100, Number(progress || 0)))
}

export function qualityRunProgressStatus(status) {
  const normalizedStatus = String(status || '').toLowerCase()
  if (normalizedStatus === 'failed') return 'exception'
  if (normalizedStatus === 'completed') return 'success'
  if (['partial', 'paused', 'cancelled'].includes(normalizedStatus)) return 'normal'
  return 'active'
}

export function qualityRunStageLabel(status, stage, fallback = '') {
  const normalizedStatus = String(status || '').toLowerCase()
  const terminal = {
    completed: t('扫描执行完成'),
    partial: t('扫描执行完成，质量评估部分完成'),
    failed: t('评估失败'),
    cancelled: t('已取消'),
    paused: t('已暂停'),
  }
  if (terminal[normalizedStatus]) return terminal[normalizedStatus]
  return ({
    scanning: t('正在扫描源数据'),
    persisting_facts: t('正在保存质量事实'),
    building_report: t('正在生成报告'),
  }[String(stage || '').toLowerCase()] || fallback || t('待处理'))
}

export function qualityRunPhaseLabel(stage) {
  const normalized = String(stage || '').toLowerCase()
  return {
    scanning: t('自动扫描'),
    persisting_facts: t('保存扫描结果'),
    building_report: t('生成质量报告'),
    ai_investigation: t('AI 候选调查与复核'),
    completed: t('扫描完成'),
    ai_summary: t('AI 解读'),
    failed: t('执行失败'),
  }[normalized] || t('准备中')
}

export function qualityRunElapsedLabel(startedAt, endedAt = null) {
  if (!startedAt) return t('未开始')
  const start = new Date(startedAt).getTime()
  const end = new Date(endedAt || Date.now()).getTime()
  if (!Number.isFinite(start) || !Number.isFinite(end) || end < start) return t('未知')
  const seconds = (end - start) / 1000
  return t('{0} 秒', [seconds.toFixed(seconds < 10 ? 1 : 0)])
}

export function isExactQualityRunReport(runId, report = {}) {
  const expected = String(runId || '').trim()
  if (!expected || !String(report?.report_id || '').trim()) return false
  return String(report?.report_data?.quality_run_id || '').trim() === expected
}

function normalizeQualityRunError(rawError, summary, status) {
  if (rawError && typeof rawError === 'object') return { ...rawError }
  if (String(rawError || '').trim()) {
    return { error_code: 'quality_run_failed', message: String(rawError).trim() }
  }
  const errorCode = String(summary?.error_code || '').trim()
  const message = String(summary?.message || '').trim()
  if (errorCode || message) {
    return {
      ...(errorCode ? { error_code: errorCode } : {}),
      ...(message ? { message } : {}),
    }
  }
  if (String(status || '').toLowerCase() === 'failed') {
    return {
      error_code: 'quality_run_failed',
      message: t('质量评估任务执行失败，未生成可用质量报告。'),
    }
  }
  return null
}

export function normalizeQualityRun(raw = {}) {
  const summary = raw.summary && typeof raw.summary === 'object' ? raw.summary : {}
  const status = String(raw.status || 'queued').toLowerCase()
  return {
    runId: raw.run_id || raw.runId || '',
    projectId: raw.project_id ?? raw.projectId ?? null,
    datasourceId: raw.datasource_id ?? raw.datasourceId ?? null,
    sourceRevision: raw.source_revision || raw.sourceRevision || '',
    schemaRevision: raw.schema_revision || raw.schemaRevision || '',
    status,
    statusLabel: qualityRunStatusLabel(raw.status),
    progress: Number(raw.progress ?? 0),
    totalPartitions: Number(raw.total_partitions ?? raw.totalPartitions ?? 0),
    completedPartitions: Number(raw.completed_partitions ?? raw.completedPartitions ?? 0),
    scanScope: raw.scan_scope || raw.scanScope || 'unknown',
    executionMode: raw.execution_mode || raw.executionMode || 'pending',
    blockingIssueCount: Number(summary.blocking_issue_count ?? raw.blocking_issue_count ?? 0),
    summary,
    error: normalizeQualityRunError(raw.error, summary, status),
    taskId: raw.task_id || raw.taskId || null,
    createdAt: raw.created_at || raw.createdAt || null,
    startedAt: raw.started_at || raw.startedAt || null,
    completedAt: raw.completed_at || raw.completedAt || null,
    executionStatus: raw.execution_status || status,
    assessmentStatus: raw.assessment_status || summary.assessment_status || summary.quality_status || 'unknown',
    assessmentProgress: Number(raw.assessment_progress ?? summary.assessment_progress ?? 0),
    aiInvestigationPlan: summary.ai_investigation_plan && typeof summary.ai_investigation_plan === 'object'
      ? summary.ai_investigation_plan
      : null,
    progressEvents: Array.isArray(summary.progress_events) ? summary.progress_events : [],
    coverage: raw.coverage && typeof raw.coverage === 'object' && !Array.isArray(raw.coverage)
      ? raw.coverage
      : {},
    checkResults: raw.check_results ?? raw.checkResults ?? null,
  }
}

export function normalizeQualityFinding(raw = {}) {
  const tableName = raw.table_name || raw.tableName || raw.table || ''
  const fieldName = raw.field_name || raw.fieldName || raw.field || raw.column || ''
  const sourceRef = raw.source_ref && typeof raw.source_ref === 'object' ? raw.source_ref : {}
  const sampleRows = (raw.sample_rows || raw.sampleRows || sourceRef.sample_rows || [])
    .map(value => Number(value))
    .filter(value => Number.isInteger(value) && value >= 0)
  const rowIndexValue = raw.row_index ?? raw.rowIndex ?? sampleRows[0]
  const rowIndex = Number(rowIndexValue)
  const legacyRowNumber = Number(raw.row_number ?? raw.rowNumber)
  return {
    findingId: raw.finding_id || raw.findingId || '',
    qualityRunId: raw.quality_run_id || raw.qualityRunId || null,
    datasourceId: raw.datasource_id ?? raw.datasourceId ?? null,
    issueKind: raw.issue_kind || raw.issueKind || sourceRef.issue_kind || 'quality_issue',
    dimension: raw.dimension || sourceRef.dimension || '',
    severity: raw.severity || 'medium',
    blocking: Boolean(raw.blocking),
    status: raw.status || 'open',
    resolutionNote: String(raw.resolution_note || sourceRef.resolution_note || '').trim(),
    responsibility: raw.responsibility || 'source_data',
    tableName,
    fieldName,
    target: tableName && fieldName ? `${tableName}.${fieldName}` : tableName || fieldName || '-',
    rowNumber: Number.isInteger(legacyRowNumber) && legacyRowNumber > 0
      ? legacyRowNumber
      : (Number.isInteger(rowIndex) && rowIndex >= 0 ? rowIndex + 1 : null),
    rowIndex: Number.isInteger(rowIndex) && rowIndex >= 0 ? rowIndex : null,
    sampleRows: [...new Set(sampleRows)],
    sampleValues: Array.isArray(raw.sample_values || raw.sampleValues || sourceRef.sample_values)
      ? (raw.sample_values || raw.sampleValues || sourceRef.sample_values)
      : [],
    affectedCount: Number(raw.affected_count ?? raw.affectedCount ?? 0),
    affectedRowCount: Number(raw.affected_row_count ?? raw.affectedRowCount ?? 0),
    sampleValue: raw.sample_value ?? raw.sampleValue ?? null,
    description: raw.description || raw.message || '',
    cause: raw.cause || '',
    downstreamImpact: raw.downstream_impact || raw.downstreamImpact || '',
    recommendation: raw.recommendation || '',
    sourceRef: raw.source_ref || raw.sourceRef || {},
    resolvedAt: raw.resolved_at || raw.resolvedAt || null,
    resolutionOptions: Array.isArray(raw.resolution_options || raw.resolutionOptions)
      ? (raw.resolution_options || raw.resolutionOptions)
      : [],
  }
}

const QUALITY_FINDING_STATUS_LABELS = {
  open: t('待处理'),
  investigating: t('调查中'),
  acknowledged: t('已处理'),
  ignored: t('已忽略'),
  resolved: t('已处理'),
}

export function qualityFindingStatusLabel(status) {
  return QUALITY_FINDING_STATUS_LABELS[String(status || '').toLowerCase()] || t('待处理')
}

export function normalizeQualityRunProgress(raw = {}) {
  return {
    runId: raw.run_id || raw.runId || '',
    stage: raw.stage || '',
    progress: Number(raw.progress ?? 0),
    processedPartitions: Number(raw.processed_partitions ?? raw.processedPartitions ?? 0),
    totalPartitions: Number(raw.total_partitions ?? raw.totalPartitions ?? 0),
    issueCount: Number(raw.issue_count ?? raw.issueCount ?? 0),
    scanScope: raw.scan_scope || raw.scanScope || 'unknown',
    retryable: Boolean(raw.retryable),
    error: raw.error || null,
  }
}

export { QUALITY_RUN_STATUS_LABELS }
