import api from '@/api'
import { createRequestLimiter } from '@/utils/requestLimiter.js'

import {
  buildRelationKey,
  buildSourceFieldKey,
  displayDate,
  normalizeApiList,
  normalizeColumnName,
  normalizeTableDisplayAlias,
  uniqueNonEmptyStrings,
} from './workbenchUtils'
import {
  buildMappingTargetIdentity,
  firstUserFacingMappingRule,
  mappingTypeDisplayLabel,
  ontologyClassMatches,
  resolveMappingPresentation,
  resolveMappingDefinitionType,
} from './workbenchMappingUtils'
import {
  isApiDatasourceType as isApiDatasourceTypeByContract,
  normalizeDatasourceType,
} from './workbenchConfig'
import {
  buildDatasourceResourceActions,
  datasourceActionTooltip,
} from './datasourceActionRegistry'
import {
  buildIgnoredSourceFieldDetailIndex,
  buildIgnoredSourceFieldIndex,
  fieldDispositionTooltip,
  isIgnoredSourceField,
  resolveFieldDisposition,
  resolveIgnoredFieldDetail,
  summarizeFieldDispositions,
} from './workbenchFieldDisposition'
import { knowledgeAssetStatus, resolveKnowledgeReferences } from './knowledgeAssetStatus'
import { getIdentityScanResult } from './workbenchIdentityReadinessState'
import { getIntlLocale, t } from '@/i18n'
import { compositionMetadataOf } from './manual-canvas/compositionSource.js'

// Schema、画像、类型、身份四组请求共享上限，而不是每组各放行全部数据来源。
const datasourceDetailRequest = createRequestLimiter(4)

const structuredDatasourceTypes = ['mysql', 'polardb', 'postgresql', 'oracle', 'sqlserver', 'dm', 'excel', 'csv', 'json', 'parquet', 'staging']
const fileDatasourceTypes = ['excel', 'csv', 'json', 'parquet', 'document_source']
// 关系型数据来源的主键来自 DDL（权威）⇒ 不显示身份就绪徽标。
// 这份清单与「编辑表信息」弹框里的 DDL_DATASOURCE_TYPES 保持一致（两处都改）。
const ddlDatasourceTypes = ['mysql', 'polardb', 'postgresql', 'oracle', 'sqlserver', 'dm']
const analyticsSemanticTypeGroups = [
  { key: 'analytics-semantic-terms', assetType: 'term', title: t('业务术语'), kind: '术语' },
  { key: 'analytics-semantic-rules', assetType: 'rule', title: t('业务规则'), kind: '规则' },
  { key: 'analytics-semantic-metrics', assetType: 'metric', title: t('指标卡片'), kind: '指标' },
]
const qualityDimensionDefinitions = [
  { key: 'completeness', label: t('完整性') },
  { key: 'uniqueness', label: t('唯一性') },
  { key: 'validity', label: t('有效性') },
  { key: 'consistency', label: t('一致性') },
  { key: 'accuracy', label: t('准确性') },
  { key: 'identifiability', label: t('可识别性') },
]

function readValue(value) {
  return value && typeof value === 'object' && 'value' in value ? value.value : value
}

function normalizeQuestionTreeKey(value = '') {
  const key = String(value || '')
    .trim()
    .replace(/\s+/g, '_')
    .replace(/[^\w\u4e00-\u9fa5.-]/g, '_')
    .slice(0, 60) || 'unknown'
  return `question-${key}`
}

function relationKnowledgeDisplayName(item = {}) {
  const source = item.subject_object_name || item.subjectObjectName || ''
  const target = item.object_object_name || item.objectObjectName || ''
  const predicate = item.predicate || item.name || item.displayName || item.display_name || item.label || ''
  if (source && target) return `${source} → ${target}${predicate ? ` · ${predicate}` : ''}`
  return predicate || source || target || t('未命名关系')
}

export function createWorkbenchResourceBuilders(context = {}) {
  const {
    dataAccessStore,
    fieldMappingDefinitions,
    fieldMappingRawDefinitions,
    fieldMappingIgnoredIndex,
    knowledgeAssets,
    ontologyClasses,
    ontologyRelationships,
    ontologyModelJson,
    currentOntologyId,
    workbenchCoverageSummary,
    workbenchQuestionSummary,
    datasourceActionContext,
    projectId,
  } = context

  // 「被忽略的源字段」键集合：忽略记录没有目标属性，会被 normalizeMappingDefinitions
  // 过滤掉，所以必须从**过滤前的原始 mapping-definitions** 抽取（唯一实现见
  // ./workbenchFieldDisposition）。
  //
  // 读取优先用组件级原始定义 ref（每次加载都写入、与 computed 实例无关），
  // 这样即使工厂实例因依赖变化被重建、或某次加载带 isCurrent 竞态守卫，判定也不会丢
  // ——真机故障就是这么来的：画布/树读不到忽略索引，把已忽略字段显示成「未映射」。
  let ignoredIndexCache = { source: null, index: new Set(), detail: new Map() }
  function ignoredFieldIndex() {
    const raw = readValue(fieldMappingRawDefinitions)
    if (Array.isArray(raw) && raw.length) {
      if (ignoredIndexCache.source !== raw) {
        ignoredIndexCache = {
          source: raw,
          index: buildIgnoredSourceFieldIndex(raw),
          detail: buildIgnoredSourceFieldDetailIndex(raw),
        }
      }
      return ignoredIndexCache.index
    }
    const shared = readValue(fieldMappingIgnoredIndex)
    return shared && typeof shared.has === 'function' ? shared : ignoredIndexCache.index
  }

  /** 忽略明细（理由 + 是否已被他处承载）；理由只用于展示，判定只看数据证据。 */
  function ignoredFieldDetailIndex() {
    const raw = readValue(fieldMappingRawDefinitions)
    if (Array.isArray(raw) && raw.length) {
      ignoredFieldIndex()
      return ignoredIndexCache.detail || new Map()
    }
    return ignoredIndexCache.detail || new Map()
  }

  function currentClasses() {
    return readValue(ontologyClasses) || []
  }

  function currentRelationships() {
    return readValue(ontologyRelationships) || []
  }

  function currentModelJson() {
    return readValue(ontologyModelJson) || {}
  }

  function currentOntologyIdValue() {
    return Number(readValue(currentOntologyId) || 0)
  }

  function currentCoverageSummary() {
    return readValue(workbenchCoverageSummary) || {}
  }

  function currentDatasourceActionContext() {
    return readValue(datasourceActionContext) || {}
  }

  function canApply(options = {}) {
    return typeof options.isCurrent !== 'function' || options.isCurrent()
  }

  function isStructuredDatasourceType(type) {
    return structuredDatasourceTypes.includes(normalizeDatasourceType(type)) || isApiDatasourceType(type)
  }

  /**
   * 就绪度摘要（类型/身份）是**浏览器端 UI 提示**，不是树的必需数据：
   * 单测 / Node 环境没有 `window`，请求层（axios + 本地存储读 token）会抛
   * `ReferenceError: window is not defined`（2026-10-11 全量套件反馈：12 条噪声警告）。
   * 这里显式判断环境后跳过，而不是让它抛出来再被 catch 吞掉。
   */
  function canQueryReadinessSummaries() {
    return typeof window !== 'undefined'
  }

  function isFileDatasourceType(type) {
    return fileDatasourceTypes.includes(String(type || '').toLowerCase())
  }

  function resolveDatasourceConnector(type) {
    const matrix = readValue(dataAccessStore?.connectorSupportMatrix) || {}
    const connectors = Array.isArray(matrix.connectors) ? matrix.connectors : []
    const normalizedType = normalizeDatasourceType(type)
    return connectors.find(connector => String(connector?.type || '').trim().toLowerCase() === normalizedType)
  }

  function isApiDatasourceType(type) {
    const normalizedType = normalizeDatasourceType(type)
    const connector = resolveDatasourceConnector(normalizedType)
    return connector?.category === 'api' || isApiDatasourceTypeByContract(normalizedType)
  }

  async function ensureDatasourceConnectorSupportMatrix() {
    const matrix = readValue(dataAccessStore?.connectorSupportMatrix) || {}
    if (Array.isArray(matrix.connectors) && matrix.connectors.length > 0) return matrix
    if (typeof dataAccessStore?.fetchConnectors !== 'function') return matrix
    return dataAccessStore.fetchConnectors(readValue(projectId))
  }

  function datasourceTypeLabel(type) {
    const connector = resolveDatasourceConnector(type)
    const connectorLabel = String(connector?.label || connector?.name || '').trim()
    if (connectorLabel) return connectorLabel.endsWith('数据来源') ? connectorLabel : t('{0} 数据来源', [connectorLabel])
    const map = {
      mysql: t('MySQL 数据来源'),
      postgresql: t('PostgreSQL 数据来源'),
      oracle: t('Oracle 数据来源'),
      sqlserver: t('SQL Server 数据来源'),
      excel: t('Excel 数据来源'),
      csv: t('CSV 数据来源'),
    }
    return map[normalizeDatasourceType(type)] || t('数据来源')
  }

  function apiDatasourceFieldValue(field = {}, config = {}) {
    const value = config[field.key]
    if (value === undefined || value === null || value === '') return '-'
    if (field.control === 'boolean' || typeof value === 'boolean') return value ? t('是') : t('否')
    const option = (field.options || []).find(item => item?.value === value)
    if (option?.label) return option.label
    return typeof value === 'object' ? JSON.stringify(value) : String(value)
  }

  function buildApiDatasourceConnection(type, config = {}) {
    const connector = resolveDatasourceConnector(type)
    const fields = Array.isArray(connector?.form_schema?.fields) ? connector.form_schema.fields : []
    const secretFields = fields.filter(field => field.write_only || field.secret)
    const publicFields = fields.filter(field => !(field.write_only || field.secret))
    const secretConfigured = Boolean(
      config.has_secret
      || config.secret_ref
      || secretFields.some(field => config[field.key] !== undefined && config[field.key] !== null && config[field.key] !== ''),
    )
    return [
      { label: 'Provider', value: connector?.label || connector?.name || type || '-' },
      ...publicFields.map(field => ({
        label: field.label || field.key,
        value: apiDatasourceFieldValue(field, config),
      })),
      ...(secretFields.length
        ? [{ label: t('认证密钥'), value: secretConfigured ? t('已配置') : t('未配置') }]
        : []),
    ]
  }

  function unwrapApiData(response = {}) {
    return response?.data || response || {}
  }

  function normalizeQualityScore(value, fallback = 0) {
    const numeric = Number(value)
    if (!Number.isFinite(numeric)) return fallback
    return Math.max(0, Math.min(100, Math.round(numeric <= 1 ? numeric * 100 : numeric)))
  }

  function normalizeDatasourceQualityLevel(level = '', score = 0) {
    const text = String(level || '').toLowerCase()
    if (['excellent', 'good', 'warning', 'risk', 'poor', 'unknown'].includes(text)) return text
    if (/优秀|很好|优/.test(level)) return 'excellent'
    if (/良好|通过|正常/.test(level)) return 'good'
    if (/一般|警告|关注/.test(level)) return 'warning'
    if (/较差|风险|严重|阻塞|失败/.test(level)) return 'risk'
    if (score >= 90) return 'excellent'
    if (score >= 75) return 'good'
    if (score > 0) return 'warning'
    return 'unknown'
  }

  function datasourceQualityLevelLabel(level = '', score = 0) {
    const normalized = normalizeDatasourceQualityLevel(level, score)
    const labels = {
      excellent: t('优秀'),
      good: t('良好'),
      warning: t('需关注'),
      risk: t('高风险'),
      poor: t('较差'),
      unknown: t('未评估'),
    }
    return labels[normalized] || t('未评估')
  }

  function normalizeQualityDimensionScores(scores = {}) {
    const source = scores && typeof scores === 'object' ? scores : {}
    return qualityDimensionDefinitions.map(item => {
      const rawScore = source[item.key]
        ?? source[item.label]
        ?? source[`${item.key}_score`]
        ?? source[`${item.key}Score`]
      const evaluated = rawScore !== undefined && rawScore !== null && rawScore !== ''
      return {
        key: item.key,
        label: item.label,
        score: evaluated ? normalizeQualityScore(rawScore, 0) : null,
        evaluated,
      }
    })
  }

  function translateQualityDimensionLabel(value = '') {
    const text = String(value || '').trim()
    const normalized = text.toLowerCase()
    const labels = {
      quality: t('数据质量'),
      data_quality: t('数据质量'),
      completeness: t('完整性'),
      uniqueness: t('唯一性'),
      validity: t('有效性'),
      consistency: t('一致性'),
      accuracy: t('准确性'),
      identifiability: t('可识别性'),
      timeliness: t('时效性（历史）'),
      null: t('空值'),
      duplicate: t('重复值'),
      format: '格式',
      enum: t('枚举值'),
    }
    return labels[normalized] || text || t('数据质量')
  }

  function translateQualityLevelLabel(value = '') {
    const text = String(value || '').trim()
    const normalized = text.toLowerCase()
    const labels = {
      blocking: t('阻断'),
      critical: t('严重'),
      high: t('高风险'),
      risk: t('风险'),
      warning: t('需关注'),
      medium: t('中等'),
      low: t('低'),
      suggestion: t('建议'),
      info: t('提示'),
      error: t('异常'),
    }
    return labels[normalized] || text || t('需关注')
  }

  function isGenericQualityIssue(issue = {}) {
    const title = String(issue.title || issue.name || issue.message || '').trim()
    const description = String(issue.description || issue.detail || issue.reason || issue.message || '').trim()
    const hasTarget = Boolean(resolveQualityIssueTableName(issue) || resolveQualityIssueFieldName(issue))
    const genericTitle = !title || /^(问题|质量问题)\s*\d+$/i.test(title)
    const genericDescription = !description || /^存在数据质量问题[。.]?$/i.test(description)
    return !hasTarget && genericTitle && genericDescription
  }

  function resolveQualityIssueTableName(issue = {}) {
    return String(
      issue.table_name
      || issue.tableName
      || issue.table
      || issue.source_table
      || issue.sourceTable
      || issue.table_ref
      || '',
    ).trim()
  }

  function resolveQualityIssueFieldName(issue = {}) {
    return String(
      issue.field_name
      || issue.fieldName
      || issue.field
      || issue.column_name
      || issue.columnName
      || issue.column
      || issue.source_field
      || issue.sourceField
      || '',
    ).trim()
  }

  function buildQualityIssueScopeText(issue = {}) {
    const rawScope = String(issue.scan_scope || issue.scope || issue.data_scope || issue.sample_scope || '').trim().toLowerCase()
    const sampleSize = Number(issue.sample_size || issue.sampleSize || issue.sample_count || issue.sampleCount || issue.total_rows || issue.row_count || 0)
    if (rawScope === 'full' || rawScope === 'full_scan' || rawScope === 'all' || issue.is_full_scan === true) {
      return t('全量检查：基于当前可访问数据范围的全量扫描。')
    }
    if (rawScope === 'sample' || rawScope === 'sampled' || rawScope === 'sampling' || rawScope === '抽样' || sampleSize > 0 || Array.isArray(issue.sample_rows)) {
      return t('抽样检查：来自本次样本{0}，用于建模风险提示，不等同于全量质量审计。', [sampleSize > 0 ? t(' {0} 行', [sampleSize]) : ''])
    }
    return issue.scope_note || issue.scopeNote || t('检查范围未明确，建议重新执行质量评估确认抽样或全量口径。')
  }

  function buildQualityIssueTitle(issue = {}, index = 0) {
    const rawTitle = String(issue.title || issue.name || issue.message || '').trim()
    if (rawTitle && !/^(问题|质量问题)\s*\d+$/i.test(rawTitle) && !/^存在数据质量问题[。.]?$/i.test(rawTitle)) {
      return rawTitle
    }
    const tableName = resolveQualityIssueTableName(issue)
    const fieldName = resolveQualityIssueFieldName(issue)
    const dimension = translateQualityDimensionLabel(issue.dimension || issue.type || issue.category)
    if (tableName && fieldName) return t('{0}.{1} {2}需关注', [tableName, fieldName, dimension])
    if (fieldName) return t('{0} {1}需关注', [fieldName, dimension])
    if (tableName) return t('{0} {1}需关注', [tableName, dimension])
    return t('{0}需关注 {1}', [dimension, index + 1])
  }

  function normalizeQualityIssue(issue = {}, index = 0) {
    if (typeof issue === 'string') {
      const text = issue.trim()
      if (!text || /^存在数据质量问题[。.]?$/i.test(text)) return null
      return { key: `quality-issue-${index}`, title: text, description: '', level: t('需关注'), dimension: t('数据质量') }
    }
    if (isGenericQualityIssue(issue)) return null
    const tableName = resolveQualityIssueTableName(issue)
    const fieldName = resolveQualityIssueFieldName(issue)
    const description = issue.description || issue.detail || issue.reason || ''
    const targetText = [tableName, fieldName].filter(Boolean).join('.')
    const scopeText = issue.scope_note || issue.scopeNote || buildQualityIssueScopeText(issue)
    const detailText = description && !/^存在数据质量问题[。.]?$/i.test(String(description).trim())
      ? String(description).trim()
      : [tableName ? t('表：{0}', [tableName]) : '', fieldName ? t('字段：{0}', [fieldName]) : ''].filter(Boolean).join('，')
    const sampleValues = Array.isArray(issue.sample_values || issue.sampleValues)
      ? (issue.sample_values || issue.sampleValues)
      : [issue.sample_value ?? issue.sampleValue].filter(value => value !== undefined && value !== null && value !== '')
    const resolutionOptions = (Array.isArray(issue.resolution_options || issue.resolutionOptions)
      ? (issue.resolution_options || issue.resolutionOptions)
      : [])
      .map(option => {
        if (typeof option === 'string') return { label: option, description: '' }
        if (!option || typeof option !== 'object') return null
        return {
          action: option.action || '',
          label: option.label || option.action || '',
          description: option.description || '',
        }
      })
      .filter(option => option?.label || option?.description)
    return {
      key: issue.id || issue.key || `quality-issue-${index}`,
      title: buildQualityIssueTitle(issue, index),
      description: [targetText ? t('对象：{0}', [targetText]) : '', detailText, scopeText].filter(Boolean).join('；'),
      level: translateQualityLevelLabel(issue.level || issue.severity || issue.status),
      dimension: translateQualityDimensionLabel(issue.dimension || issue.type || issue.category),
      tableName,
      fieldName,
      targetText,
      findingId: String(
        issue.finding_id || issue.findingId
        || (issue.source_ref && typeof issue.source_ref === 'object' ? issue.source_ref.finding_id : '')
        || '',
      ).trim(),
      scopeText,
      scanScope: issue.scan_scope || issue.scope || issue.data_scope || issue.sample_scope || '',
      sampleSize: Number(issue.sample_size || issue.sampleSize || issue.sample_count || issue.sampleCount || 0),
      affectedCount: Number(issue.affected_count ?? issue.affectedCount ?? 0),
      affectedRowCount: Number(issue.affected_row_count ?? issue.affectedRowCount ?? issue.affected_count ?? issue.affectedCount ?? 0),
      sampleValues,
      resolutionOptions,
      sourceIssue: issue,
    }
  }

  function normalizeQualityLookupText(value = '') {
    return String(value || '').trim().toLowerCase()
  }

  function qualityIssueTextForMatching(issue = {}) {
    const source = issue.sourceIssue && typeof issue.sourceIssue === 'object' ? issue.sourceIssue : issue
    return [
      issue.title,
      issue.description,
      issue.dimension,
      issue.targetText,
      source.title,
      source.name,
      source.message,
      source.description,
      source.detail,
      source.reason,
      source.recommendation,
      source.table_name,
      source.tableName,
      source.field_name,
      source.fieldName,
      source.column_name,
      source.columnName,
      source.column,
      source.field,
    ].filter(Boolean).join(' ').toLowerCase()
  }

  function qualityIssueFieldCandidates(field = {}) {
    const raw = field.raw || {}
    return uniqueNonEmptyStrings([
      field.name,
      field.alias,
      field.title,
      raw.name,
      raw.column_name,
      raw.columnName,
      raw.field_name,
      raw.fieldName,
      raw.comment,
      raw.column_comment,
      raw.columnComment,
      raw.field_comment,
      raw.fieldComment,
      raw.label,
      raw.title,
    ]).map(normalizeQualityLookupText).filter(Boolean)
  }

  function issueMentionsField(issue = {}, field = {}) {
    const text = qualityIssueTextForMatching(issue)
    if (!text) return false
    return qualityIssueFieldCandidates(field).some(candidate => text.includes(candidate))
  }

  function issueMatchesTable(issue = {}, tableName = '', fields = []) {
    const issueTable = normalizeQualityLookupText(issue.tableName || resolveQualityIssueTableName(issue))
    const normalizedTable = normalizeQualityLookupText(tableName)
    if (issueTable && normalizedTable) {
      return issueTable === normalizedTable || issueTable.split('.').pop() === normalizedTable
    }
    return fields.some(field => issueMentionsField(issue, field))
  }

  function enrichQualityIssuesWithTableContext(issues = [], tableName = '', fields = []) {
    const normalizedTable = normalizeQualityLookupText(tableName)
    return (Array.isArray(issues) ? issues : [])
      .filter(issue => issueMatchesTable(issue, tableName, fields))
      .map(issue => {
        const explicitField = normalizeQualityLookupText(issue.fieldName || resolveQualityIssueFieldName(issue))
        const matchedFields = fields.filter(field => {
          const fieldName = normalizeQualityLookupText(field.name)
          if (explicitField && fieldName) return explicitField === fieldName
          return !explicitField && issueMentionsField(issue, field)
        })
        const matchedField = matchedFields.length === 1 ? matchedFields[0] : null
        return {
          ...issue,
          sourceIssue: issue.sourceIssue || issue,
          tableName: issue.tableName || tableName,
          fieldName: issue.fieldName || matchedField?.name || '',
          targetText: issue.targetText || [normalizedTable ? tableName : '', issue.fieldName || matchedField?.name || ''].filter(Boolean).join('.'),
        }
      })
  }

  function qualityIssueToDrawerRow(issue = {}) {
    return {
      name: issue.title,
      alias: issue.description || issue.dimension,
      type: issue.dimension,
      status: issue.level,
      target: issue.targetText,
      scopeText: issue.scopeText,
      affectedCount: issue.affectedCount,
      affectedRowCount: issue.affectedRowCount,
      sampleValues: issue.sampleValues || [],
      resolutionOptions: issue.resolutionOptions || [],
      sourceIssue: issue.sourceIssue || issue,
    }
  }

  function normalizeQualityReportArtifacts(artifacts = []) {
    const titleByType = {
      quality_report_html: t('质量评估总览（HTML）'),
      quality_report_xlsx: t('质量问题明细台账（Excel）'),
    }
    return (Array.isArray(artifacts) ? artifacts : [])
      .map((item) => {
        if (!item || typeof item !== 'object') return null
        const artifactType = String(item.artifact_type || item.type || '').trim()
        const previewUrl = String(item.preview_url || item.previewUrl || '').trim()
        const downloadUrl = String(item.download_url || item.downloadUrl || '').trim()
        if (!previewUrl && !downloadUrl) return null
        const fileName = String(item.file_name || item.name || '').trim()
        return {
          ...item,
          artifact_id: String(item.artifact_id || item.id || '').trim() || undefined,
          artifact_type: artifactType,
          title: String(item.title || titleByType[artifactType] || fileName || t('质量评估报告文件')).trim(),
          file_name: fileName || undefined,
          summary: String(item.summary || '').trim(),
          mime_type: String(item.mime_type || item.mimeType || '').trim(),
          preview_url: previewUrl,
          download_url: downloadUrl,
        }
      })
      .filter(Boolean)
  }

  function normalizeDatasourceQualityReport(response = {}) {
    const report = unwrapApiData(response)
    const rawScore = report.overall_score ?? report.quality_score
    const reportSummary = report.summary && typeof report.summary === 'object' ? report.summary : {}
    const authoritativeCount = Number(reportSummary.authoritative_dimension_count ?? 0)
    const hasCompleteEvidence = authoritativeCount >= 6 || Number(reportSummary.evidence_coverage ?? 0) >= 1
    const evidenceCoverageComplete = hasCompleteEvidence
    const score = rawScore === undefined || rawScore === null || rawScore === '' || !hasCompleteEvidence
      ? null
      : normalizeQualityScore(rawScore, 0)
    const status = report.status || (score !== null ? 'completed' : 'pending')
    const level = hasCompleteEvidence
      ? normalizeDatasourceQualityLevel(report.quality_level, score)
      : 'unknown'
    const unassessedDimensions = new Set(
      Array.isArray(reportSummary.unassessed_dimensions) ? reportSummary.unassessed_dimensions : [],
    )
    const evidenceByDimension = reportSummary.dimension_evidence && typeof reportSummary.dimension_evidence === 'object'
      ? reportSummary.dimension_evidence
      : {}
    const confidenceByDimension = reportSummary.dimension_confidence && typeof reportSummary.dimension_confidence === 'object'
      ? reportSummary.dimension_confidence
      : {}
    const dimensions = normalizeQualityDimensionScores(report.dimension_scores)
      .map(item => {
        const confidence = String(confidenceByDimension[item.key] || '').toLowerCase()
        const evidence = String(evidenceByDimension[item.key] || '').toLowerCase()
        const authoritative = ['deterministic', 'business_rule'].includes(confidence)
          || ['source_constraint', 'source_aggregate', 'persisted_full_scan', 'columnar_full_scan', 'reference_dataset', 'reconciliation'].includes(evidence)
        return authoritative && !unassessedDimensions.has(item.key) && item.evaluated
          ? item
          : { ...item, score: null, evaluated: false }
      })
    const issues = (Array.isArray(report.issues) ? report.issues : []).map(normalizeQualityIssue).filter(Boolean)
    const recommendations = Array.isArray(report.recommendations)
      ? report.recommendations.map((item, index) => (typeof item === 'string' ? { key: `quality-rec-${index}`, title: item } : {
          key: item.id || item.key || `quality-rec-${index}`,
          title: item.title || item.name || item.message || item.description || t('建议 {0}', [index + 1]),
          description: item.description || item.reason || '',
        }))
      : []
    const reportArtifacts = report.artifacts || report.artifact_refs || report.report_artifacts
    return {
      reportId: report.report_id || report.bundle_id || '',
      qualityRunId: String(
        (report.report_data && typeof report.report_data === 'object' ? report.report_data.quality_run_id : '')
        || report.quality_run_id
        || '',
      ).trim(),
      status,
      hasReport: status === 'completed' || score !== null || Boolean(report.report_id || report.bundle_id),
      score,
      authoritativeDimensionCount: authoritativeCount,
      evidenceCoverage: Number(reportSummary.evidence_coverage ?? 0),
      evidenceCoverageComplete,
      level,
      levelLabel: datasourceQualityLevelLabel(level, score),
      dimensions,
      summary: report.summary || {},
      issues,
      recommendations,
      tables: Array.isArray(report.tables) ? report.tables : [],
      artifacts: normalizeQualityReportArtifacts(reportArtifacts),
      completedAt: report.completed_at || report.updated_at || '',
      message: report.message || '',
      source: report._source || report.trigger_source || '',
    }
  }

  function buildDatasourceQualitySummary(qualityReport = {}, fields = []) {
    const issueCount = Array.isArray(qualityReport.issues) ? qualityReport.issues.length : 0
    const levelLabel = qualityReport.levelLabel || datasourceQualityLevelLabel(qualityReport.level, qualityReport.score)
    const authoritativeCount = Number(
      qualityReport.authoritativeDimensionCount
      ?? qualityReport.summary?.authoritative_dimension_count
      ?? 0,
    )
    const status = qualityReport.hasReport && qualityReport.score !== null
      ? t('{0}分 {1}', [qualityReport.score, levelLabel])
      : qualityReport.hasReport && authoritativeCount > 0
        ? t('部分评估 · {0}/6 维度', [authoritativeCount])
        : t('待评估')
    return {
      hasQualitySource: Boolean(qualityReport.hasReport),
      status,
      score: qualityReport.score,
      level: qualityReport.level || 'unknown',
      issueCount,
      blockingIssues: (qualityReport.issues || []).filter(item => /阻塞|严重|高|critical|error/i.test(String(item.level || ''))).length,
      fieldCount: fields.length,
      updatedAt: displayDate(qualityReport.completedAt),
    }
  }

  function findTableQualityReport(qualityReport = {}, tableName = '') {
    const normalized = String(tableName || '').trim().toLowerCase()
    if (!normalized || !Array.isArray(qualityReport.tables)) return null
    return qualityReport.tables.find(item => String(
      item.table_name || item.tableName || item.name || item.sheet_name || item.sheetName || '',
    ).trim().toLowerCase() === normalized) || null
  }

  function normalizeSourceFields(definition = {}) {
    const source = definition.source || {}
    const fields = []
    // 后端 payload 同时携带 source（单字段投影）与 source_fields（同名单字段镜像），
    // 不按 (数据来源::表::字段) 去重会把一条单字段映射算成两个来源字段，
    // 导致数据来源画布把所有字段误判为“多源合并”。
    const seen = new Set()
    const push = (item = {}) => {
      const tableName = String(item.tableName || '').trim()
      const fieldName = String(item.fieldName || '').trim()
      if (!fieldName) return
      const key = [String(item.datasourceId || '').trim(), tableName, fieldName].join('::').toLowerCase()
      if (seen.has(key)) return
      seen.add(key)
      fields.push(item)
    }
    if (source.table_name || source.field_name) {
      push({
        tableName: source.table_name || '',
        fieldName: source.field_name || '',
        fieldType: source.field_type || '',
        fieldComment: source.field_comment || '',
        datasourceId: source.datasource_id,
      })
    }
    for (const item of definition.source_fields || definition.sourceFields || []) {
      push({
        tableName: item.table_name || item.tableName || source.table_name || '',
        fieldName: item.field_name || item.fieldName || '',
        fieldType: item.field_type || item.type || '',
        fieldComment: item.field_comment || item.comment || item.label || '',
        datasourceId: item.datasource_id || source.datasource_id,
      })
    }
    return fields
  }

  function normalizeRawSourceFields(definition = {}) {
    return normalizeSourceFields(definition).map(item => ({
      datasource_id: Number(item.datasourceId || 0),
      table_name: item.tableName || '',
      field_name: item.fieldName || '',
      field_type: item.fieldType || '',
      field_comment: item.fieldComment || '',
    }))
  }

function resolveConfiguredRuleStatus(...ruleCandidates) {
  const hasRule = ruleCandidates.some(value => String(value || '').trim() && !String(value || '').includes('缺失'))
  return hasRule ? t('已配置规则') : t('规则缺失')
}

function normalizeMappingDisposition(value = '') {
  const token = String(value || '').trim().toLowerCase()
  return ['ignored', 'unresolved'].includes(token) ? token : ''
}

function mappingDispositionLabel(value = '', fallback = t('已映射')) {
  const disposition = normalizeMappingDisposition(value)
  if (disposition === 'ignored') return t('已忽略')
  if (disposition === 'unresolved') return t('待处理')
  return fallback
}

  function normalizeMappingDefinition(definition = {}) {
    const target = definition.target || {}
    const semantic = definition.semantic_mapping || {}
    const sourceFields = normalizeSourceFields(definition)
    const source = sourceFields[0] || {}
    const stableMappingId = definition.mapping_key || definition.mappingId || definition.mapping_id || definition.id || ''
    const mappingType = resolveMappingDefinitionType({
      ...definition,
      rawDefinition: definition,
      ruleMappingType: definition.rule_mapping_type || definition.ruleMappingType,
    })
    const mappingRule = firstUserFacingMappingRule([
      definition.rule_summary,
      semantic.transform_description,
      semantic.reasoning_summary,
    ]) || mappingTypeDisplayLabel(mappingType)
    const executionRule = firstUserFacingMappingRule([
      definition.rule_summary,
      semantic.transform_description,
    ]) || mappingRule || mappingTypeDisplayLabel(mappingType)
    const ruleCanvasStatus = String(definition.rule_canvas_status || definition.ruleCanvasStatus || '').trim().toLowerCase()
    const ruleIrStatus = String(definition.rule_ir_status || definition.ruleIrStatus || '').trim().toLowerCase()
    const hasExecutableRule = definition.has_executable_rule === true
      || definition.hasExecutableRule === true
      || (
        ['ready', 'published'].includes(ruleCanvasStatus)
        && ['ready', 'published'].includes(ruleIrStatus)
      )
    const normalizedTarget = buildMappingTargetIdentity(
      target.entity_key || target.entityKey || target.class_name || target.className || definition.targetClass || '',
      target.attribute_name || target.attributeName || definition.targetAttribute || '',
    )
    const normalized = {
      id: stableMappingId,
      mappingId: stableMappingId,
      rawDefinitionId: definition.id || '',
      mappingKey: definition.mapping_key || stableMappingId,
      rawDefinition: definition,
      status: normalizeMappingDisposition(definition.status),
      sourceFields,
      sourceTable: source.tableName || definition.sourceTable || '',
      sourceField: source.fieldName || definition.sourceField || '',
      targetClass: normalizedTarget.className,
      targetClassAlias: target.class_alias || target.classAlias || definition.targetClassAlias || '',
      targetAttribute: normalizedTarget.attributeName,
      targetAttributeAlias: target.attribute_alias || target.attributeAlias || definition.targetAttributeAlias || '',
      mappingType,
      mappingRule,
      executionRule,
      ruleCanvasStatus: ruleCanvasStatus || 'missing',
      ruleIrStatus: ruleIrStatus || 'missing',
      ruleVersionId: definition.rule_version_id || definition.ruleVersionId || null,
      hasExecutableRule,
      ruleStatus: hasExecutableRule
        ? (mappingType === 'identity' ? t('身份规则') : mappingType === 'direct' ? t('直接映射') : t('已配置规则'))
        : ruleCanvasStatus === 'draft' ? t('配置不完整') : t('规则缺失'),
    }
    normalized.mappingPresentation = resolveMappingPresentation(normalized)
    normalized.ruleStatus = normalized.mappingPresentation.statusLabel
    return normalized
  }

  function normalizeMappingDefinitions(definitions = []) {
    return (Array.isArray(definitions) ? definitions : [])
      .map(definition => normalizeMappingDefinition(definition))
      .filter(definition => definition.sourceField && definition.targetClass && definition.targetAttribute)
  }

  function effectiveMappingDefinitions() {
    return readValue(fieldMappingDefinitions) || []
  }

  function findStructuredFieldMappings(datasourceId, tableName, fieldName) {
    const normalizedDatasourceId = String(datasourceId || '').trim()
    const normalizedTable = String(tableName || '').toLowerCase()
    const normalizedField = String(fieldName || '').toLowerCase()
    return effectiveMappingDefinitions().filter(definition => {
      const candidates = definition.sourceFields?.length
        ? definition.sourceFields
        : [{ tableName: definition.sourceTable, fieldName: definition.sourceField }]
      return candidates.some(item => {
        const itemDatasourceId = String(item.datasourceId || item.datasource_id || definition.source?.datasource_id || '').trim()
        const datasourceMatches = !normalizedDatasourceId || !itemDatasourceId || itemDatasourceId === normalizedDatasourceId
        const tableMatches = !item.tableName || String(item.tableName).toLowerCase() === normalizedTable
        const fieldMatches = String(item.fieldName || '').toLowerCase() === normalizedField
        return datasourceMatches && tableMatches && fieldMatches
      })
    }).map(definition => ({
      mappingId: definition.mappingId || definition.mappingKey || definition.id,
      rawDefinitionId: definition.rawDefinitionId || definition.rawDefinition?.id || '',
      mappingKey: definition.mappingKey || definition.rawDefinition?.mapping_key || definition.id,
      rawDefinition: definition.rawDefinition,
      className: definition.targetClass,
      classAlias: definition.targetClassAlias || '',
      attributeName: definition.targetAttribute,
      attributeAlias: definition.targetAttributeAlias || '',
      role: definition.mappingType === 'identity' ? t('身份规则') : t('普通属性'),
      status: mappingDispositionLabel(definition.status),
      mappingRule: definition.mappingRule || t('直接字段映射'),
      executionRule: definition.executionRule || definition.mappingRule || t('直接字段映射'),
      ruleStatus: definition.mappingPresentation?.statusLabel
        || resolveMappingPresentation(definition).statusLabel
        || definition.ruleStatus
        || resolveConfiguredRuleStatus(definition.mappingRule, definition.executionRule),
      mappingType: definition.mappingType || 'direct',
      mappingPresentation: definition.mappingPresentation || resolveMappingPresentation(definition),
    }))
  }

  function buildKnowledgeReferenceKey(knowledgeType = '', knowledgeId = '') {
    return `${String(knowledgeType || '').trim().toLowerCase()}:${String(knowledgeId || '').trim()}`
  }

  function emptyKnowledgeReferences() {
    return {
      referenced: false,
      referenceCount: 0,
      classNames: [],
      relationKey: '',
      relationName: '',
      targets: [],
      rows: [],
    }
  }

  function normalizeKnowledgeReferenceTarget(row = {}) {
    const targetType = String(row.target_type || row.targetType || '').toLowerCase()
    const targetKey = String(row.target_key || row.targetKey || '').trim()
    const target = {
      targetType,
      targetKey,
      referenceRole: row.reference_role || row.referenceRole || '',
      confidence: row.confidence,
      reason: row.reason || '',
    }
    if (targetType === 'attribute' && targetKey.includes('.')) {
      target.className = targetKey.split('.')[0]
      target.attributeName = targetKey.split('.').slice(1).join('.')
    } else if (targetType === 'object') {
      target.className = targetKey
    } else if (targetType === 'relation' || targetType === 'relationship') {
      target.relationKey = targetKey
      target.relationName = row.metadata?.relation_name || row.metadata_json?.relation_name || targetKey
    }
    return target
  }

  function buildKnowledgeReferenceIndex(rows = []) {
    const index = new Map()
    ;(Array.isArray(rows) ? rows : []).forEach(row => {
      const key = buildKnowledgeReferenceKey(row.knowledge_type || row.knowledgeType, row.knowledge_id || row.knowledgeId)
      if (!key || key.endsWith(':')) return
      const current = index.get(key) || emptyKnowledgeReferences()
      const target = normalizeKnowledgeReferenceTarget(row)
      const classNames = uniqueNonEmptyStrings([
        ...current.classNames,
        target.className,
      ])
      const relationKey = current.relationKey || target.relationKey || ''
      index.set(key, {
        referenced: true,
        referenceCount: current.referenceCount + 1,
        classNames,
        relationKey,
        relationName: current.relationName || target.relationName || '',
        targets: [...current.targets, target],
        rows: [...current.rows, row],
      })
    })
    return index
  }

  function emptyQuestionReferences() {
    return {
      referenced: false,
      referenceCount: 0,
      targets: [],
      rows: [],
      statuses: [],
    }
  }

  function normalizeQuestionReferenceTarget(row = {}) {
    const targetType = String(row.target_type || row.targetType || '').toLowerCase()
    const targetKey = String(row.target_key || row.targetKey || '').trim()
    const target = {
      targetType,
      targetKey,
      supportRole: row.support_role || row.supportRole || '',
      validationStatus: row.validation_status || row.validationStatus || 'unverified',
      missingReason: row.missing_reason || row.missingReason || '',
      confidence: row.confidence,
      reason: row.reason || '',
      metadata: row.metadata || row.metadata_json || {},
      raw: row,
    }
    if (targetType === 'attribute' && targetKey.includes('.')) {
      target.className = targetKey.split('.')[0]
      target.attributeName = targetKey.split('.').slice(1).join('.')
    } else if (targetType === 'object') {
      target.className = targetKey
    } else if (targetType === 'relation' || targetType === 'relationship') {
      target.relationKey = targetKey
    }
    return target
  }

  function buildQuestionReferenceIndex(rows = []) {
    const index = new Map()
    ;(Array.isArray(rows) ? rows : []).forEach(row => {
      const key = String(row.question_id || row.questionId || '').trim()
      if (!key) return
      const current = index.get(key) || emptyQuestionReferences()
      const target = normalizeQuestionReferenceTarget(row)
      index.set(key, {
        referenced: current.referenced || target.validationStatus === 'supported' || target.validationStatus === 'partial',
        referenceCount: current.referenceCount + 1,
        targets: [...current.targets, target],
        rows: [...current.rows, row],
        statuses: uniqueNonEmptyStrings([...current.statuses, target.validationStatus]),
      })
    })
    return index
  }

  function resolveQuestionReferenceKey(item = {}) {
    return String(item.question_id || item.questionId || item.id || '').trim()
  }

  function buildCanonicalEntityIndex(rows = []) {
    const index = new Map()
    for (const entity of Array.isArray(rows) ? rows : []) {
      const entityType = String(entity.entity_type || entity.entityType || '').toLowerCase()
      const assetIds = Array.isArray(entity.merged_asset_ids)
        ? entity.merged_asset_ids
        : Array.isArray(entity.mergedAssetIds)
          ? entity.mergedAssetIds
          : []
      for (const assetId of assetIds) {
        const key = buildKnowledgeReferenceKey(entityType, assetId)
        if (key && !key.endsWith(':')) index.set(key, entity)
      }
    }
    return index
  }

  function resolveKnowledgeCanonicalEntity(item = {}, assetType = '', canonicalEntityIndex = new Map()) {
    const mergeDecision = item.merge_decision || item.mergeDecision || {}
    const canonicalEntityId = mergeDecision.canonical_entity_id || mergeDecision.canonicalEntityId
    const byAsset = canonicalEntityIndex.get(buildKnowledgeReferenceKey(assetType, item.id))
    if (!byAsset && !canonicalEntityId) return null
    if (byAsset) return byAsset
    for (const entity of canonicalEntityIndex.values()) {
      if (String(entity.id || '') === String(canonicalEntityId || '')) return entity
    }
    return null
  }

  function decorateKnowledgeRows(rows = [], assetType = '', referenceIndex = new Map(), questionReferenceIndex = new Map(), canonicalEntityIndex = new Map()) {
    return (rows || []).map(item => {
      const indexedRefs = referenceIndex.get(buildKnowledgeReferenceKey(assetType, item.id)) || emptyKnowledgeReferences()
      // 引用事实有两个来源：单独加载的引用索引（带 metadata/confidence）与资产自带的落点（后端列表接口）。
      // 有索引时以索引为准，索引没加载（或该资产无记录）时用落点兜底，避免"读不到"显示成"没被用上"。
      const refs = resolveKnowledgeReferences(item, indexedRefs)
      const status = knowledgeAssetStatus(item)
      const canonicalEntity = resolveKnowledgeCanonicalEntity(item, assetType, canonicalEntityIndex)
      const questionRefs = assetType === 'question'
        ? (questionReferenceIndex.get(resolveQuestionReferenceKey(item)) || emptyQuestionReferences())
        : emptyQuestionReferences()
      return {
        ...item,
        ontologyReferences: refs,
        questionOntologyReferences: questionRefs,
        canonicalEntity,
        canonicalEntityId: canonicalEntity?.id || item.merge_decision?.canonical_entity_id || item.mergeDecision?.canonicalEntityId || null,
        knowledgeReferenced: refs.referenced,
        referenceStatus: refs.referenced ? t('已引用') : t('未引用'),
        knowledgeStatus: status,
        knowledgeStatusLabel: status.effectiveLabel,
        knowledgeStatusTone: status.tone,
        knowledgeAdoptionSummary: status.adoptionSummary,
      }
    })
  }

  function buildQuestionValidationIndex(summaryResponse = {}) {
    const data = summaryResponse?.data || summaryResponse || {}
    const rows = Array.isArray(data.question_rows) ? data.question_rows : []
    const index = new Map()
    for (const row of rows) {
      const key = row.question_id || row.questionId || row.id
      if (key) index.set(String(key), row)
    }
    return index
  }

  function mergeQuestionValidationRows(questions = [], validationIndex = new Map()) {
    return questions.map(item => {
      const publicId = item.question_id || item.questionId || item.id
      const validation = validationIndex.get(String(publicId || ''))
      if (!validation) return item
      return {
        ...item,
        ...validation,
        latestValidation: validation,
        // The validation summary is authoritative only for validation fields;
        // keep the full question DTO's provenance and definition fields.
        title: item.title || validation.title,
        question_text: item.question_text || validation.question_text,
        question_set_name: item.question_set_name || validation.question_set_name,
        origin: validation.origin || item.origin,
        created_by: validation.created_by ?? item.created_by,
        created_by_name: validation.created_by_name || item.created_by_name,
        created_at: validation.created_at || item.created_at,
        updated_at: validation.updated_at || item.updated_at,
        expected_entities: item.expected_entities?.length ? item.expected_entities : (validation.expected_entities || []),
        expected_relations: item.expected_relations?.length ? item.expected_relations : (validation.expected_relations || []),
        expected_attributes: item.expected_attributes?.length ? item.expected_attributes : (validation.expected_attributes || []),
        expected_datasources: item.expected_datasources?.length ? item.expected_datasources : (validation.expected_datasources || []),
        validation_status: validation.validation_status || validation.validationStatus || item.validation_status,
        validationStatus: validation.validation_status || validation.validationStatus || item.validationStatus,
        validationStatusLabel: validation.status_label || validation.statusLabel || '',
        validationEvidencePath: validation.evidence_path || validation.evidencePath || [],
        modelGaps: validation.model_gaps || validation.modelGaps || [],
        answerability_score: validation.answerability_score ?? validation.answerabilityScore ?? item.answerability_score,
        answerabilityScore: validation.answerability_score ?? validation.answerabilityScore ?? item.answerabilityScore,
        coverage_score: validation.coverage_score ?? validation.coverageScore ?? item.coverage_score,
        coverageScore: validation.coverage_score ?? validation.coverageScore ?? item.coverageScore,
      }
    })
  }

  function buildKnowledgeAssetNode(group = {}, item = {}) {
    /**
     * 已经是"自带节点语义"的行（如业务问题节点 `nodeType: 'business-question'`，用户 2026-09-25
     * 把业务问题归到知识资产）直接透传：保留它自己的 nodeType / priority / validationStatus /
     * payload / questionOntologyReferences，否则会被包装成 knowledge-asset，丢掉优先级角标、
     * 行级编辑删除和依据链浮框。
     */
    if (item.nodeType) {
      const passthroughTitle = group.name(item) || item.title || t('未命名')
      return {
        ...item,
        key: `${group.key}-${item.key || item.questionId || passthroughTitle}`,
        title: item.title || passthroughTitle,
        kind: item.kind || group.kind,
        defaultDrawerTab: item.defaultDrawerTab || group.tab,
      }
    }
    const ontologyReferences = item.ontologyReferences || emptyKnowledgeReferences()
    const title = group.name(item) || t('未命名知识')
    const status = item.knowledgeStatus || knowledgeAssetStatus(item)
    return {
      key: `${group.key}-${item.id || title}`,
      title,
      kind: group.kind,
      summary: item.definition || item.description || item.sourceSummary || item.source_summary || '',
      nodeType: 'knowledge-asset',
      knowledgeAssetType: group.assetType,
      ontologyReferences,
      knowledgeReferenced: ontologyReferences.referenced,
      referenceStatus: ontologyReferences.referenced ? t('已引用') : t('未引用'),
      knowledgeStatus: status,
      knowledgeStatusLabel: status.effectiveLabel,
      knowledgeStatusTone: status.tone,
      knowledgeAdoptionSummary: status.adoptionSummary,
      defaultDrawerTab: group.tab,
      payload: item,
    }
  }

  function buildKnowledgeWorkbenchTree(groups = []) {
    // 空分类也保留骨架节点（不因没有素材而整体隐藏），让用户仍能从
    // 每个分类上手动新增候选对象/关系/术语/规则/流程，而不是只能靠文档提取。
    return groups.map(group => ({
      key: group.key,
      title: group.title,
      kind: group.kind,
      summary: t('{0} 条', [group.rows?.length || 0]),
      // 分类说明：树里做成区块头部的第二行，讲清这一层是什么、为什么重要
      subtitle: group.description || '',
      memberCount: group.rows?.length || 0,
      nodeType: 'knowledge-group',
      defaultDrawerTab: 'detail',
      payload: { assetType: group.assetType, rows: group.rows || [] },
      children: (group.rows || []).map(item => buildKnowledgeAssetNode(group, item)),
    }))
  }

  function normalizeAnalyticsSemanticAsset(item = {}) {
    const metadata = item.metadata || item.metadata_json || {}
    const smartqa = metadata.smartqa || {}
    return {
      ...item,
      id: item.id,
      assetType: item.asset_type || item.assetType || '',
      name: item.name || item.term || item.title || '',
      description: item.description || item.definition || '',
      expression: item.expression || '',
      conditions: Array.isArray(item.conditions) ? item.conditions : [],
      aliases: Array.isArray(item.aliases) ? item.aliases : [],
      ontologyRefs: item.ontology_refs || item.ontologyRefs || [],
      fieldRefs: item.field_refs || item.fieldRefs || [],
      questionRefs: item.question_refs || item.questionRefs || [],
      evidenceRefs: item.evidence_refs || item.evidenceRefs || [],
      status: item.status || 'confirmed',
      confidence: Number(item.confidence || 0),
      metadata,
      termExample: smartqa.termExample || smartqa.term_example || '',
      knowledgeTags: smartqa.knowledgeTags || smartqa.knowledge_tags || metadata.tags || [],
    }
  }

  function buildAnalyticsSemanticAssetNode(group = {}, item = {}) {
    const asset = normalizeAnalyticsSemanticAsset(item)
    const title = asset.name || `${group.title} ${asset.id || ''}`.trim()
    const relationCount = [
      ...(asset.questionRefs || []),
      ...(asset.ontologyRefs || []),
      ...(asset.fieldRefs || []),
      ...(asset.evidenceRefs || []),
    ].length
    const subtitle = asset.assetType === 'metric' && asset.expression
      ? t('口径：{0}', [String(asset.expression).slice(0, 60)])
      : asset.description || ''
    return {
      key: `analytics-semantic-${asset.assetType}-${asset.id || title}`,
      title,
      subtitle,
      kind: group.kind,
      summary: relationCount ? t('{0} 个关联', [relationCount]) : '',
      nodeType: 'analytics-semantic-asset',
      analyticsSemanticType: asset.assetType,
      status: asset.status,
      payload: asset,
      defaultDrawerTab: 'detail',
    }
  }

  function buildAnalyticsSemanticWorkbenchTree(rows = []) {
    const byType = new Map()
    for (const item of rows || []) {
      const asset = normalizeAnalyticsSemanticAsset(item)
      if (!asset.assetType) continue
      const list = byType.get(asset.assetType) || []
      list.push(asset)
      byType.set(asset.assetType, list)
    }
    return analyticsSemanticTypeGroups.map(group => {
      const groupRows = byType.get(group.assetType) || []
      return {
        key: group.key,
        title: group.title,
        subtitle: group.kind,
        kind: group.kind,
        summary: t('{0} 条', [groupRows.length]),
        nodeType: 'analytics-semantic-group',
        analyticsSemanticType: group.assetType,
        payload: { ...group, rows: groupRows },
        defaultDrawerTab: 'detail',
        children: groupRows.map(item => buildAnalyticsSemanticAssetNode(group, item)),
      }
    })
  }

  function buildQuestionWorkbenchTree(questions = []) {
    const rows = (Array.isArray(questions) ? questions : [])
      .map((item, index) => {
        const publicId = item.question_id || item.questionId || item.id || ''
        const questionText = resolveBusinessQuestionText(item, t('业务问题 {0}', [index + 1]))
        const priority = resolveBusinessQuestionPriority(item)
        const latestValidation = item.latestValidation || {}
        const validationStatus = latestValidation.validation_status
          || latestValidation.validationStatus
          || item.validation_status
          || item.validationStatus
          || 'not_validated'
        return {
          key: normalizeQuestionTreeKey(publicId || questionText),
          title: questionText,
          subtitle: item.question_set_name || item.questionSetName || t('未分组问题'),
          kind: t('业务问题'),
          summary: '',
          priority,
          priorityLabel: resolveBusinessQuestionPriorityLabel(priority),
          nodeType: 'business-question',
          defaultDrawerTab: 'detail',
          questionId: publicId || questionText,
          validationStatus,
          coverageScore: latestValidation.coverage_score ?? latestValidation.coverageScore ?? item.coverage_score ?? item.coverageScore,
          payload: item,
          questionOntologyReferences: item.questionOntologyReferences || emptyQuestionReferences(),
        }
      })

    const answerableRows = rows.filter(item => questionAnswerabilityGroup(item) === 'answerable')
    const partialRows = rows.filter(item => questionAnswerabilityGroup(item) === 'partial')
    const unanswerableRows = rows.filter(item => questionAnswerabilityGroup(item) === 'unanswerable')
    const unverifiedRows = rows.filter(item => questionAnswerabilityGroup(item) === 'unverified')

    return [
      buildQuestionGroupNode('question-group-answerable', t('可回答'), sortBusinessQuestionRows(answerableRows), 'answerable'),
      buildQuestionGroupNode('question-group-partial', t('部分可回答'), sortBusinessQuestionRows(partialRows), 'partial'),
      buildQuestionGroupNode('question-group-unanswerable', t('不可回答'), sortBusinessQuestionRows(unanswerableRows), 'unanswerable'),
      buildQuestionGroupNode('question-group-unverified', t('未验证'), sortBusinessQuestionRows(unverifiedRows), 'unverified'),
    ].filter(group => group.children.length)
  }

  function resolveBusinessQuestionText(item = {}, fallback = t('业务问题')) {
    return String(item.question_text || item.question || item.text || item.title || item.name || fallback).trim() || fallback
  }

  function resolveBusinessQuestionPriority(item = {}) {
    const raw = String(item.priority || item.questionPriority || item.priority_level || '').trim().toLowerCase()
    const aliases = {
      '核心': 'core',
      '高': 'high',
      '中': 'medium',
      '低': 'low',
      important: 'high',
      normal: 'medium',
    }
    return aliases[raw] || (['core', 'high', 'medium', 'low'].includes(raw) ? raw : 'medium')
  }

  function resolveBusinessQuestionPriorityLabel(priority = '') {
    return {
      core: t('核心'),
      high: t('高'),
      medium: t('中'),
      low: t('低'),
    }[resolveBusinessQuestionPriority({ priority })] || t('中')
  }

  function sortBusinessQuestionRows(rows = []) {
    const weights = { core: 0, high: 1, medium: 2, low: 3 }
    return [...rows].sort((left, right) => {
      const leftWeight = weights[resolveBusinessQuestionPriority(left)] ?? 2
      const rightWeight = weights[resolveBusinessQuestionPriority(right)] ?? 2
      if (leftWeight !== rightWeight) return leftWeight - rightWeight
      return String(left.title || '').localeCompare(String(right.title || ''), 'zh-Hans-CN')
    })
  }

  function buildQuestionGroupNode(key, title, rows, statusKey) {
    return {
      key,
      title,
      kind: t('问题分组'),
      summary: t('{0} 个', [rows.length]),
      nodeType: 'question-group',
      defaultDrawerTab: 'detail',
      payload: { statusKey, count: rows.length },
      children: rows,
    }
  }

  function questionAnswerabilityGroup(item = {}) {
    const status = String(item.validationStatus || item.validation_status || item.latestValidation?.validation_status || item.latestValidation?.validationStatus || '').toLowerCase()
    if (status === 'answerable' || status === 'supported') return 'answerable'
    // ambiguous（口径不清）与 partially_answerable 同为"有路径但有缺口"⇒ 部分可回答（2026-10-24 对齐后端词表）
    if (status === 'partially_answerable' || status === 'partial' || status === 'ambiguous') return 'partial'
    if (status === 'not_answerable' || status === 'unanswerable' || status === 'missing' || status === 'failed') return 'unanswerable'
    return 'unverified'
  }

  function buildSourceFieldDragPayload(node = {}) {
    return {
      key: buildSourceFieldKey(node.tableName, node.title, node.datasourceId),
      datasourceId: node.datasourceId,
      datasourceName: node.datasourceName || '',
      tableName: node.tableName || '',
      fieldName: node.title || '',
      fieldType: node.detail?.basic?.find(item => item.label === '数据类型')?.value || '',
    }
  }

  function parseOntologyPath(value = '') {
    const text = String(value || '').trim()
    if (!text || text === '未映射') return null
    const first = text.split(/[、,，/]/).map(item => item.trim()).find(Boolean) || ''
    const [className, ...attrParts] = first.split('.')
    if (!className || !attrParts.length) return null
    return {
      className,
      attributeName: attrParts.join('.'),
      label: first,
    }
  }

  function getOntologyClassAlias(className = '') {
    if (!className) return ''
    const matched = currentClasses().find(cls => ontologyClassMatches(cls, className))
    return matched?.class_alias || matched?.name_zh || matched?.alias || ''
  }

  function buildFieldRows(table = {}) {
    const datasourceId = table.data_source_id || table.datasourceId || table.datasource_id
    const tableName = table.table_name || table.name
    return (table.columns || []).map((column, index) => {
      const name = normalizeColumnName(column, index)
      // 属性的来源引用不是已保存映射；覆盖统计与明细都不能把它当成映射。
      const mappings = findStructuredFieldMappings(datasourceId, tableName, name)
      const targetLabels = mappings.map(item => `${item.className}.${item.attributeName}`).filter(Boolean)
      const targetAliases = uniqueNonEmptyStrings(mappings.map(item => (
        `${item.classAlias || getOntologyClassAlias(item.className) || item.className}.${item.attributeAlias || item.attributeName}`
      )))
      const primary = mappings[0]
      const mappingRules = uniqueNonEmptyStrings(mappings.map(item => item.mappingRule || t('直接字段映射')))
      // 处置状态（含「已忽略」）走唯一实现：忽略记录没有目标属性，会在下面标成 ignored，
      // 而不是被当成"未映射"（2026-09-17 用户反馈：同一字段树上是已映射、画布上是未映射）。
      const ignored = isIgnoredSourceField(ignoredFieldIndex(), {
        datasourceId,
        tableName,
        fieldName: name,
      })
      // 忽略理由与「内容已被他处承载」的证据（有则展示；没有就只显示已忽略）
      const ignoredDetail = ignored
        ? resolveIgnoredFieldDetail(ignoredFieldDetailIndex(), { datasourceId, tableName, fieldName: name })
        : null
      const disposition = resolveFieldDisposition({
        ignored,
        mappingCount: mappings.length,
        ontology: targetLabels.length ? uniqueNonEmptyStrings(targetLabels).join('、') : '',
        mappings,
      })
      // 用户 2026-10-20：API 数据来源（明道云）的列显示名可能还是字段定义 ID（例如
      // 6acaff…），直接展示就是一串 ID。优先用 display_name；与列名相同就退到字段
      // 定义里的原始中文名/alias（metadata.raw），这样源侧只要有业务名就能读。
      const rawFieldDefinition = column.metadata?.raw || {}
      const explicitAlias = column.display_name || column.displayName || column.semantic_name || column.semanticName || column.comment || column.label || column.business_name || column.businessName || column.description || ''
      const alias = (explicitAlias && String(explicitAlias) !== String(name))
        ? explicitAlias
        : (rawFieldDefinition.name || rawFieldDefinition.alias || primary?.attributeAlias || '')
      return {
        name,
        alias,
        type: column.type || column.data_type || column.inferred_type || 'string',
        nullable: column.nullable === false ? t('否') : t('是'),
        nullRate: formatRate(column.null_rate ?? column.nullRate ?? column.profile?.null_rate),
        enumSummary: buildEnumSummary(column),
        ontology: targetLabels.length ? uniqueNonEmptyStrings(targetLabels).join('、') : t('未映射'),
        mappingTargets: targetAliases.length ? targetAliases.join('；') : t('未映射'),
        role: primary?.role || '',
        status: ignored ? t('已忽略') : primary?.status || t('未映射'),
        disposition,
        ignored,
        ignoredReason: ignoredDetail?.reason || '',
        ignoredCoverageSummary: ignoredDetail?.coverageSummary || '',
        coverageEvidence: ignoredDetail?.coverage || null,
        coveredElsewhere: Boolean(ignoredDetail?.coveredElsewhere),
        ignoredTooltip: fieldDispositionTooltip(disposition, '', ignoredDetail || {}),
        mappings,
        mappingCount: mappings.length,
        mappingSummary: targetLabels.length ? uniqueNonEmptyStrings(targetLabels).join('、') : t('未映射'),
        mappingRules: mappingRules.length ? mappingRules.join('；') : t('暂无规则'),
        raw: column,
        qualitySummary: buildFieldQualitySummary(column),
        qualityIssues: buildFieldQualityIssues(column),
      }
    })
  }

  function summarizeFieldMapping(fields = []) {
    // 覆盖率口径的唯一实现：已忽略算已处置，不计入未映射
    // （与后端 field_mapping 四态口径一致，见 workbenchFieldDisposition）。
    return summarizeFieldDispositions(fields)
  }

  function resolveTableCoverageStats(datasourceId, tableName, fallback = {}) {
    const normalizedDatasourceId = Number(datasourceId || 0)
    const normalizedTableName = String(tableName || '').trim().toLowerCase()
    const rows = Array.isArray(currentCoverageSummary().table_coverage)
      ? currentCoverageSummary().table_coverage
      : []
    const matched = rows.find(row => (
      Number(row.datasource_id || 0) === normalizedDatasourceId
      && String(row.table_name || '').trim().toLowerCase() === normalizedTableName
    ))
    if (!matched) {
      return {
        total: Number(fallback.total || 0),
        modeled: Number(fallback.mapped || 0),
        visibleMapped: Number(fallback.mapped || 0),
        ignored: 0,
        hidden: 0,
        unresolved: 0,
        unmapped: Number(fallback.unmapped || 0),
      }
    }
    const total = Number(matched.field_count || 0)
    const visibleMapped = Number(matched.mapped_field_count || 0)
    const ignored = Number(matched.ignored_field_count || 0)
    const hidden = Number(matched.hidden_field_count || 0)
    const modeled = Number(matched.modeled_field_count ?? (visibleMapped + hidden))
    return {
      total,
      modeled,
      visibleMapped,
      ignored,
      hidden,
      unresolved: Number(matched.unresolved_field_count || 0),
      unmapped: Number(matched.unmapped_field_count ?? Math.max(total - modeled, 0)),
    }
  }

  /**
   * 来源对象种类（后端 `source_object_kind`，缺失 = 物理表）。
   * 视图 / 逻辑数据集 / 文档数据集与物理表在建模、映射、同步上的口径不同：
   * 不标出来用户就会把它们当普通表看（用户 2026-10-10 的能力补齐要求）。
   */
  function resolveSourceObjectKindLabel(table = {}, sourceType = '') {
    const kind = String(
      table.source_object_kind
      || table.sourceObjectKind
      || (table.semantic_metadata || table.semanticMetadata || {}).source_object_kind
      || '',
    ).trim().toLowerCase()
    if (compositionMetadataOf(table)) return t('历史合并快照（待迁移）')
    if (kind === 'view') return t('视图')
    if (kind === 'sql_dataset') return t('SQL 数据集')
    if (kind === 'document_dataset') return t('文档数据集')
    if (kind === 'materialized_view') return t('物化视图')
    if (kind === 'foreign_table') return t('外部表')
    if (kind) return kind
    return isFileDatasourceType(sourceType) ? t('Sheet/表') : t('源表')
  }

  function resolveTableAlias(table = {}) {
    const tableName = String(table.table_name || table.name || table.table_ref || '').trim().toLowerCase()
    const explicitAlias = [
      table.display_name,
      table.displayName,
      table.table_comment,
      table.tableComment,
      table.show_name,
      table.showName,
      table.name_zh,
      table.nameZh,
      table.table_name_zh,
      table.tableNameZh,
      table.chinese_name,
      table.chineseName,
      table.comment,
      table.label,
      table.business_name,
      table.businessName,
      table.description,
      // Historical file schemas used table_ref for the original Chinese Sheet
      // name before table-level semantic names were persisted separately.
      /[\u3400-\u9fff]/.test(String(table.table_ref || table.tableRef || ''))
        ? (table.table_ref || table.tableRef)
        : '',
    ].map(normalizeTableDisplayAlias).find(Boolean) || ''
    if (!explicitAlias || (tableName && explicitAlias.toLowerCase() === tableName)) return ''
    return explicitAlias
  }

  function formatRate(value) {
    if (value === undefined || value === null || value === '') return '-'
    const numeric = Number(value)
    if (!Number.isFinite(numeric)) return String(value)
    return numeric <= 1 ? `${Math.round(numeric * 100)}%` : `${Math.round(numeric)}%`
  }

  function buildEnumSummary(column = {}) {
    const values = column.enum_values || column.enumValues || column.profile?.enum_values || column.profile?.top_values || []
    if (Array.isArray(values) && values.length) {
      return values
        .slice(0, 4)
        .map(item => (typeof item === 'object' ? item.value || item.label || item.name : item))
        .filter(Boolean)
        .join('、')
    }
    const count = column.distinct_count ?? column.distinctCount ?? column.profile?.distinct_count
    return count ? t('{0} 个不同取值', [count]) : '-'
  }

  function fieldQualityMetric(column = {}, camelKey = '', snakeKey = '') {
    return column[snakeKey] ?? column[camelKey] ?? column.profile?.[snakeKey] ?? column.profile?.[camelKey]
  }

  function hasOwnQualityValue(source = {}, keys = []) {
    return keys.some(key => source?.[key] !== undefined && source?.[key] !== null && source?.[key] !== '')
  }

  function hasFieldQualitySource(column = {}) {
    const profile = column.profile || {}
    return Boolean(
      column.quality_status ||
      column.qualityStatus ||
      profile.quality_status ||
      hasOwnQualityValue(column, [
        'null_rate',
        'nullRate',
        'duplicate_rate',
        'duplicateRate',
        'format_issue_rate',
        'formatIssueRate',
        'enum_issue_count',
        'enumIssueCount',
        'enum_values',
        'enumValues',
        'distinct_count',
        'distinctCount',
      ]) ||
      hasOwnQualityValue(profile, [
        'null_rate',
        'nullRate',
        'duplicate_rate',
        'duplicateRate',
        'format_issue_rate',
        'formatIssueRate',
        'enum_issue_count',
        'enumIssueCount',
        'enum_values',
        'enumValues',
        'top_values',
        'distinct_count',
        'distinctCount',
      ])
    )
  }

  function buildFieldQualitySummary(column = {}) {
    const hasQualitySource = hasFieldQualitySource(column)
    return {
      hasQualitySource: hasQualitySource,
      nullRate: formatRate(fieldQualityMetric(column, 'nullRate', 'null_rate')),
      duplicateRate: formatRate(fieldQualityMetric(column, 'duplicateRate', 'duplicate_rate')),
      formatIssueRate: formatRate(fieldQualityMetric(column, 'formatIssueRate', 'format_issue_rate')),
      enumSummary: buildEnumSummary(column),
      status: column.quality_status || column.qualityStatus || column.profile?.quality_status || t('未评估'),
    }
  }

  function buildFieldQualityIssues(column = {}) {
    const summary = buildFieldQualitySummary(column)
    const issues = []
    if (summary.nullRate !== '-' && summary.nullRate !== '0%') issues.push({ name: '空值', alias: `空值率 ${summary.nullRate}`, type: '完整性', status: '需关注' })
    if (summary.duplicateRate !== '-' && summary.duplicateRate !== '0%') issues.push({ name: '重复', alias: `重复率 ${summary.duplicateRate}`, type: '唯一性', status: '需关注' })
    if (summary.formatIssueRate !== '-' && summary.formatIssueRate !== '0%') issues.push({ name: '格式异常', alias: `异常率 ${summary.formatIssueRate}`, type: '有效性', status: '需关注' })
    if (column.enum_issue_count || column.profile?.enum_issue_count) issues.push({ name: '枚举异常', alias: '存在不在标准枚举内的取值', type: '一致性', status: '需关注' })
    return issues
  }

  function resolveTableModelingStatus(fields = []) {
    const total = fields.length
    // 已忽略算已处置（与覆盖率同口径），否则整表忽略的数据来源会被判成"未建模"。
    const handled = summarizeFieldDispositions(fields).handled
    const hasIssues = fields.some(row => (row.qualityIssues || []).length || row.status === '待复核')
    if (hasIssues) return t('存在问题')
    if (total > 0 && handled === total) return t('已生成本体对象')
    if (handled > 0) return t('部分映射')
    return t('未建模')
  }

  function hasTableQualitySource(table = {}, fields = []) {
    const quality = table.quality_summary || table.qualitySummary || table.profile || {}
    return Boolean(
      table.quality_status ||
      table.qualityStatus ||
      hasOwnQualityValue(quality, [
        'status',
        'quality_status',
        'qualityStatus',
        'null_fields',
        'nullFields',
        'duplicate_fields',
        'duplicateFields',
        'format_issue_fields',
        'formatIssueFields',
        'enum_issue_fields',
        'enumIssueFields',
        'row_count',
        'rowCount',
      ]) ||
      fields.some(field => field.qualitySummary?.hasQualitySource)
    )
  }

  function buildTableQualitySummary(table = {}, fields = []) {
    const fieldIssues = fields.flatMap(field => field.qualityIssues || [])
    const quality = table.quality_summary || table.qualitySummary || table.profile || {}
    const hasQualitySource = hasTableQualitySource(table, fields)
    return {
      hasQualitySource: hasQualitySource,
      status: quality.status || table.quality_status || table.qualityStatus || (fieldIssues.length ? t('存在问题') : t('未评估')),
      nullFields: quality.null_fields ?? quality.nullFields ?? fields.filter(field => field.qualitySummary?.nullRate && field.qualitySummary.nullRate !== '-' && field.qualitySummary.nullRate !== '0%').length,
      duplicateFields: quality.duplicate_fields ?? quality.duplicateFields ?? fields.filter(field => field.qualitySummary?.duplicateRate && field.qualitySummary.duplicateRate !== '-' && field.qualitySummary.duplicateRate !== '0%').length,
      formatIssueFields: quality.format_issue_fields ?? quality.formatIssueFields ?? fields.filter(field => field.qualitySummary?.formatIssueRate && field.qualitySummary.formatIssueRate !== '-' && field.qualitySummary.formatIssueRate !== '0%').length,
      enumIssueFields: quality.enum_issue_fields ?? quality.enumIssueFields ?? fieldIssues.filter(issue => issue.name === '枚举异常').length,
      rowCount: table.row_count ?? table.rowCount ?? quality.row_count ?? quality.rowCount ?? '-',
      updatedAt: displayDate(table.updated_at || table.updatedAt),
    }
  }

  function buildPreviewTableKey(table = {}) {
    return [
      table.datasourceId || '',
      table.tableName || table.title || '',
      table.tableRef || '',
      table.schemaName || '',
    ].join('::')
  }

  function resolveTableQualityBadge(qualitySummary = {}, datasourceQualityReport = {}) {
    const tableStatus = String(qualitySummary.status || '').trim()
    if (tableStatus && !['未评估', '质量未评估'].includes(tableStatus)) return tableStatus
    if (datasourceQualityReport?.hasReport) {
      return datasourceQualityReport.levelLabel || datasourceQualityLevelLabel(datasourceQualityReport.level, datasourceQualityReport.score)
    }
    return tableStatus || t('未评估')
  }

  // ── 类型就绪摘要（2026-10-11）────────────────────────────────────────────
  // 树徽标与「编辑表信息」弹框读同一份 `type-readiness`（GET sources/{id}/type-readiness）：
  // 徽标数字只认 `summary.pending_review_count` / 表级 `pending_review_count`，
  // 且只有 > 0 才显示（0 或全部 confirmed 一律不加标记，避免噪声徽标）。
  // 摘要缺失（接口失败）时一律视为"无待复核"，静默降级，不影响树的其它信息。
  function resolveTypeReadinessTable(typeReadiness = null, tableName = '') {
    const tables = Array.isArray(typeReadiness?.tables) ? typeReadiness.tables : []
    const wanted = String(tableName || '').trim().toLowerCase()
    if (!tables.length || !wanted) return null
    return tables.find(item => String(item?.table_name || '').trim().toLowerCase() === wanted) || null
  }

  function buildPendingReviewColumns(readinessTable = null) {
    const columns = Array.isArray(readinessTable?.columns) ? readinessTable.columns : []
    return columns
      .filter(column => Array.isArray(column?.review_reasons) && column.review_reasons.length > 0)
      .map(column => ({
        name: String(column.name || ''),
        displayName: String(column.display_name || ''),
        reasons: column.review_reasons.map(String),
      }))
  }

  // ── 身份就绪（主键候选，2026-10-11）────────────────────────────────────
  // 建树只调 `scan=false`（轻量：只回传声明主键）；真实候选数来自用户在
  // 「编辑表信息 → 身份就绪」里主动跑过的全量扫描（结果缓存在 workbenchIdentityReadinessState）。
  // 未扫描时徽标显示「N 表身份未扫描」，不编造候选数字。
  function isDdlDatasourceType(type) {
    return ddlDatasourceTypes.includes(String(type || '').trim().toLowerCase())
  }

  // ── 表数据量（用户 2026-11-06）──────────────────────────────────────────
  // 数据量必须跨来源类型给对语义：
  // - 文件型 / 本地结构化来源：解析与物化后的**精确**行数；
  // - 在线关系型：源库统计信息**估算**（估算为 0 时会回退精确 COUNT，所以 0 = 真空表）；
  // - API 来源：接口返回的总数（reported），没返回就是未知；
  // - 视图没有统计信息：后端给 None（未知），历史数据里的 0 也按未知展示。
  // 原则：未知 ≠ 空表；空表 ≠ 错误。两者都不阻断后续建模 / 发布检查 / 数据同步。
  const EXACT_ROW_COUNT_SOURCE_TYPES = ['excel', 'csv', 'json', 'parquet', 'tsv', 'sql', 'staging', 'redis']
  // 在线数据库：行数来自统计估算；0 是连接器回退精确 COUNT 的结果。mongodb 同样按估算展示更保守。
  const ESTIMATED_ROW_COUNT_SOURCE_TYPES = [...ddlDatasourceTypes, 'mongodb']
  function normalizeRowCountKind(value) {
    const normalized = String(value || '').trim().toLowerCase()
    return ['exact', 'estimated', 'reported', 'unknown'].includes(normalized) ? normalized : ''
  }
  function normalizeRowCountValue(value) {
    if (value === null || value === undefined || value === '') return null
    const count = Number(value)
    return Number.isFinite(count) && count >= 0 ? Math.trunc(count) : null
  }
  function resolveTableRowCountKind(sourceType, table, rowCountValue) {
    const type = normalizeDatasourceType(sourceType)
    const objectKind = String(
      table?.source_object_kind
      || table?.sourceObjectKind
      || (table?.semantic_metadata || {}).source_object_kind
      || '',
    ).trim().toLowerCase()
    const declaredKind = normalizeRowCountKind(table?.row_count_kind || table?.rowCountKind)
    // 视图：后端没有统计信息时应给 None；历史记录里的 0 不能当“空表”。
    if (objectKind === 'view') return rowCountValue ? (declaredKind || 'estimated') : 'unknown'
    if (rowCountValue === null) return 'unknown'
    if (declaredKind && declaredKind !== 'unknown') return declaredKind
    if (EXACT_ROW_COUNT_SOURCE_TYPES.includes(type)) return 'exact'
    if (isApiDatasourceTypeByContract(type)) return 'reported'
    if (ESTIMATED_ROW_COUNT_SOURCE_TYPES.includes(type)) return rowCountValue === 0 ? 'exact' : 'estimated'
    // 未分类来源与后端一致：有数值也不猜口径，按未知展示（未知 ≠ 空表）。
    return 'unknown'
  }
  function formatCompactRowCount(count) {
    const value = Number(count) || 0
    try {
      // 跟随当前界面语言：zh-CN 得到「1.2万」，en 得到「12K」；小于 1 万仍显示千分位数字。
      return new Intl.NumberFormat(getIntlLocale(), {
        notation: 'compact',
        maximumFractionDigits: 1,
      }).format(value)
    } catch (error) {
      return value.toLocaleString(getIntlLocale())
    }
  }
  function buildTableRowCountMeta(sourceType, table) {
    const rowCount = normalizeRowCountValue(table?.row_count ?? table?.rowCount)
    const kind = resolveTableRowCountKind(sourceType, table, rowCount)
    if (kind === 'unknown' || rowCount === null) {
      return {
        rowCount: null,
        rowCountKind: 'unknown',
        rowCountState: 'unknown',
        rowCountLabel: t('行数未知'),
        rowCountTooltip: t('该表暂时没有可用行数（视图没有统计信息、接口未返回总数等）。行数未知不代表空表，也不影响后续建模与同步。'),
      }
    }
    if (rowCount === 0) {
      return {
        rowCount: 0,
        rowCountKind: kind,
        // `empty` 只用于展示态（中性灰徽标）；精确/估算/接口回报的语义仍保留在 rowCountKind。
        rowCountState: 'empty',
        rowCountLabel: t('空表'),
        rowCountTooltip: t('该表当前 0 行。空表是正常数据状态：不影响字段映射、发布检查的样例试跑与数据同步。'),
      }
    }
    const label = `${kind === 'estimated' ? '≈ ' : ''}${formatCompactRowCount(rowCount)} ${t('行')}`
    const tooltip = kind === 'estimated'
      ? t('行数来自源库统计估算（最近一次结构识别），不是全表精确计数；0 行代表源表为空。')
      : kind === 'reported'
        ? t('行数由数据来源接口返回的总数。')
        : t('行数为最近一次结构识别 / 数据物化的精确计数。')
    return { rowCount, rowCountKind: kind, rowCountState: kind, rowCountLabel: label, rowCountTooltip: tooltip }
  }

  function buildIdentityTableIndex(identity = null) {
    const index = new Map()
    const tables = Array.isArray(identity?.tables) ? identity.tables : []
    for (const table of tables) {
      const key = String(table?.table_name || '').trim().toLowerCase()
      if (!key) continue
      index.set(key, {
        conclusion: String(table?.conclusion || ''),
        declaredPrimaryKey: Array.isArray(table?.declared_primary_key)
          ? table.declared_primary_key.map(String)
          : [],
        candidateCount: Array.isArray(table?.candidates) ? table.candidates.length : 0,
        scannedRows: Number(table?.evidence?.scanned_rows || 0),
        tableRef: String(table?.table_ref || ''),
      })
    }
    return index
  }

  function buildIdentityBadgeState(source, childNodes = [], identityInput = null) {
    // 采样型来源（关系型/在线）：**不显示**全量候选/未扫描/身份未定徽标（对方没有本地行），
    // 只保留"样本内唯一提示"（2026-10-11）。
    const sampledSource = isDdlDatasourceType(source?.type)
    const payload = sampledSource
      ? (identityInput && typeof identityInput === 'object' ? identityInput : null)
      : (getIdentityScanResult(source?.id) || identityInput)
    if (!payload || typeof payload !== 'object') return null
    const summary = payload.summary || {}
    const scanned = summary.scanned === true
    const tables = Array.isArray(payload.tables) ? payload.tables : []
    const collected = (conclusion) => tables
      .filter(item => String(item?.conclusion || '') === conclusion)
      .map(item => ({
        tableName: String(item.table_name || ''),
        tableRef: String(item.table_ref || ''),
      }))
      .filter(item => item.tableName)
    return {
      scanned,
      declaredCount: Number(summary.declared_count || 0),
      candidateCount: Number(summary.candidate_count || 0),
      noIdentityCount: Number(summary.no_identity_count || 0),
      emptyTableCount: Number(summary.empty_table_count || 0),
      // 未扫描时只有"声明/未扫描"两种结论，用它给徽标一个诚实的数字
      unscannedCount: scanned
        ? 0
        : collected('unscanned').length,
      tableCount: Number(summary.table_count || tables.length || childNodes.length || 0),
      candidateTables: scanned ? [...collected('candidate_single'), ...collected('candidate_composite')] : [],
      noIdentityTables: scanned ? collected('no_stable_identity') : [],
      unscannedTables: scanned ? [] : collected('unscanned'),
      // 采样型来源（关系型/在线）：结论是"样本内唯一"的**提示级**候选（不是全量确认）
      sampleHintCount: Number(summary.sample_hint_table_count || 0),
      sampleHintTables: collected('sampled_source_hint'),
      sourceKind: String(summary.source_kind || ''),
    }
  }

  function buildTableNode(source, table, index, datasourceQualityReport = {}, typeReadiness = null, identityIndex = null) {
    const tableName = table.table_name || table.name || table.table_ref || `table_${index + 1}`
    const tableQualityReport = findTableQualityReport(datasourceQualityReport, tableName)
    const tableWithQuality = tableQualityReport
      ? {
          ...table,
          quality_summary: {
            ...(table.quality_summary || table.qualitySummary || {}),
            ...(tableQualityReport.quality_summary || tableQualityReport.qualitySummary || {}),
            status: tableQualityReport.status || tableQualityReport.quality_status || tableQualityReport.qualityLevel || tableQualityReport.quality_level || '存在问题',
            row_count: tableQualityReport.row_count ?? tableQualityReport.rowCount ?? table.row_count,
          },
          quality_status: tableQualityReport.status || tableQualityReport.quality_status || table.quality_status,
        }
      : table
    const fields = buildFieldRows(tableWithQuality)
    // 表数据量：节点上同时给数值、语义类型（exact/estimated/reported/unknown）与展示文案，
    // 树、详情浮框、后续统计都读同一份口径，避免各画各的。
    const rowCountMeta = buildTableRowCountMeta(source.type, tableWithQuality)
    const localStats = summarizeFieldMapping(fields)
    const stats = resolveTableCoverageStats(source.id, tableName, localStats)
    const sourceName = source.name || t('数据来源 {0}', [source.id])
    const tableAlias = resolveTableAlias(tableWithQuality)
    const tableRef = table.table_ref || table.tableRef || (table.schema_name ? `${table.schema_name}.${tableName}` : tableName)
    const modelingStatus = resolveTableModelingStatus(fields)
    const qualitySummary = buildTableQualitySummary(tableWithQuality, fields)
    const primaryKeys = fields.filter(row => row.raw?.primary_key || row.raw?.is_primary_key).map(row => row.name)
    const foreignKeys = table.relations || table.foreign_keys || table.foreignKeys || table.references || []
    const sourceConfig = source.config || {}
    const sourceIngestionStatus = String(sourceConfig.ingestion_status || '')
    // 2026-10-15（S6）：文件行准入待确认机器已退役（合格行照常入库、问题行自动排除 + 如实报告），
    // 节点上不再有 admissionPending/问题行计数这类「待确认」状态。
    // 表级「N 列类型待复核」：数字来自 type-readiness 的表级 pending_review_count
    const readinessTable = resolveTypeReadinessTable(typeReadiness, tableName)
    // 表级身份结论：来自身份就绪（本表声明主键 / 扫描结论）
    const identityTable = identityIndex
      ? identityIndex.get(String(tableName || '').trim().toLowerCase()) || null
      : null
    return {
      key: `table-${source.id}-${table.id || tableName}`,
      title: tableName,
      subtitle: tableAlias,
      // 定位要按「数据来源 + 表名」匹配（画布点表 → 左树展开），没有这个字段就只能靠表名瞎撞
      datasourceId: source.id,
      datasourceName: source.name || source.datasource_name || '',
      tableName,
      tableAlias,
      ...rowCountMeta,
      pendingReviewCount: Number(readinessTable?.pending_review_count || 0),
      pendingReviewColumns: buildPendingReviewColumns(readinessTable),
      identityConclusion: identityTable ? identityTable.conclusion : '',
      identityCandidateCount: identityTable ? identityTable.candidateCount : 0,
      identityDeclaredPrimaryKey: identityTable ? identityTable.declaredPrimaryKey : [],
      fieldCount: fields.length,
      mappedFieldCount: stats.modeled,
      unmappedFieldCount: stats.unmapped,
      mappingMeta: `${stats.modeled}/${fields.length}`,
      modelingStatus,
      qualitySummary,
      qualityBadge: resolveTableQualityBadge(qualitySummary, datasourceQualityReport),
      kind: resolveSourceObjectKindLabel(tableWithQuality, source.type),
      sourceObjectKind: String(
        tableWithQuality.source_object_kind
        || tableWithQuality.sourceObjectKind
        || (tableWithQuality.semantic_metadata || {}).source_object_kind
        || '',
      ).trim().toLowerCase(),
      summary: t('{0} 个字段', [fields.length]),
      nodeType: 'table',
      datasourceId: source.id,
      datasourceName: sourceName,
      datasourceType: source.type,
      rawSource: source,
      ingestionStatus: sourceIngestionStatus,
      tableName,
      tableRef,
      schemaName: table.schema_name || table.schemaName || '',
      defaultDrawerTab: 'detail',
      raw: table,
      detail: {
        basic: [
          // 中文注释（表中文名）：与树标签同一取值口径；源侧没写就明确说"未提供"，不要留空让人以为是前端丢了
          {
            label: t('中文注释'),
            value: tableAlias && tableAlias !== tableName ? tableAlias : t('未提供（源结构里没有表级中文名，可在结构识别中补充）'),
          },
          { label: t('表名'), value: tableName },
          { label: t('表引用'), value: tableRef },
          { label: t('来源对象种类'), value: resolveSourceObjectKindLabel(tableWithQuality, source.type) },
          { label: t('所属数据来源'), value: sourceName },
          { label: t('来源'), value: table._source || table.loaded_from || t('结构缓存') },
          { label: t('最近识别时间'), value: displayDate(table.updated_at || source.updated_at) },
          { label: t('主键'), value: primaryKeys.join('、') || '-' },
          { label: t('外键'), value: Array.isArray(foreignKeys) ? String(foreignKeys.length) : '-' },
        ],
        stats: [
          { label: t('字段数'), value: String(fields.length) },
        ],
        qualitySummary,
        qualityIssues: resolveTableQualityIssues(datasourceQualityReport, tableName, fields, qualitySummary),
        fields,
      },
      children: fields.map((field, fieldIndex) => {
        const target = parseOntologyPath(field.ontology)
        const fieldReportIssues = resolveFieldQualityIssues(datasourceQualityReport, tableName, field)
        return {
          key: `field-${source.id}-${table.id || tableName}-${field.name || fieldIndex}`,
          title: field.name,
          alias: field.alias,
          subtitle: field.alias,
          kind: t('字段'),
          summary: target ? t('映射 {0}', [target.label]) : t('未映射到本体属性'),
          nodeType: 'field',
          mappingCount: field.mappingCount,
          mappingSummary: field.mappingSummary,
          mappingRules: field.mappingRules,
          mappings: field.mappings || [],
          // 处置状态必须一起带到树节点上：树圆点、字段详情、画布字段行都读它；
          // 漏了这个字段就会把"已忽略"退化成"未映射"（2026-09-17 真机故障根因）。
          disposition: field.disposition,
          ignored: field.ignored === true,
          ontology: field.ontology,
          mappingTargets: field.mappingTargets,
          datasourceId: source.id,
          datasourceName: sourceName,
          tableSchemaId: table.id || null,
          tableName,
          tableRef,
          schemaName: table.schema_name || table.schemaName || '',
          raw: field.raw,
          defaultDrawerTab: 'detail',
          detail: {
            basic: [
              { label: t('字段名称'), value: field.name },
              { label: t('英文名'), value: field.name },
              { label: t('中文释义'), value: field.alias || '-' },
              { label: t('所属表'), value: tableName },
              { label: t('数据类型'), value: field.type || '-' },
              { label: t('来源'), value: table._source || t('Schema 解析') },
              { label: t('是否为空'), value: field.nullable || '-' },
              { label: t('是否主键/外键'), value: field.raw?.primary_key || field.raw?.is_primary_key ? t('主键') : field.raw?.foreign_key || field.raw?.is_foreign_key ? t('外键') : '-' },
              { label: t('空值率'), value: field.nullRate || '-' },
              { label: t('枚举摘要'), value: field.enumSummary || '-' },
            ],
            mapping: [
              { label: t('源字段'), value: `${tableName}.${field.name}` },
              { label: t('本体对象'), value: target?.className || '-' },
              { label: t('本体属性'), value: target?.attributeName || '-' },
              { label: t('映射目标'), value: field.mappingSummary || '-' },
              { label: t('数据规则映射'), value: field.mappingRules || '-' },
              { label: t('映射角色'), value: field.role || '-' },
              { label: t('质量状态'), value: field.status || '-' },
            ],
                qualitySummary: fieldReportIssues.length
                  ? { ...(field.qualitySummary || {}), hasQualitySource: true, status: t('存在问题') }
                  : field.qualitySummary,
                qualityIssues: [...(field.qualityIssues || []), ...fieldReportIssues],
              },
            }
          }),
    }
  }

  function buildTableQualityIssues(summary = {}, fields = []) {
    const issues = []
    if (Number(summary.nullFields || 0) > 0) issues.push({ name: '空值字段', alias: `${summary.nullFields} 个字段存在空值`, type: '完整性', status: '需关注' })
    if (Number(summary.duplicateFields || 0) > 0) issues.push({ name: '重复字段', alias: `${summary.duplicateFields} 个字段存在重复风险`, type: '唯一性', status: '需关注' })
    if (Number(summary.formatIssueFields || 0) > 0) issues.push({ name: '格式异常', alias: `${summary.formatIssueFields} 个字段存在格式异常`, type: '有效性', status: '需关注' })
    if (Number(summary.enumIssueFields || 0) > 0) issues.push({ name: '枚举异常', alias: `${summary.enumIssueFields} 个字段存在枚举异常`, type: '一致性', status: '需关注' })
    return issues.length ? issues : fields
      .filter(field => field.status === '待复核')
      .map(field => ({ name: field.name, alias: field.alias || t('字段需复核'), type: t('映射质量'), status: t('待复核') }))
  }

  function resolveTableQualityIssues(datasourceQualityReport = {}, tableName = '', fields = [], qualitySummary = {}) {
    const reportIssues = enrichQualityIssuesWithTableContext(datasourceQualityReport.issues || [], tableName, fields)
      .map(qualityIssueToDrawerRow)
    return [
      ...buildTableQualityIssues(qualitySummary, fields),
      ...reportIssues,
    ]
  }

  function resolveFieldQualityIssues(datasourceQualityReport = {}, tableName = '', field = {}) {
    return enrichQualityIssuesWithTableContext(datasourceQualityReport.issues || [], tableName, [field])
      .filter(issue => {
        const issueField = normalizeQualityLookupText(issue.fieldName || resolveQualityIssueFieldName(issue))
        const fieldName = normalizeQualityLookupText(field.name)
        return issueField && fieldName ? issueField === fieldName : issueMentionsField(issue, field)
      })
      .map(qualityIssueToDrawerRow)
  }

  function buildDatasourceNode(source, tables = [], qualityReportInput = null, typeReadinessInput = null, identityReadinessInput = null) {
    const sourceName = source.name || t('数据来源 {0}', [source.id])
    const qualityReport = normalizeDatasourceQualityReport(qualityReportInput || {})
    const typeReadiness = typeReadinessInput && typeof typeReadinessInput === 'object' ? typeReadinessInput : null
    const identityPayload = isDdlDatasourceType(source?.type)
      // 采样型来源：摘要只用于"样本内唯一提示"（表级 `sampled_source_hint`），
      // 不做全量扫描、也没有候选采用入口（见 buildIdentityBadgeState 的同款口径）
      ? (identityReadinessInput && typeof identityReadinessInput === 'object' ? identityReadinessInput : null)
      : (getIdentityScanResult(source?.id)
        || (identityReadinessInput && typeof identityReadinessInput === 'object' ? identityReadinessInput : null))
    const identityIndex = identityPayload ? buildIdentityTableIndex(identityPayload) : null
    const childNodes = tables.map((table, index) => buildTableNode(source, table, index, qualityReport, typeReadiness, identityIndex))
    const identityBadgeState = buildIdentityBadgeState(source, childNodes, identityReadinessInput)
    const fields = childNodes.flatMap(node => node.detail?.fields || [])
    const config = source.config || {}
    const detectedSheetNames = Array.isArray(config.sheet_names)
      ? config.sheet_names.map(item => String(item || '').trim()).filter(Boolean)
      : []
    const awaitingAgentAnalysis = config.ingestion_status === 'pending_ai_analysis' && childNodes.length === 0
    const typeLabel = datasourceTypeLabel(source.type)
    const datasourceQualitySummary = buildDatasourceQualitySummary(qualityReport, fields)
    // 数据来源级「N 列类型待复核」：汇总数字取 type-readiness 的 summary（与清单同源）
    const pendingReviewTables = (Array.isArray(typeReadiness?.tables) ? typeReadiness.tables : [])
      .filter(item => Number(item?.pending_review_count || 0) > 0)
      .map(item => ({
        tableName: String(item.table_name || ''),
        tableRef: String(item.table_ref || ''),
        count: Number(item.pending_review_count || 0),
      }))
    const pendingReviewSummary = typeReadiness?.summary || null
    const pendingReviewCount = Number.isFinite(Number(pendingReviewSummary?.pending_review_count))
      ? Number(pendingReviewSummary.pending_review_count)
      : pendingReviewTables.reduce((sum, item) => sum + item.count, 0)
    return {
      key: `source-${source.id}`,
      title: sourceName,
      subtitle: typeLabel,
      qualityBadge: datasourceQualitySummary.hasQualitySource ? datasourceQualitySummary.status : '',
      pendingReviewCount,
      pendingReviewTables,
      // 身份就绪徽标状态（关系型数据来源为 null：主键来自 DDL，不显示）
      identityBadge: identityBadgeState,
      identityCandidateCount: Number(identityBadgeState?.candidateCount || 0),
      identityNoIdentityCount: Number(identityBadgeState?.noIdentityCount || 0),
      identityUnscannedCount: Number(identityBadgeState?.unscannedCount || 0),
      identityCandidateTables: identityBadgeState?.candidateTables || [],
      identityNoIdentityTables: identityBadgeState?.noIdentityTables || [],
      identityUnscannedTables: identityBadgeState?.unscannedTables || [],
      // 采样型来源（关系型/在线）的"样本内唯一"提示计数与表名
      identitySampleHintCount: Number(identityBadgeState?.sampleHintCount || 0),
      identitySampleHintTables: identityBadgeState?.sampleHintTables || [],
      identityScanned: identityBadgeState?.scanned === true,
      datasourceType: source.type,
      tableCount: childNodes.length,
      analysisPending: awaitingAgentAnalysis,
      ingestionStatus: String(config.ingestion_status || ''),
      detectedSheetCount: detectedSheetNames.length,
      detectedSheetNames,
      kind: typeLabel,
      summary: awaitingAgentAnalysis
        ? t('待 AI 识别{0}', [detectedSheetNames.length ? t('，检测到 {0} 个 Sheet', [detectedSheetNames.length]) : ''])
        : t('{0} 张表，{1} 个字段', [childNodes.length, fields.length]),
      nodeType: 'datasource',
      datasourceId: source.id,
      rawSource: source,
      // 导入结果体检（2026-10-15）：后端列表/详情接口对文件型数据来源附 `import_health`，
      // 这里原样带到节点上，供右侧抽屉渲染「来源 ↔ 归一化 ↔ 落库」三方对账。
      importHealth: source.import_health || null,
      defaultDrawerTab: 'detail',
      detail: {
        basic: [
          { label: t('数据来源名称'), value: sourceName },
          { label: t('类型'), value: typeLabel.replace(' 数据来源', '') },
          {
            label: t('接入方式'),
            value: isApiDatasourceType(source.type) ? t('API 接入') : isFileDatasourceType(source.type) ? t('文件/文档接入') : t('关系型数据库'),
          },
          { label: t('创建时间'), value: displayDate(source.created_at) },
          { label: t('创建人'), value: source.uploaded_by?.name || source.created_by_name || '-' },
        ],
        connection: isApiDatasourceType(source.type)
          ? [
              ...buildApiDatasourceConnection(source.type, config),
              { label: t('最近测试'), value: source.connected_at ? t('{0} 已连接', [displayDate(source.connected_at)]) : t('未测试/未连接') },
            ]
          : [
              { label: t('主机'), value: [config.host, config.port].filter(Boolean).join(':') || '-' },
              { label: t('数据库'), value: config.database || config.db || '-' },
              { label: t('账号'), value: config.username || config.user || '-' },
              { label: t('最近测试'), value: source.connected_at ? t('{0} 已连接', [displayDate(source.connected_at)]) : t('未测试/未连接') },
            ],
        file: isFileDatasourceType(source.type)
          ? [
              { label: t('文件名'), value: config.original_filename || config.file_name || sourceName },
              { label: t('文件路径'), value: config.file_path || config.object_key || '-', wide: true },
              { label: t('最近解析'), value: displayDate(source.updated_at) },
            ]
          : [],
        actions: buildDatasourceResourceActions(source, currentDatasourceActionContext()),
        stats: [
          {
            label: awaitingAgentAnalysis ? t('待识别 Sheet') : isFileDatasourceType(source.type) ? t('表/Sheet') : t('表/视图'),
            value: String(awaitingAgentAnalysis ? detectedSheetNames.length : childNodes.length),
          },
          { label: t('字段'), value: String(fields.length) },
          // 「估算数据量」已去掉：源侧行数只是估算值，对治理没有指导意义（2026-09-19 用户要求）。
          { label: t('最近刷新'), value: displayDate(source.updated_at) },
        ],
        qualityReport: qualityReport,
        qualitySummary: buildDatasourceQualitySummary(qualityReport, fields),
        qualityIssues: qualityReport.issues || [],
        changeStats: [
          { label: t('结构变更'), value: String(source.pending_changes || 0) },
          { label: t('待融合变更'), value: String(source.sync_readiness?.pending_high_risk_change_count || 0) },
        ],
      },
      children: childNodes,
    }
  }

  async function hydrateDatasourceTreeDetails(sources, projectIdValue, readyPromise = null, options = {}) {
    // 排队期间可能已经换项目，过期任务不再访问后端，避免旧项目继续占用并发预算。
    const requestDetail = task => datasourceDetailRequest(() => canApply(options) ? task() : null)
    const [tableEntries, qualityReportEntries, typeReadinessEntries, identityReadinessEntries] = await Promise.all([
      Promise.all((sources || []).map(async (source) => {
        if (!source?.id || !isStructuredDatasourceType(source.type)) return [source?.id, []]
        try {
          const res = await requestDetail(() => api.dataAccess.fetchSchemas(source.id, projectIdValue))
          const tables = normalizeApiList(res, 'tables')
          // 项目级来源事实（平台识别/人工确认的关系）合并进表关系清单：
          // 事实边在画布渲染为可编辑关系（DDL 外键保持只读）
          const facts = normalizeApiList(res, 'source_relationship_facts')
          return [source.id, mergeRelationshipFacts(tables, facts)]
        } catch (error) {
          console.warn('Failed to load workbench datasource schema:', source.id, error)
          return [source.id, []]
        }
      })).then(async entries => {
        if (readyPromise) await readyPromise
        if (canApply(options) && options.deferDetails && options.onInitial) {
          // 表结构先展示，不等待画像、类型和身份检查全部结束。
          const tables = new Map(entries)
          options.onInitial((sources || []).map(source => buildDatasourceNode(source, tables.get(source.id) || [], null)))
        }
        return entries
      }),
      Promise.all((sources || []).map(async (source) => {
        if (!source?.id) return [source?.id, null]
        try {
          const res = await requestDetail(() => api.dataAccess.getSourceAnalysis(source.id))
          return [source.id, unwrapApiData(res)]
        } catch (error) {
          console.warn('Failed to load workbench datasource quality report:', source.id, error)
          return [source.id, null]
        }
      })),
      // 类型就绪摘要：树徽标（类型待复核 N）与弹框同源；拉不到就降级为不显示徽标
      // （非浏览器环境没有 window，请求层会抛 ReferenceError，这里直接跳过，见 canQueryReadinessSummaries）
      Promise.all((sources || []).map(async (source) => {
        if (!source?.id || !canQueryReadinessSummaries()) return [source?.id, null]
        try {
          const res = await requestDetail(() => api.dataAccess.fetchSourceTypeReadiness(source.id, projectIdValue))
          return [source.id, unwrapApiData(res)]
        } catch (error) {
          console.warn('Failed to load workbench datasource type readiness:', source.id, error)
          return [source.id, null]
        }
      })),
      // 身份就绪摘要：`scan=false` 轻量（只回传声明主键）；
      // 真实候选数来自会话内缓存的全量扫描结果（见 workbenchIdentityReadinessState）
      Promise.all((sources || []).map(async (source) => {
        if (!source?.id || !canQueryReadinessSummaries()) return [source?.id, null]
        try {
          // 采样型来源（关系型/在线）也要拉：它们的"样本内唯一提示"只依赖列画像、
          // 不需要本地行，所以 `scan=true` 对它们是轻量计算；文件源仍用 `scan=false`
          // （真实全量扫描走会话内缓存，见 workbenchIdentityReadinessState）。
          const scan = isDdlDatasourceType(source.type)
          const res = await requestDetail(() => api.dataAccess.fetchSourceIdentityReadiness(source.id, projectIdValue, { scan }))
          return [source.id, unwrapApiData(res)]
        } catch (error) {
          console.warn('Failed to load workbench datasource identity readiness:', source.id, error)
          return [source.id, null]
        }
      })),
    ])
    if (readyPromise) await readyPromise
    const tablesBySource = new Map(tableEntries)
    const qualityReportsBySource = new Map(qualityReportEntries)
    const typeReadinessBySource = new Map(typeReadinessEntries)
    const identityReadinessBySource = new Map(identityReadinessEntries)
    return (sources || []).map(source => buildDatasourceNode(
      source,
      tablesBySource.get(source.id) || [],
      qualityReportsBySource.get(source.id),
      typeReadinessBySource.get(source.id),
      identityReadinessBySource.get(source.id),
    ))
  }

  function mergeRelationshipFacts(tables = [], facts = []) {
    if (!facts.length) return tables
    const factIndex = new Map()
    for (const fact of facts) {
      const source = fact?.source || {}
      const target = fact?.target || {}
      const sourceTable = String(source.table_name || '').trim()
      if (!sourceTable) continue
      const entry = {
        name: String(fact.semantic_reason || t('平台识别关系')),
        relation_name: String(fact.semantic_reason || ''),
        source_column: String(source.field_name || ''),
        source_field: String(source.field_name || ''),
        target_table: String(target.table_name || ''),
        referenced_table: String(target.table_name || ''),
        target_column: String(target.field_name || ''),
        referenced_column: String(target.field_name || ''),
        source_datasource_id: source.datasource_id ?? null,
        target_datasource_id: target.datasource_id ?? null,
        relationship_key: fact.relationship_key || '',
        origin: 'fact',
        origin_metadata: fact.origin_metadata || {},
        relation_type: 'inferred',
      }
      if (!factIndex.has(sourceTable)) factIndex.set(sourceTable, [])
      factIndex.get(sourceTable).push(entry)
    }
    return (tables || []).map(table => {
      const tableName = String(table.table_name || table.name || table.table_ref || '').trim()
      const entries = factIndex.get(tableName) || []
      if (!entries.length) return table
      const factKeys = new Set(entries.map(entry => entry.relationship_key).filter(Boolean))
      const existing = (Array.isArray(table.relations) ? table.relations : (table.foreign_keys || []))
        // 同源事实写入时会把端点镜像进 TableSchema.foreign_keys（legacy 镜像），
        // 其 relationship_key 与来源事实一致：按 key 去重，避免同一关系渲染两条边
        .filter(item => !(item && item.relationship_key && factKeys.has(item.relationship_key)))
      return { ...table, relations: [...existing, ...entries] }
    })
  }

  async function buildDatasourceTree(projectIdValue, options = {}) {
    const connectorMatrixReady = ensureDatasourceConnectorSupportMatrix()
    const sources = await dataAccessStore.fetchDataSources(projectIdValue)
    const initialTree = (sources || []).map(source => buildDatasourceNode(source, [], null))
    const hydrateDetails = async () => {
      await connectorMatrixReady
      return hydrateDatasourceTreeDetails(sources, projectIdValue, options.readyPromise, options)
    }
    if (!options.deferDetails) {
      return hydrateDetails()
    }
    if (canApply(options)) options.onInitial?.(initialTree)
    void hydrateDetails()
      .then((hydratedTree) => {
        if (canApply(options)) options.onHydrated?.(hydratedTree)
      })
      .catch((error) => {
        if (canApply(options)) console.warn('Failed to hydrate workbench datasource details:', error)
      })
    return initialTree
  }

  async function loadFieldMappingDefinitions(projectIdValue, ontologyIdValue = currentOntologyIdValue(), options = {}) {
    if (!projectIdValue || !ontologyIdValue) {
      if (canApply(options)) fieldMappingDefinitions.value = []
      return []
    }
    try {
      const res = await api.ontology.getMappingDefinitions(projectIdValue, ontologyIdValue)
      const data = res?.data || res || {}
      const rawDefinitions = Array.isArray(data.mapping_definitions) ? data.mapping_definitions : []
      // 原始定义**无条件**写入：忽略记录在正常化时会被丢掉，判定必须依赖这份原始数据，
      // 不能受 isCurrent 竞态守卫影响（否则树/画布会把已忽略显示成未映射）。
      if (fieldMappingRawDefinitions && typeof fieldMappingRawDefinitions === 'object') {
        fieldMappingRawDefinitions.value = rawDefinitions
      }
      const ignoredIndex = buildIgnoredSourceFieldIndex(rawDefinitions)
      if (canApply(options) && fieldMappingIgnoredIndex && typeof fieldMappingIgnoredIndex === 'object') {
        fieldMappingIgnoredIndex.value = ignoredIndex
      }
      const definitions = normalizeMappingDefinitions(rawDefinitions)
      if (canApply(options)) fieldMappingDefinitions.value = definitions
      return definitions
    } catch (error) {
      console.warn('Failed to load workbench field mapping definitions:', error)
      const definitions = []
      if (canApply(options)) fieldMappingDefinitions.value = definitions
      return definitions
    }
  }

  async function buildKnowledgeTree(projectIdValue, ontologyIdValue = currentOntologyIdValue(), options = {}) {
    const [objectsResponse, termsResponse, rulesResponse, relationsResponse, flowsResponse, questionsResponse, referencesResponse, questionReferencesResponse, canonicalEntitiesResponse, questionSummaryResponse] = await Promise.all([
      api.knowledge.listObjects(projectIdValue).catch(() => []),
      api.knowledge.listTerms(projectIdValue).catch(() => []),
      api.knowledge.listRules(projectIdValue).catch(() => []),
      api.knowledge.listRelations(projectIdValue).catch(() => []),
      api.knowledge.listFlows(projectIdValue).then(response => ({ response })).catch(() => ({ failed: true })),
      api.knowledgeQuestions.list({ project_id: projectIdValue }).catch(() => []),
      ontologyIdValue ? api.knowledge.listOntologyReferences(projectIdValue, ontologyIdValue).catch(() => []) : Promise.resolve([]),
      ontologyIdValue ? api.knowledge.listOntologyQuestionReferences(projectIdValue, ontologyIdValue).catch(() => []) : Promise.resolve([]),
      api.knowledge.listCanonicalEntities(projectIdValue).catch(() => []),
      options.questionSummary
        ? Promise.resolve(options.questionSummary)
        : ontologyIdValue
          ? api.ontology.getWorkbenchQuestionSummary(ontologyIdValue, projectIdValue).catch(() => ({}))
          : Promise.resolve({}),
    ])
    const referenceIndex = buildKnowledgeReferenceIndex(normalizeApiList(referencesResponse, 'items'))
    const questionReferenceIndex = buildQuestionReferenceIndex(normalizeApiList(questionReferencesResponse, 'items'))
    const canonicalEntities = normalizeApiList(canonicalEntitiesResponse, 'items')
    const canonicalEntityIndex = buildCanonicalEntityIndex(canonicalEntities)
    const questionValidationIndex = buildQuestionValidationIndex(questionSummaryResponse)
    const objects = decorateKnowledgeRows(normalizeApiList(objectsResponse, 'objects'), 'object', referenceIndex, questionReferenceIndex, canonicalEntityIndex)
    const terms = decorateKnowledgeRows(normalizeApiList(termsResponse, 'terms'), 'term', referenceIndex, questionReferenceIndex, canonicalEntityIndex)
    const rules = decorateKnowledgeRows(normalizeApiList(rulesResponse, 'rules'), 'rule', referenceIndex, questionReferenceIndex, canonicalEntityIndex)
    const relations = decorateKnowledgeRows(normalizeApiList(relationsResponse, 'relations'), 'relation', referenceIndex, questionReferenceIndex, canonicalEntityIndex)
    const flows = flowsResponse.failed
      ? (knowledgeAssets.value.flows || [])
      : decorateKnowledgeRows(normalizeApiList(flowsResponse.response, 'flows'), 'flow', referenceIndex, questionReferenceIndex, canonicalEntityIndex)
    const questionRows = mergeQuestionValidationRows(normalizeApiList(questionsResponse, 'questions'), questionValidationIndex)
    const questions = decorateKnowledgeRows(questionRows, 'question', referenceIndex, questionReferenceIndex)
    // 业务问题节点：复用问题树构建器（它带 nodeType/priority/validationStatus/依据引用），
    // 拍平它的验证分组——分组属于"本体验证"，知识侧只摆问题本身。
    const questionNodes = buildQuestionWorkbenchTree(questions).flatMap(group => group.children || [])
    if (canApply(options)) {
      knowledgeAssets.value = { objects, terms, rules, relations, flows, questions, canonicalEntities, flowsFailed: Boolean(flowsResponse.failed) }
      const questionSummary = questionSummaryResponse?.data || questionSummaryResponse || {}
      if (questionSummary && typeof questionSummary === 'object') {
        workbenchQuestionSummary.value = questionSummary
      }
    }
    const groups = [
      // 每个分类带一句说明：这一层是建模的基础，树里做成区块头部时用它当副标题
      // （2026-09-19 用户要求：顶级分类要有重点，不能和叶子素材一样矮）。
      // 分类名不再叫「候选对象/候选关系」——"候选"是资产的状态（候选/已采纳/已废弃），不是类型名。
      { key: 'knowledge-flows', title: t('业务流程'), kind: '流程', assetType: 'flow', rows: flows, name: item => item.name || item.flow_name || item.title, description: t('业务怎么走：从这里抽出对象、动作与关系'), tab: 'mapping' },
      { key: 'knowledge-objects', title: t('对象'), kind: '对象', assetType: 'object', rows: objects, name: item => item.displayName || item.display_name || item.canonicalName || item.canonical_name || item.name, description: t('建模主干：每个对象都会落成一个本体对象'), tab: 'detail' },
      { key: 'knowledge-relations', title: t('关系'), kind: '关系', assetType: 'relation', rows: relations, name: relationKnowledgeDisplayName, description: t('对象之间怎么连：关系与方向都从这里取依据'), tab: 'mapping' },
      { key: 'knowledge-terms', title: t('术语'), kind: '术语', assetType: 'term', rows: terms, name: item => item.term || item.displayName || item.display_name || item.name, description: t('口径统一：字段与指标的业务叫法'), tab: 'detail' },
      { key: 'knowledge-rules', title: t('规则'), kind: '规则', assetType: 'rule', rows: rules, name: item => item.name || item.displayName || item.display_name || item.rule_name, description: t('取值与流转规则：映射规则的输入'), tab: 'mapping' },
      // 业务问题（用户 2026-09-25 拍板）：**问题本身属于知识资产**（事实源是文档/数据来源/知识片段，
      // 后端也在 /knowledge/questions 下，target_module=knowledge_extraction）；"验证"属于本体模型。
      // 这里只摆问题本身，验证状态只读展示（优先级与验证状态由问题节点自带）。
      { key: 'knowledge-questions', title: t('业务问题'), kind: '问题', assetType: 'question', rows: questionNodes, name: item => item.title, description: t('本体要能回答的问题：本体验证的输入'), tab: 'detail' },
    ]
    return buildKnowledgeWorkbenchTree(groups)
  }

  async function buildAnalyticsSemanticTree(projectIdValue) {
    const response = await api.analyticsSemantics.list({ project_id: projectIdValue }).catch(() => ({ items: [] }))
    const rows = normalizeApiList(response, 'items')
    return buildAnalyticsSemanticWorkbenchTree(rows)
  }

  function buildQuestionTree() {
    const summary = workbenchQuestionSummary?.value || workbenchQuestionSummary || {}
    const summaryRows = Array.isArray(summary.question_rows) ? summary.question_rows : []
    const rows = mergeQuestionValidationRows(knowledgeAssets.value.questions || [], buildQuestionValidationIndex(summary))
    const questionRows = rows.length ? rows : summaryRows
    return buildQuestionWorkbenchTree(questionRows)
  }

  return {
    buildDatasourceTree,
    buildAnalyticsSemanticTree,
    buildKnowledgeTree,
    buildQuestionTree,
    buildPreviewTableKey,
    buildSourceFieldDragPayload,
    loadFieldMappingDefinitions,
    normalizeMappingDefinitions,
    normalizeRawSourceFields,
    normalizeSourceFields,
    resolveConfiguredRuleStatus,
    resolveDatasourceActionTooltip: datasourceActionTooltip,
    buildKnowledgeReferenceIndex,
    buildCanonicalEntityIndex,
    buildQuestionReferenceIndex,
  }
}
