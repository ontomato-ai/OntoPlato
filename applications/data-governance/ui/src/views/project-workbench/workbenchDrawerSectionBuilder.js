import { describeOntologyRollback } from './ontologyRollbackState.js'
import { sampleCheckText } from './governanceIssueGuidance.js'
import { analyzeObjectPrinciples } from './objectPrincipleReview.js'
import { resolveReportObject } from './objectReportRepair.js'
import { objectReportFacts } from './objectReportFacts.js'
import { buildRelationKey } from './workbenchUtils.js'
import { formatAppDateTime } from '../../utils/time.js'
import { isPlatformSyntheticAttribute } from '@/utils/platformSyntheticAttributes.js'
import {
  hasMeaningfulOntologyIdentityRule,
  mappingTypeDisplayLabel,
  ontologyClassMatches,
  ontologyMappingTargetMatches,
  resolveMappingPresentation,
  resolveOntologyAttributeKey,
} from './workbenchMappingUtils.js'
import {
  ontologyChangeTypeLabel,
  ontologyVersionStatusLabel,
} from '../../modules/ontology-manager/domain/ontologyVersionLabels.js'
import {
  releaseProblemPresentation,
  isReleaseProblemFinding,
} from './releaseValidationPresentation.js'
import {
  formatAttributeContractSummary,
  hydrateAttributeContractForm,
} from './attributeContractForm.js'
import {
  knowledgeAssetStatus,
  resolveKnowledgeReferences,
} from './knowledgeAssetStatus.js'
import {
  ontologyLockSummary,
  resolveOntologyItemLock,
} from './workbenchOntologyLocks.js'
import { t } from '@/i18n'
import { isObjectRelationship, relationshipAttributeOptions } from '../ontology-modeling/objectRelationshipDefinition.js'
import { explicitJunctionBinding } from '../ontology-modeling/relationshipGraphPresentation.js'
import { objectRelationshipPresentation, relationshipDependencies, relationshipDependencyLabel } from '../ontology-modeling/relationshipValidation.js'


const FULL_WIDTH_INFO_LABELS = new Set([
  t('创建时间'),
  t('更新时间'),
  t('最近刷新'),
  t('最近测试'),
  t('最近解析'),
  t('提取时间'),
  t('发布时间'),
  t('发布时刻'),
  t('操作时间'),
  t('同步时间'),
])

const RELEASE_GOVERNANCE_PRESENTATIONS = Object.freeze({
  governanceCandidates: Object.freeze({
    title: t('待提交版本'),
    description: t('这里保存草稿中的本体内容和映射规则，方便交接或稍后发布。'),
    emptyText: t('当前没有待提交版本。请先在草稿中创建一个版本。'),
    actionKeys: Object.freeze([]),
    // 待提交列表应排除「已发布/已被新版本取代」的终态候选：发布成功后该候选
    // 应立即从「待提交版本」消失、转入「已固化版本」。此前不过滤，导致发布后
    // 列表仍滞留旧版本、看不到最新状态。cancelled/rejected 仍需保留（可撤回/可重发）。
    excludedStatuses: Object.freeze(['published', 'superseded']),
    includeVersions: false,
    operationMode: 'candidate',
  }),
  governancePublished: Object.freeze({
    title: t('已固化版本'),
    description: t('这里展示已经发布并固定下来的版本，可用于对比或恢复为新的草稿；已固化版本不会被直接修改。'),
    emptyText: t('当前没有已固化版本。待提交版本检查通过并确认发布后会显示在这里。'),
    actionKeys: Object.freeze([]),
    candidateStatuses: Object.freeze([]),
    includeVersions: true,
    operationMode: 'published',
  }),
})

export function resolveReleaseGovernancePresentation(view = 'governanceCandidates') {
  return RELEASE_GOVERNANCE_PRESENTATIONS[view] || RELEASE_GOVERNANCE_PRESENTATIONS.governanceCandidates
}

export function filterReleaseCandidatesForGovernanceView(candidates = [], view = 'governanceCandidates') {
  const presentation = resolveReleaseGovernancePresentation(view)
  const statuses = presentation.candidateStatuses
  const excluded = presentation.excludedStatuses
  let filtered = Array.isArray(candidates) ? candidates : []
  if (statuses) {
    const allowed = new Set(statuses)
    filtered = filtered.filter(item => allowed.has(String(item?.status || '')))
  }
  if (excluded && excluded.length) {
    const excludedSet = new Set(excluded)
    filtered = filtered.filter(item => !excludedSet.has(String(item?.status || '')))
  }
  return filtered
}

export function createWorkbenchDrawerSectionBuilder(context = {}) {
  const {
    resolveNodeType,
    normalizeSourceFields,
    effectiveMappingDefinitions,
    resolveConfiguredRuleStatus,
    ontologyClasses,
    ontologyRelationships,
    sourceSchemaTables,
    buildRelationGroupKey,
    hasFieldMappingEvidence,
    workbenchQualitySummary,
    workbenchCoverageSummary,
    workbenchQuestionSummary,
    workbenchVersionHistory,
    workbenchRestoreHistory,
    workbenchLatestRollback,
    workbenchReleaseCandidates,
    workbenchValidationSnapshots,
    workbenchActiveValidationSnapshot,
    workbenchValidationFindings,
    workbenchValidationFindingsByCandidate,
    workbenchValidationLoadingByCandidate,
    workbenchValidationErrorsByCandidate,
    workbenchLifecycleSummary,
    governancePermissions,
    governanceIssueIndex,
    projectId,
    ontologyId,
    knowledgeAssets,
    ontologyLocks,
    uniqueNonEmptyStrings = values => Array.from(new Set((values || []).filter(Boolean))),
  } = context

  /**
   * 本体锁（业务域 / 对象 / 属性）的列表值。宿主传 computed 或数组都行。
   * 判定与文案一律走 `workbenchOntologyLocks.js`（与左侧资源树的「已锁定 / 随上级锁」同一份）。
   */
  function ontologyLockList() {
    const value = ontologyLocks?.value ?? ontologyLocks
    return Array.isArray(value) ? value : []
  }

  /** 某个条目（域 / 对象 / 属性）的有效锁状态；没锁返回 null。 */
  function lockStateOf(kind = '', item = {}) {
    return resolveOntologyItemLock(kind, ontologyLockList())
  }

  /** 回退记录列表（release_kind=checkpoint）。宿主传 ref 或数组都行。 */
  function restoreHistoryList() {
    const value = workbenchRestoreHistory?.value ?? workbenchRestoreHistory
    return Array.isArray(value) ? value : []
  }

  /** 最近一次回退信息（生命周期摘要里的 latest_rollback）。 */
  function latestRollbackInfo() {
    return describeOntologyRollback(workbenchLatestRollback?.value ?? workbenchLatestRollback)
  }

  function asItems(items = []) {
    if (!Array.isArray(items)) return []
    return items
      .filter(item => item?.label && item.value !== undefined && item.value !== null)
      .map(item => FULL_WIDTH_INFO_LABELS.has(String(item.label).trim())
        ? { ...item, wide: true }
        : item)
  }

  function compactSections(sections = []) {
    return Array.isArray(sections) ? sections.filter(section => section && typeof section === 'object' && section.title) : []
  }

  /**
   * 发布检查未通过项与详情浮框的闭环：把当前对象/属性/关系在**发布检查**里的未通过项
   * 列到详情浮框里，并给出「打开发布检查」入口（原「待办中心」已随产品口径改名，
   * 用户 2026-10-12：浮框里不该再出现"待办问题 / 打开待办中心"）。
   */
  function buildGovernanceIssueSection({ objectKey = '', attributeKey = '', relationKey = '' } = {}) {
    const index = governanceIssueIndex?.value || governanceIssueIndex || {}
    let entries = []
    if (relationKey) entries = index.byRelation?.[relationKey] || []
    else if (attributeKey && objectKey) entries = index.byAttribute?.[`${objectKey}.${attributeKey}`] || []
    else if (objectKey) {
      entries = index.byObject?.[objectKey] || []
      for (const [key, attributeEntries] of Object.entries(index.byAttribute || {})) {
        if (String(key || '').startsWith(`${objectKey}.`)) entries = [...entries, ...(attributeEntries || [])]
      }
    }
    if (!entries.length) return null
    return {
      type: 'governance-todos',
      title: t('发布检查问题'),
      description: t('该资源在发布检查里还有以下未通过项'),
      rows: entries.map(entry => ({
        todoKey: entry.todoKey || '',
        title: sampleCheckText(entry.title) || t('发布检查问题'),
        detail: sampleCheckText(entry.detail),
        suggestion: sampleCheckText(entry.suggestion),
        blocking: Boolean(entry.blocking),
        group: entry.group || '',
      })),
      actions: [
        { key: 'open-governance-todo-center', label: t('打开发布检查') },
      ],
    }
  }

  function getOntologyClassAlias(className = '') {
    if (!className) return ''
    const classes = Array.isArray(ontologyClasses?.value)
      ? ontologyClasses.value
      : Array.isArray(ontologyClasses)
        ? ontologyClasses
        : []
    const matched = classes.find(cls => ontologyClassMatches(cls, className))
    return matched?.class_alias || matched?.name_zh || matched?.alias || ''
  }

  function formatHistoryTime(value = '') {
    return value ? formatAppDateTime(value, {
      month: '2-digit',
      day: '2-digit',
      hour: '2-digit',
      minute: '2-digit',
    }) : ''
  }

  function formatDateTime(value = '') {
    return formatHistoryTime(value)
  }

  function formatStandardDateTime(value = '') {
    return value ? formatAppDateTime(value, { year: 'numeric', month: '2-digit', day: '2-digit' }) : ''
  }

  function formatVersionStatus(value = '') {
    return ontologyVersionStatusLabel(value)
  }

  function formatKnowledgeConfidence(value) {
    const numeric = Number(value)
    if (!Number.isFinite(numeric)) return '-'
    return `${Math.round(numeric * 100)}%`
  }

  function formatKnowledgeStatus(value = '') {
    const map = {
      confirmed: t('已确认'),
      merged: t('已合并'),
      draft: t('草稿'),
      rejected: t('已拒绝'),
      archived: t('已归档'),
    }
    return map[value] || value || '-'
  }

  function formatKnowledgeList(value) {
    if (Array.isArray(value)) return value.filter(Boolean).join('、') || '-'
    if (value && typeof value === 'object') return Object.values(value).filter(Boolean).join('、') || '-'
    return value || '-'
  }

  function isTechnicalEvidenceText(value = '') {
    const text = String(value || '')
    return /(?:datasource|table|column|FK|referenced_by|evidence_refs|source_ref|schema|crm_|__|\[object Object\])/i.test(text)
  }

  function buildKnowledgeSourceRows(sourceSummary = {}) {
    if (!sourceSummary || typeof sourceSummary !== 'object') return []
    return Object.entries(sourceSummary)
      .filter(([, value]) => value !== undefined && value !== null && value !== '')
      .map(([key, value]) => ({
        name: key,
        alias: Array.isArray(value) ? value.join('、') : typeof value === 'object' ? JSON.stringify(value) : String(value),
        type: t('来源摘要'),
        status: t('已抽取'),
      }))
  }

  function formatEvidenceSummary(value) {
    if (Array.isArray(value)) return value.filter(Boolean).join('、')
    if (value && typeof value === 'object') {
      return Object.entries(value)
        .filter(([, item]) => item !== undefined && item !== null && item !== '')
        .map(([key, item]) => `${key}：${Array.isArray(item) ? item.join('、') : typeof item === 'object' ? JSON.stringify(item) : item}`)
        .join('；')
    }
    return value ? String(value) : ''
  }

  function buildKnowledgeEvidenceSummary(asset = {}, node = {}) {
    const candidates = [
      asset.definition,
      asset.description,
      asset.question,
      node.summary,
      asset.summary,
    ].filter(Boolean).map(item => String(item).trim())
    return candidates.find(item => item && !isTechnicalEvidenceText(item)) || t('暂无可读来源摘要。')
  }

  function formatKnowledgeEvidenceSource(asset = {}) {
    const sourceKind = String(asset.source_kind || asset.sourceKind || asset.source_type || asset.sourceType || asset.source || '').toLowerCase()
    const sourceName = asset.source_name || asset.sourceName || asset.document_name || asset.documentName || asset.datasource_name || asset.datasourceName || ''
    if (sourceName && !isTechnicalEvidenceText(sourceName)) return sourceName
    if (sourceKind.includes('document') || sourceKind.includes('file')) return t('上传文档')
    if (sourceKind.includes('datasource') || sourceKind.includes('table') || asset.datasource_id) return t('数据来源结构识别')
    if (asset.created_from_job_id || asset.extraction_task_id) return t('AI 知识抽取')
    return t('知识抽取结果')
  }

  function formatKnowledgeEvidenceMethod(asset = {}) {
    const sourceKind = String(asset.source_kind || asset.sourceKind || asset.source_type || asset.sourceType || asset.source || '').toLowerCase()
    if (sourceKind.includes('document') || sourceKind.includes('file')) return t('文档抽取')
    if (sourceKind.includes('datasource') || sourceKind.includes('table') || asset.datasource_id) return t('数据来源抽取')
    if (asset.source === 'manual' || asset.created_by) return t('人工维护')
    return t('AI 抽取')
  }

  function formatKnowledgeCreator(asset = {}) {
    return asset.creator_name || asset.creatorName || asset.created_by_name || asset.createdByName || asset.operator_name || asset.operatorName || ''
  }

  function formatKnowledgeEvidenceType(value = '') {
    const key = String(value || '').trim().toLowerCase()
    const labels = {
      document_chunk: t('文档片段'),
      document_section: t('文档章节'),
      datasource_schema: t('数据表结构'),
      datasource_evidence: t('数据依据'),
      datasource_table_definition: t('数据表说明'),
      datasource_field_semantics: t('字段含义'),
      datasource_sample_value: t('代表性数据'),
      datasource_value_distribution: t('数据分布'),
      datasource_relation: t('数据关联'),
      historical_knowledge: t('历史知识'),
      semantic_search_hit: t('语义检索命中'),
      agent_evidence: t('来源依据'),
    }
    return labels[key] || value || t('来源依据')
  }

  function formatKnowledgeEvidenceValue(value) {
    if (Array.isArray(value)) return value.map(item => formatKnowledgeEvidenceValue(item)).filter(Boolean).join('、')
    if (value && typeof value === 'object') {
      return Object.entries(value)
        .filter(([, item]) => item !== undefined && item !== null && item !== '')
        .map(([key, item]) => `${key}: ${formatKnowledgeEvidenceValue(item)}`)
        .join('；')
    }
    return value === undefined || value === null ? '' : String(value)
  }

  function parseLegacyKnowledgeEvidence(value = '') {
    const text = String(value || '').trim()
    const typedMatch = text.match(/^(document|datasource|data_source):([^:]+):(.+)$/i)
    if (typedMatch) {
      const sourceKind = typedMatch[1].toLowerCase()
      const sourceToken = typedMatch[2].trim()
      const location = typedMatch[3].trim()
      const numericSource = /^\d+$/.test(sourceToken)
      const documentChunk = sourceKind === 'document' ? location.match(/^chunk:(\d+)$/i) : null
      return {
        sourceKind: sourceKind === 'document' ? 'document' : 'datasource',
        sourceName: numericSource ? '' : sourceToken,
        locatorText: documentChunk
          ? t('文档中的相关片段')
          : location,
        technicalReference: true,
      }
    }
    const chunkMatch = text.match(/^(.+?)#(?:chunk[-_]?([\w-]+)|([^#]+))$/i)
    if (!chunkMatch) return { sourceKind: '', sourceName: '', locatorText: '', technicalReference: false }
    return {
      sourceKind: 'document',
      sourceName: chunkMatch[1],
      locatorText: chunkMatch[2] ? t('文档中的相关片段') : chunkMatch[3],
      technicalReference: true,
    }
  }

  function cleanKnowledgeEvidenceLabel(value = '') {
    return String(value || '').trim().replace(/^#{1,6}\s*/, '')
  }

  function isTechnicalKnowledgeReference(value = '') {
    return /^(?:document|datasource|data_source):|\bchunk:\d+\b/i.test(String(value || '').trim())
  }

  function readableKnowledgeTableLabel(value = '', asset = {}) {
    const text = cleanKnowledgeEvidenceLabel(value)
    if (!text) return ''
    if (/^(?:dim|fact|sheet|table)_[a-z0-9_]+$/i.test(text) && asset.name) return String(asset.name)
    return text
  }

  function readableKnowledgeSection(value = '', asset = {}) {
    const text = cleanKnowledgeEvidenceLabel(value)
    if (!text) return ''
    if (/^(?:dim|fact|sheet|table)_[a-z0-9_]+\s*表结构$/i.test(text) && asset.name) {
      return t('{0}表结构', [asset.name])
    }
    return text.replace(/^章节\s*/, '')
  }

  function buildKnowledgeEvidenceLocator(locator = {}, payload = {}, asset = {}, legacy = {}) {
    const parts = []
    const tableLabels = locator.table_display_names
      || payload.table_display_names
      || [locator.table_display_name || locator.table_comment || locator.table_ref || locator.table_name || payload.table_display_name || payload.table_ref || payload.table_name].filter(Boolean)
    const readableTables = (Array.isArray(tableLabels) ? tableLabels : [tableLabels])
      .map(item => readableKnowledgeTableLabel(item, asset))
      .filter(Boolean)
    if (readableTables.length) parts.push(t('数据表：{0}', [readableTables.join(' → ')]))
    const section = locator.section || payload.section
    if (section) parts.push(readableKnowledgeSection(section, asset))
    const page = locator.page || payload.page
    if (page !== undefined && page !== null && page !== '') parts.push(t('第 {0} 页', [page]))
    const chunkId = locator.chunk_id || payload.chunk_id
    const chunkIndex = locator.chunk_index ?? payload.chunk_index
    if (!section && (chunkId || (chunkIndex !== undefined && chunkIndex !== null && chunkIndex !== ''))) {
      parts.push(t('文档中的相关片段'))
    }
    const sampleRows = locator.sample_row_ids || locator.row_ids || payload.sample_row_ids
    if (sampleRows) parts.push(t('代表性数据行：{0}', [formatKnowledgeEvidenceValue(sampleRows)]))
    if (parts.length) return parts.join(' · ')
    if (legacy.sourceKind === 'datasource' && legacy.locatorText) {
      const firstEndpoint = String(legacy.locatorText).split('->')[0]
      const tableName = firstEndpoint.split('.')[0]
      return t('数据表：{0}', [readableKnowledgeTableLabel(tableName, asset)])
    }
    return readableKnowledgeSection(legacy.locatorText, asset)
  }

  function formatKnowledgeEvidenceSourceLabel(sourceKind = '', sourceName = '') {
    const name = String(sourceName || '').trim()
    if (sourceKind === 'document') return name && !/^\d+$/.test(name) ? t('文档：{0}', [name]) : t('项目知识文档')
    if (sourceKind === 'datasource') return name && !/^\d+$/.test(name) ? t('数据来源：{0}', [name]) : t('项目数据来源')
    return name && !/^\d+$/.test(name) ? name : t('项目资料')
  }

  function buildReadableKnowledgeEvidenceSummary({ asset = {}, sourceKind = '', locator = {}, locatorText = '', snippet = '' } = {}) {
    const assetName = String(asset.name || asset.display_name || asset.term || t('该知识资产'))
    if (snippet && !isTechnicalKnowledgeReference(snippet) && !isTechnicalEvidenceText(snippet)) return snippet
    if (sourceKind === 'document') {
      return locatorText
        ? t('文档在“{0}”中提供了与“{1}”相关的业务说明。', [locatorText, assetName])
        : t('项目文档提供了与“{0}”相关的业务说明。', [assetName])
    }
    if (sourceKind === 'datasource') {
      const tableLabels = locator.table_display_names
        || [locator.table_display_name || locator.table_comment || locator.table_ref || locator.table_name].filter(Boolean)
      const readableTables = (Array.isArray(tableLabels) ? tableLabels : [tableLabels])
        .map(item => readableKnowledgeTableLabel(item, asset))
        .filter(Boolean)
      const fields = locator.field_display_names || []
      if (readableTables.length && fields.length) {
        return t('数据表“{0}”中的“{1}”字段，为“{2}”提供了数据依据。', [readableTables.join('、'), fields.join('、'), assetName])
      }
      if (readableTables.length) return t('数据表“{0}”的结构和字段含义，为“{1}”提供了数据依据。', [readableTables.join('、'), assetName])
      if (locatorText) return t('{0}的结构和字段含义，为“{1}”提供了数据依据。', [locatorText, assetName])
      return t('项目数据来源中的表结构、字段含义或数据内容，为“{0}”提供了数据依据。', [assetName])
    }
    return t('项目资料为“{0}”提供了来源依据。', [assetName])
  }

  function buildPreciseKnowledgeEvidenceCards(asset = {}) {
    const evidences = Array.isArray(asset.evidences)
      ? asset.evidences
      : Array.isArray(asset.evidence_refs)
        ? asset.evidence_refs.map((item, index) => ({ id: `legacy-${index}`, snippet: item }))
        : []
    return evidences.map((rawEvidence, index) => {
      const evidence = rawEvidence && typeof rawEvidence === 'object' ? rawEvidence : { snippet: rawEvidence }
      const payload = evidence.payload || evidence.structured_payload || evidence.structuredPayload || {}
      const locator = evidence.locator || payload.locator || {}
      const legacy = parseLegacyKnowledgeEvidence(evidence.snippet)
      const evidenceType = evidence.evidence_type || evidence.evidenceType || payload.evidence_type || payload.source_kind || 'agent_evidence'
      const sourceKind = String(evidence.source_kind
        || evidence.sourceKind
        || payload.source_kind
        || legacy.sourceKind
        || (String(evidenceType).startsWith('datasource_') ? 'datasource' : String(evidenceType).startsWith('document_') ? 'document' : '')
      ).toLowerCase()
      const sourceName = evidence.source_name
        || evidence.sourceName
        || payload.source_name
        || payload.document_name
        || payload.datasource_name
        || legacy.sourceName
      const source = formatKnowledgeEvidenceSourceLabel(
        sourceKind,
        sourceName || (sourceKind ? '' : formatKnowledgeEvidenceSource(asset)),
      )
      const fieldNames = locator.field_display_names
        || payload.field_display_names
        || locator.field_names
        || locator.column_names
        || payload.field_names
        || payload.source_fields
        || [locator.field_name || locator.column_name || payload.field_name].filter(Boolean)
      const locatorText = buildKnowledgeEvidenceLocator(locator, payload, asset, legacy)
      const inferenceBasis = payload.inference_basis || payload.inference_method || payload.derived_from || ''
      const sampleValues = payload.sample_values || payload.value_examples || payload.value_distribution || ''
      const rawSnippet = evidence.display_snippet
        || evidence.displaySnippet
        || payload.display_snippet
        || payload.snippet
        || payload.quote
        || payload.content_preview
        || evidence.snippet
        || ''
      const snippet = isTechnicalKnowledgeReference(rawSnippet) ? '' : rawSnippet
      const supportExplanation = payload.support_explanation
        || payload.supporting_fact
        || payload.evidence_summary
        || payload.summary
      const summary = supportExplanation && !isTechnicalKnowledgeReference(supportExplanation)
        ? supportExplanation
        : buildReadableKnowledgeEvidenceSummary({ asset, sourceKind, locator, locatorText, snippet })
      const details = [
        { label: t('依据方式'), value: formatKnowledgeEvidenceType(evidenceType) },
        { label: t('具体位置'), value: locatorText },
        { label: t('相关字段'), value: formatKnowledgeEvidenceValue(fieldNames) },
        { label: t('判断依据'), value: formatKnowledgeEvidenceValue(inferenceBasis) },
        { label: t('代表性数据'), value: formatKnowledgeEvidenceValue(sampleValues) },
        { label: t('原文或数据说明'), value: formatKnowledgeEvidenceValue(snippet) },
      ].filter(item => item.value)
      const confidence = evidence.confidence ?? asset.confidence
      return {
        id: evidence.id || `knowledge-evidence-${index}`,
        type: formatKnowledgeEvidenceType(evidenceType),
        status: formatKnowledgeConfidence(confidence) !== '-' ? t('可信度 {0}', [formatKnowledgeConfidence(confidence)]) : t('已记录'),
        source,
        method: formatKnowledgeEvidenceType(evidenceType),
        meta: locatorText || formatKnowledgeEvidenceType(evidenceType),
        summary,
        details,
      }
    })
  }

  function buildKnowledgeEvidenceCards(asset = {}, node = {}) {
    const preciseEvidenceCards = buildPreciseKnowledgeEvidenceCards(asset)
    if (preciseEvidenceCards.length) return preciseEvidenceCards

    const cards = []
    cards.push({
      id: 'primary-evidence',
      type: asset.evidence_type || asset.evidenceType || '抽取依据',
      status: formatKnowledgeConfidence(asset.confidence) !== '-' ? `置信度 ${formatKnowledgeConfidence(asset.confidence)}` : '已记录',
      source: formatKnowledgeEvidenceSource(asset),
      time: formatDateTime(asset.created_at || asset.createdAt || asset.extracted_at || asset.extractedAt),
      method: formatKnowledgeEvidenceMethod(asset),
      summary: buildKnowledgeEvidenceSummary(asset, node),
      details: [
        { label: t('来源'), value: formatKnowledgeEvidenceSource(asset) },
        { label: t('提取方式'), value: formatKnowledgeEvidenceMethod(asset) },
        { label: t('提取时间'), value: formatDateTime(asset.created_at || asset.createdAt || asset.extracted_at || asset.extractedAt) },
        { label: t('提取人'), value: formatKnowledgeCreator(asset) || '系统自动提取' },
      ].filter(item => item.value && item.value !== '-'),
    })

    const sourceSummary = asset.source_summary || asset.sourceSummary || {}
    if (sourceSummary && typeof sourceSummary === 'object' && !Array.isArray(sourceSummary)) {
      Object.entries(sourceSummary)
        .filter(([, value]) => value !== undefined && value !== null && value !== '')
        .filter(([, value]) => {
          const summary = formatEvidenceSummary(value)
          return summary && !isTechnicalEvidenceText(summary)
        })
        .forEach(([key, value], index) => {
          cards.push({
            id: `source-summary-${key || index}`,
            type: '补充来源',
            status: '已抽取',
            source: formatKnowledgeEvidenceSource(asset),
            time: formatDateTime(asset.created_at || asset.createdAt || asset.extracted_at || asset.extractedAt),
            method: formatKnowledgeEvidenceMethod(asset),
            summary: formatEvidenceSummary(value) || t('暂无摘要。'),
            details: key && !isTechnicalEvidenceText(key) ? [{ label: t('来源项'), value: key }] : [],
          })
        })
    }
    return cards
  }

  function buildCompactKnowledgeEvidenceRows(asset = {}, node = {}) {
    return buildKnowledgeEvidenceCards(asset, node).map(card => ({
      ...card,
      compact: true,
      type: '',
      title: '',
      status: card.status || t('已记录'),
      source: String(card.source || formatKnowledgeEvidenceSource(asset)).replace(/^AI\s*知识抽取$/, '自动提取').replace(/^AI\s*/, '自动'),
      method: card.method || formatKnowledgeEvidenceMethod(asset).replace(/^AI\s*抽取$/, '自动提取').replace(/^AI\s*/, '自动'),
      meta: card.meta || formatDateTime(asset.created_at || asset.createdAt || asset.extracted_at || asset.extractedAt),
      summary: card.summary || buildKnowledgeEvidenceSummary(asset, node),
    }))
  }

  function buildKnowledgeObjectAttributeRows(asset = {}) {
    const rows = Array.isArray(asset.attributes) ? asset.attributes : []
    return rows.map(item => ({
      name: item.display_name || item.name || item.field_name || '-',
      type: item.data_type || item.type || '-',
      isPk: item.is_identifier || item.is_primary_key ? t('是') : '-',
      isRequired: item.is_required ? t('是') : '-',
      description: item.definition || item.description || '-',
    }))
  }

  function buildKnowledgeObjectActionRows(asset = {}) {
    const rows = Array.isArray(asset.actions) ? asset.actions : []
    return rows.map(item => ({
      name: item.display_name || item.name || '-',
      kind: item.kind === 'event' ? t('事件') : item.kind === 'function' ? t('函数') : (item.kind || '-'),
      definition: item.definition || item.description || t('来自业务流程沉淀的动作/函数。'),
    }))
  }

  function buildKnowledgeObjectFlowTraceSection(asset = {}) {
    // 对象反向追踪：该对象作为流程节点（节点即对象）出现在哪些业务流程中
    const source = knowledgeAssets?.value || knowledgeAssets || {}
    const flows = Array.isArray(source.flows) ? source.flows : []
    if (!flows.length) return null
    const objectNames = uniqueNonEmptyStrings([
      asset.display_name,
      asset.displayName,
      asset.canonical_name,
      asset.canonicalName,
      asset.name,
    ])
    if (!objectNames.length) return null
    const matched = flows.filter(flow => {
      const nodes = Array.isArray(flow.nodes) ? flow.nodes : []
      return nodes.some(node => (
        typeof node === 'object'
        && objectNames.some(objectName => normalizeKnowledgeAssetLookupValue(String(node?.name || node?.label || node?.title || '')) === normalizeKnowledgeAssetLookupValue(objectName))
      ))
    })
    if (!matched.length) return null
    return {
      type: 'table',
      title: t('所属业务流程'),
      rows: matched.map(flow => ({
        name: flow.name || flow.flow_name || t('流程 {0}', [flow.id]),
        alias: Array.isArray(flow.participants) && flow.participants.length ? formatKnowledgeList(flow.participants) : '-',
        type: flow.flow_type || t('业务流程'),
        ontology: t('{0} 个节点', [Array.isArray(flow.nodes) ? flow.nodes.length : 0]),
        role: flow.id ?? null,
        status: t('可打开流程画布'),
        flowId: flow.id ?? null,
      })),
      columns: [
        { key: 'name', label: t('流程'), width: '30%' },
        { key: 'alias', label: t('参与者'), width: '30%' },
        { key: 'type', label: t('类型'), width: '20%' },
        { key: 'ontology', label: t('节点'), width: '10%' },
        { key: '_actions', label: t('操作'), width: '10%' },
      ],
      rowActions: [{ key: 'open_flow', label: t('打开流程') }],
    }
  }

  function buildKnowledgeFlowNodeRows(asset = {}) {
    const nodes = Array.isArray(asset.nodes) ? asset.nodes : []
    return nodes.map((item, index) => ({
      name: item.name || item.label || item.id || t('节点{0}', [index + 1]),
      alias: item.role || item.type || item.kind || '-',
      type: item.actor || item.owner || '-',
      ontology: item.output || item.result || item.description || '-',
      role: item.status || '-',
      status: item.confidence ? formatKnowledgeConfidence(item.confidence) : '-',
    }))
  }

  function buildKnowledgeFlowEdgeRows(asset = {}) {
    const edges = Array.isArray(asset.edges) ? asset.edges : []
    return edges.map((item, index) => ({
      name: item.from || item.source || t('步骤{0}', [index + 1]),
      alias: item.to || item.target || '-',
      type: item.condition || item.label || item.name || t('流转'),
      ontology: item.description || '-',
      role: item.status || '-',
      status: '-',
    }))
  }

  function buildKnowledgeFlowNodeDrawerSections(node = {}) {
    const payload = node.payload || {}
    const kindLabel = knowledgeFlowNodeKindLabel(payload.kind)
    return [
      {
        type: 'info',
        title: t('流程节点详情'),
        items: asItems([
          { label: t('节点名称'), value: payload.name || node.title || '-' },
          { label: t('节点类型'), value: kindLabel },
          { label: t('所属参与者'), value: payload.actor || t('未归属') },
          { label: t('所属流程'), value: payload.flow_name || '-' },
          { label: t('节点说明'), value: payload.description || t('暂无说明。'), wide: true },
        ]),
      },
      {
        type: 'note',
        title: t('本体线索'),
        text: knowledgeFlowNodeOntologyHint(payload.kind),
      },
    ]
  }

  function buildKnowledgeFlowEdgeDrawerSections(node = {}) {
    const payload = node.payload || {}
    const typeLabels = { sequence: t('顺序'), decision: t('判断分支'), trigger: '事件触发' }
    return [
      {
        type: 'info',
        title: t('流转详情'),
        items: asItems([
          { label: t('流转动作'), value: payload.label || t('顺序流转') },
          { label: t('流转类型'), value: typeLabels[payload.type] || t('顺序') },
          { label: t('所属流程'), value: payload.flow_name || '-' },
          { label: t('流转路径'), value: node.summary || '-', wide: true },
        ]),
      },
      {
        type: 'note',
        title: t('本体线索'),
        text: t('流转动作是关系谓词：端点是流程中的真实节点对象，谓词要能成句且为纯谓词，不能使用泛化“关联”。'),
      },
    ]
  }

  function knowledgeFlowNodeKindLabel(kind = '') {
    const map = {
      activity: t('任务'),
      state: '对象状态',
      event: '业务事件',
      gateway: t('判断分支'),
      start: t('开始'),
      end: t('结束'),
      participant: t('对象'),
    }
    return map[String(kind || '').toLowerCase()] || t('任务')
  }

  function knowledgeFlowNodeOntologyHint(kind = '') {
    const map = {
      activity: t('任务节点沉淀为所属参与者的动作/函数：名称即参与者时节点即对象本体，可作为本体对象评估边界与身份。'),
      state: '状态节点应沉淀为所属对象的状态属性（状态与类型分离，不建子类），并进入属性值域。',
      event: '事件节点即事件/事实对象：可作为本体对象沉淀，有独立身份、时间窗口或度量时再确认建对象。',
      gateway: t('判断条件是规则或属性值域的依据，不单独建对象。'),
      start: t('流程起点通常对应触发事件，可与事件/事实对象一起评估。'),
      end: t('流程终点是业务结果，检查其是否对应对象状态或度量事实。'),
    }
    return map[String(kind || '').toLowerCase()] || t('该节点可作为对象边界与流程依据参与本体建模。')
  }

  function buildKnowledgeReferenceRows(refs = {}, asset = {}, node = {}) {
    const targets = Array.isArray(refs.targets) ? refs.targets : []
    if (targets.length) {
      return targets.map(target => ({
        name: target.targetKey || '-',
        alias: target.className ? (getOntologyClassAlias(target.className) || target.className) : (target.relationName || target.targetKey || '-'),
        type: target.targetType === 'attribute' ? t('本体属性') : target.targetType === 'object' ? t('本体对象') : target.targetType === 'relation' || target.targetType === 'relationship' ? t('本体关系') : t('本体目标'),
        ontology: target.targetKey || '-',
        role: target.referenceRole || '-',
        status: t('已引用'),
      }))
    }
    const classNames = Array.isArray(refs.classNames) ? refs.classNames : []
    return classNames.map(className => ({
      name: className,
      alias: getOntologyClassAlias(className) || className,
      type: t('本体对象'),
      ontology: refs.referenced ? t('已引用') : t('未引用'),
      role: refs.relationName || refs.relationKey || '-',
      status: refs.referenced ? t('可在图谱高亮') : t('未引用'),
    }))
  }

  function formatKnowledgeReferenceTargetType(targetType = '') {
    const map = {
      object: '本体对象',
      attribute: '本体属性',
      relation: '本体关系',
      relationship: t('本体关系'),
      domain: t('业务域'),
      mapping_rule: t('字段映射规则'),
      question: t('业务问题'),
    }
    return map[String(targetType || '').toLowerCase()] || t('本体引用')
  }

  function formatKnowledgeReferenceRole(role = '') {
    const map = {
      object_definition: t('对象定义依据'),
      attribute_semantics: t('属性语义依据'),
      business_term_condition: t('术语条件依据'),
      business_metric_threshold: t('指标阈值依据'),
      business_rule_condition: t('业务规则条件'),
      relationship_semantics: t('关系语义依据'),
      relationship_evidence: t('关系依据'),
      domain_boundary: t('业务域边界依据'),
      mapping_rule: t('映射规则依据'),
      question_support: t('问题依据'),
      rule_support: t('规则支撑'),
      flow_support: t('流程支撑'),
    }
    return map[role] || role || t('建模依据')
  }

  function resolveKnowledgeReferenceTargetLabel(target = {}) {
    const targetType = String(target.targetType || target.target_type || '').toLowerCase()
    const targetKey = target.targetKey || target.target_key || ''
    if (target.className) {
      const classLabel = getOntologyClassAlias(target.className) || target.className
      if (target.attributeName) return `${classLabel}.${target.attributeName}`
      return classLabel
    }
    if (targetType === 'relation' || targetType === 'relationship') return target.relationName || target.relation_name || targetKey
    return target.label || target.name || targetKey || '-'
  }

  function buildKnowledgeOntologyTargetAction(target = {}) {
    const targetType = String(target.targetType || target.target_type || '').toLowerCase()
    const targetKey = target.targetKey || target.target_key || ''
    if (!targetType || !targetKey) return null
    if (!['object', 'attribute', 'relation', 'relationship'].includes(targetType)) return null
    return {
      key: 'open_ontology_target',
      label: t('打开本体目标'),
      targetType,
      targetKey,
      className: target.className || target.class_name || '',
      attributeName: target.attributeName || target.attribute_name || '',
      relationKey: target.relationKey || target.relation_key || '',
      target,
    }
  }

  function buildKnowledgeReferenceCards(refs = {}, asset = {}, node = {}) {
    const targets = Array.isArray(refs.targets) ? refs.targets : []
    if (targets.length) {
      return targets.map((target, index) => ({
        id: target.id || `${target.targetType || target.target_type || 'target'}-${target.targetKey || target.target_key || index}`,
        type: formatKnowledgeReferenceTargetType(target.targetType || target.target_type),
        status: t('已引用'),
        target: resolveKnowledgeReferenceTargetLabel(target),
        role: formatKnowledgeReferenceRole(target.referenceRole || target.reference_role),
        confidence: formatKnowledgeConfidence(target.confidence),
        reason: target.reason || t('该知识已作为当前建模结果的依据。'),
        action: buildKnowledgeOntologyTargetAction(target),
      }))
    }
    const classNames = Array.isArray(refs.classNames) ? refs.classNames : []
    return classNames.map(className => ({
      id: `class-${className}`,
      type: t('本体对象'),
      status: refs.referenced ? t('已引用') : t('未引用'),
      target: getOntologyClassAlias(className) || className,
      role: refs.relationName || refs.relationKey ? t('关系依据') : t('对象定义依据'),
      confidence: formatKnowledgeConfidence(asset.confidence),
      reason: refs.referenced
        ? t('已被当前本体模型引用。')
        : t('当前本体模型尚未引用该知识。'),
      action: {
        key: 'open_ontology_target',
        label: t('打开本体目标'),
        targetType: 'object',
        targetKey: className,
        className,
      },
    }))
  }

  function hasKnowledgeConflict(asset = {}, refs = {}) {
    if (asset.has_risk || asset.hasRisk) return true
    return false
  }

  function buildKnowledgeModelingActionItems(assetType = 'asset', asset = {}, refs = {}) {
    if (!asset?.id) return null
    const targets = Array.isArray(refs.targets) ? refs.targets : []
    const hasReference = refs.referenced || targets.length > 0
    const actions = [{
      key: 'model_with_knowledge_asset',
      label: hasReference ? t('让 AI 检查本体落点') : t('让 AI 基于此资产建模'),
      type: 'primary',
      assetType,
      asset,
    }]
    if (hasKnowledgeConflict(asset, refs)) {
      actions.push({ key: 'resolve_knowledge_conflict', label: t('处理冲突'), type: 'default', danger: true, assetType, asset })
    }
    return actions
  }

  function getKnowledgeAssetGroups() {
    const source = knowledgeAssets?.value || knowledgeAssets || {}
    return {
      object: Array.isArray(source.objects) ? source.objects : [],
      term: Array.isArray(source.terms) ? source.terms : [],
      rule: Array.isArray(source.rules) ? source.rules : [],
      relation: Array.isArray(source.relations) ? source.relations : [],
      flow: Array.isArray(source.flows) ? source.flows : [],
      question: Array.isArray(source.questions) ? source.questions : [],
    }
  }

  function resolveKnowledgeAssetTitle(asset = {}, assetType = '') {
    if (assetType === 'term') return asset.term || asset.name || asset.displayName || asset.display_name || ''
    if (assetType === 'relation') {
      const subject = asset.subject_object_name || asset.subjectObjectName || ''
      const object = asset.object_object_name || asset.objectObjectName || ''
      const predicate = asset.predicate || asset.name || asset.displayName || asset.display_name || ''
      if (subject && object) return `${subject} → ${object}${predicate ? ` · ${predicate}` : ''}`
      return predicate || subject || object
    }
    if (assetType === 'question') return asset.question || asset.title || asset.name || ''
    return asset.displayName || asset.display_name || asset.canonicalName || asset.canonical_name || asset.name || asset.rule_name || asset.flow_name || asset.title || ''
  }

  function normalizeKnowledgeAssetLookupValue(value = '') {
    return String(value || '').trim().toLowerCase()
  }

  function resolveKnowledgeAssetTypeFromNode(node = {}) {
    const rawType = node.knowledgeAssetType
      || node.assetType
      || node.payload?.assetType
      || node.payload?.asset_type
      || ''
    const normalized = String(rawType || '').trim().toLowerCase()
    if (normalized === 'candidate_concept' || normalized === 'concept') return 'object'
    if (normalized === 'business_term') return 'term'
    if (normalized === 'candidate_relation') return 'relation'
    if (normalized === 'business_rule') return 'rule'
    if (normalized === 'business_flow' || normalized === 'process') return 'flow'
    if (normalized === 'business_question') return 'question'
    return normalized
  }

  function resolveKnowledgeAssetFromLoadedGroups(node = {}) {
    const explicitType = resolveKnowledgeAssetTypeFromNode(node)
    const payload = node.payload || {}
    const lookupId = normalizeKnowledgeAssetLookupValue(payload.id || payload.asset_id || node.assetId || node.id || '')
    const lookupKey = normalizeKnowledgeAssetLookupValue(node.key || '')
    const lookupTitle = normalizeKnowledgeAssetLookupValue(
      node.title
        || payload.name
        || payload.displayName
        || payload.display_name
        || payload.term
        || payload.question
        || payload.title
        || '',
    )
    const groups = getKnowledgeAssetGroups()
    const entries = Object.entries(groups)
      .filter(([assetType]) => !explicitType || assetType === explicitType)
    for (const [assetType, rows] of entries) {
      const matched = rows.find(asset => {
        const assetId = normalizeKnowledgeAssetLookupValue(asset.id || asset.asset_id || '')
        const assetTitle = normalizeKnowledgeAssetLookupValue(resolveKnowledgeAssetTitle(asset, assetType))
        const assetKey = normalizeKnowledgeAssetLookupValue(`knowledge-${assetType === 'object' ? 'objects' : assetType === 'term' ? 'terms' : assetType === 'relation' ? 'relations' : assetType === 'rule' ? 'rules' : assetType === 'flow' ? 'flows' : 'questions'}-${asset.id || assetTitle}`)
        if (lookupId && assetId && lookupId === assetId) return true
        if (lookupKey && assetKey && lookupKey === assetKey) return true
        if (lookupTitle && assetTitle && lookupTitle === assetTitle) return true
        return false
      })
      if (matched) return { assetType, asset: matched }
    }
    return null
  }

  function normalizeKnowledgeAssetDrawerNode(node = {}) {
    const matched = resolveKnowledgeAssetFromLoadedGroups(node)
    if (!matched) return node
    return {
      ...node,
      title: node.title || resolveKnowledgeAssetTitle(matched.asset, matched.assetType),
      kind: node.kind || formatKnowledgeAssetType(matched.assetType),
      knowledgeAssetType: matched.assetType,
      ontologyReferences: node.ontologyReferences || matched.asset.ontologyReferences || {},
      payload: {
        ...(node.payload || {}),
        ...matched.asset,
      },
    }
  }

  function normalizeBusinessQuestionDrawerNode(node = {}) {
    const payload = node.payload && typeof node.payload === 'object' ? node.payload : {}
    const latestValidation = payload.latestValidation
      || payload.latest_validation
      || node.latestValidation
      || node.latest_validation
      || {}
    const questionOntologyReferences = payload.questionOntologyReferences
      || payload.question_ontology_references
      || node.questionOntologyReferences
      || node.question_ontology_references
      || {}
    return {
      ...node,
      ...payload,
      key: node.key || payload.key,
      nodeType: 'business-question',
      type: 'business-question',
      title: payload.title || payload.question_title || node.title || payload.question || payload.question_text || t('业务问题'),
      summary: node.summary || payload.question_text || payload.question || payload.description || '',
      questionId: payload.questionId || payload.question_id || node.questionId || node.question_id || payload.id || node.id,
      question_id: payload.question_id || payload.questionId || node.question_id || node.questionId || payload.id || node.id,
      latestValidation,
      latest_validation: latestValidation,
      validation_status: latestValidation.validation_status || latestValidation.validationStatus || payload.validation_status || payload.validationStatus || node.validation_status || node.validationStatus,
      validationStatus: latestValidation.validationStatus || latestValidation.validation_status || payload.validationStatus || payload.validation_status || node.validationStatus || node.validation_status,
      answerability_score: latestValidation.answerability_score ?? latestValidation.answerabilityScore ?? payload.answerability_score ?? payload.answerabilityScore ?? node.answerability_score ?? node.answerabilityScore,
      coverage_score: latestValidation.coverage_score ?? latestValidation.coverageScore ?? payload.coverage_score ?? payload.coverageScore ?? node.coverage_score ?? node.coverageScore,
      questionOntologyReferences,
    }
  }

  function flattenKnowledgeReferenceCards() {
    const cards = []
    Object.entries(getKnowledgeAssetGroups()).forEach(([assetType, rows]) => {
      rows.forEach(asset => {
        const refs = asset.ontologyReferences || {}
        const targets = Array.isArray(refs.targets) ? refs.targets : []
        const title = resolveKnowledgeAssetTitle(asset, assetType) || formatKnowledgeAssetType(assetType)
        targets.forEach((target, index) => {
          cards.push({
            id: `${assetType}-${asset.id || title}-${target.targetType || target.target_type}-${target.targetKey || target.target_key || index}`,
            knowledgeType: assetType,
            targetType: String(target.targetType || target.target_type || '').toLowerCase(),
            targetKey: String(target.targetKey || target.target_key || '').trim(),
            type: formatKnowledgeAssetType(assetType),
            status: '已引用',
            target: title,
            role: formatKnowledgeReferenceRole(target.referenceRole || target.reference_role),
            confidence: formatKnowledgeConfidence(target.confidence ?? asset.confidence),
            reason: target.reason || asset.definition || asset.description || asset.question || t('该知识已作为当前建模结果的依据。'),
            action: buildKnowledgeOntologyTargetAction(target),
          })
        })
      })
    })
    return cards
  }

  function normalizeKnowledgeTargetType(value = '') {
    const type = String(value || '').toLowerCase()
    if (type === 'relation' || type === 'relationship') return 'relation'
    return type
  }

  function findKnowledgeReferencesForTarget(targetType = '', targetKey = '') {
    const normalizedType = normalizeKnowledgeTargetType(targetType)
    const normalizedKey = String(targetKey || '').trim().toLowerCase()
    if (!normalizedType || !normalizedKey) return []
    return flattenKnowledgeReferenceCards().filter(card => (
      normalizeKnowledgeTargetType(card.targetType) === normalizedType
      && String(card.targetKey || '').trim().toLowerCase() === normalizedKey
    ))
  }

  function buildOntologyKnowledgeEvidenceSection(targetType = '', targetKey = '', options = {}) {
    const rows = findKnowledgeReferencesForTarget(targetType, targetKey)
    if (!rows.length) return null
    // 本体详情浮框里的「知识资产」只需要回答"这条本体事实有哪些知识依据"：
    // 用简单列表列出名称 + 依据角色 + 依据说明即可，不做卡片、不放跳转按钮
    // （「打开本体目标」是知识资产详情侧的动作，方向相反，不要搬到这里）。
    return {
      type: 'knowledge-reference-list',
      title: t('知识资产'),
      summary: t('{0} 条依据', [rows.length]),
      rows: rows.slice(0, 3).map(row => ({
        id: row.id || `${row.targetType}-${row.targetKey}`,
        name: row.target || row.targetKey || '-',
        meta: [row.type, row.role].filter(Boolean).join(' · '),
        description: row.reason || t('已作为当前建模依据。'),
      })),
    }
  }

  function flattenQuestionReferenceCards() {
    const questions = Array.isArray(knowledgeAssets?.questions) ? knowledgeAssets.questions : []
    return questions.flatMap(asset => {
      const questionRefs = asset.questionOntologyReferences || {}
      const targets = Array.isArray(questionRefs.targets) ? questionRefs.targets : []
      const questionTitle = asset.question || asset.question_text || asset.title || asset.name || t('业务问题')
      return targets.map((target, index) => ({
        id: `question-${asset.id || asset.question_id || questionTitle}-${target.targetType || target.target_type}-${target.targetKey || target.target_key || index}`,
        questionId: asset.id || asset.question_id || '',
        question: questionTitle,
        targetType: String(target.targetType || target.target_type || '').toLowerCase(),
        targetKey: String(target.targetKey || target.target_key || '').trim(),
        supportRole: formatQuestionSupportRole(target.supportRole || target.support_role),
        validationStatus: formatQuestionReferenceStatus(target.validationStatus || target.validation_status),
        missingReason: target.missingReason || target.missing_reason || '',
        reason: target.reason || target.missingReason || target.missing_reason || asset.business_goal || asset.businessGoal || '',
      }))
    })
  }

  function findQuestionReferencesForTarget(targetType = '', targetKey = '') {
    const normalizedType = normalizeKnowledgeTargetType(targetType)
    const normalizedKey = String(targetKey || '').trim().toLowerCase()
    if (!normalizedType || !normalizedKey) return []
    return flattenQuestionReferenceCards().filter(card => (
      normalizeKnowledgeTargetType(card.targetType) === normalizedType
      && String(card.targetKey || '').trim().toLowerCase() === normalizedKey
    ))
  }

  function buildOntologyQuestionSupportSection(targetType = '', targetKey = '', options = {}) {
    const rows = findQuestionReferencesForTarget(targetType, targetKey)
      .map(row => ({
        name: row.question,
        alias: row.reason || '-',
        type: row.supportRole,
        status: row.validationStatus,
        description: row.missingReason || row.reason || '-',
      }))
    if (!rows.length) return null
    return {
      type: 'table',
      title: t('相关业务问题'),
      summary: t('{0} 个问题', [rows.length]),
      rows: rows.slice(0, 4),
      columns: [
        { key: 'name', label: t('问题'), width: '52%' },
        { key: 'status', label: t('状态'), width: '18%' },
        { key: 'alias', label: t('说明'), width: '30%' },
      ],
    }
  }

  function buildKnowledgeGroupReferenceRows(rows = [], assetType = 'asset') {
    return rows.flatMap(row => {
      const refs = row.ontologyReferences || {}
      const referenceRows = buildKnowledgeReferenceRows(refs, row, {
        title: row.name || row.term || row.predicate || row.question || row.title || '',
      })
      if (referenceRows.length) {
        return referenceRows.map(item => ({
          ...item,
          alias: item.alias || row.definition || row.description || '-',
          source: row.name || row.term || row.predicate || row.question || row.title || '-',
        }))
      }
      return [{
        name: row.name || row.term || row.predicate || row.question || row.title || '-',
        alias: row.definition || row.description || '-',
        type: t('知识资产'),
        ontology: t('未引用'),
        role: '-',
        status: t('未引用'),
      }]
    })
  }

  function buildKnowledgeGroupListRows(rows = [], assetType = 'asset') {
    return rows.map((row, index) => {
      const refs = row.ontologyReferences || {}
      const relationText = [row.subject_object_name, row.object_object_name, row.predicate]
      const relationPath = relationText.slice(0, 2).filter(Boolean).join(' → ')
      const relationDisplayName = relationPath
        ? `${relationPath}${relationText[2] ? ` · ${relationText[2]}` : ''}`
        : relationText[2]
      const fallbackName = row.displayName || row.display_name || row.canonicalName || row.canonical_name
        || row.name || row.term || row.predicate || row.question || row.title || t('知识资产{0}', [index + 1])
      const name = assetType === 'relation' ? relationDisplayName || fallbackName : fallbackName
      return {
        name,
        alias: row.definition || row.description || row.field_mapping_hint || '-',
        type: row.rule_kind || row.relation_type || row.flow_type || row.object_type || assetType,
        ontology: refs.classNames?.join('、') || '-',
        role: refs.relationName || row.applicable_scope || formatKnowledgeList(row.participants) || '-',
        status: refs.referenced ? t('已引用') : t('未引用'),
      }
    })
  }

  function buildKnowledgeGroupHistoryRows(rows = [], assetType = 'asset') {
    const byJob = new Map()
    rows.forEach(row => {
      const jobId = row.created_from_job_id || row.extraction_task_id || 'unknown'
      const current = byJob.get(jobId) || {
        key: jobId,
        title: jobId === 'unknown' ? t('未记录来源任务') : t('来源任务 {0}', [jobId]),
        count: 0,
        createdAt: row.created_at || row.updated_at || '',
        updatedAt: row.updated_at || row.created_at || '',
      }
      current.count += 1
      if (row.created_at && (!current.createdAt || new Date(row.created_at) < new Date(current.createdAt))) current.createdAt = row.created_at
      if (row.updated_at && (!current.updatedAt || new Date(row.updated_at) > new Date(current.updatedAt))) current.updatedAt = row.updated_at
      byJob.set(jobId, current)
    })
    return Array.from(byJob.values()).map(item => ({
      key: item.key,
      title: item.title,
      description: t('{0} 条{1} · 最近更新 {2}', [item.count, formatKnowledgeAssetType(assetType), formatHistoryTime(item.updatedAt) || '-']),
      time: formatHistoryTime(item.createdAt),
      status: t('已入库'),
      severity: 'info',
    }))
  }

  function formatKnowledgeAssetType(assetType = '') {
    const map = {
      object: '对象',
      term: t('术语'),
      rule: t('规则'),
      flow: t('业务流程'),
      relation: '关系',
      question: t('业务问题'),
      asset: t('知识资产'),
    }
    return map[assetType] || t('知识资产')
  }

  /**
   * 知识资产概览：状态（人的决定）与本体落点（事实）是两条独立信息，必须都摆出来。
   * 老接口没给 status/adoption 时降级为「候选 / 暂无本体落点」，不编造。
   */
  function buildKnowledgeAssetSemanticOverview(asset = {}, node = {}, assetType = 'asset') {
    const status = knowledgeAssetStatus(asset)
    return {
      type: 'info',
      title: t('知识资产概览'),
      items: asItems([
        { label: t('名称'), value: node.title || resolveKnowledgeAssetTitle(asset, assetType) || '-' },
        { label: t('类型'), value: formatKnowledgeAssetType(assetType) },
        { label: t('状态'), value: status.effectiveLabel },
        { label: t('本体落点'), value: status.adoptionSummary, wide: true },
        { label: t('来源'), value: formatKnowledgeEvidenceSource(asset) },
        { label: t('置信度'), value: formatKnowledgeConfidence(asset.confidence) },
      ]),
    }
  }

  function normalizeKnowledgeListValue(value) {
    if (!value) return []
    if (Array.isArray(value)) return value.filter(Boolean)
    if (typeof value === 'object') return Object.values(value).filter(Boolean)
    return String(value).split(/[、,，;；]/).map(item => item.trim()).filter(Boolean)
  }

  function resolveBusinessQuestionSupportStatus(asset = {}, refs = {}) {
    const status = String(asset.validation_status || asset.validationStatus || asset.status || '').toLowerCase()
    if (['answerable', 'supported', 'passed'].includes(status) || status === '可回答') return t('可回答')
    if (['partially_answerable', 'partial', 'ambiguous'].includes(status) || status.includes('部分')) return t('部分可回答')
    if (['not_answerable', 'unanswerable', 'missing', 'failed'].includes(status) || status.includes('不可')) return t('不可回答')
    if (['not_validated', 'unverified', 'pending', ''].includes(status)) return t('未验证')
    if (status.includes('confirm') || status.includes('口径')) return t('需要确认口径')
    const questionRefs = asset.questionOntologyReferences || {}
    const statuses = Array.isArray(questionRefs.statuses) ? questionRefs.statuses.map(item => String(item || '').toLowerCase()) : []
    if (statuses.includes('missing')) return t('不可回答')
    if (statuses.includes('partial') || statuses.includes('ambiguous')) return t('部分可回答')
    if (questionRefs.referenced || statuses.includes('supported')) return t('可回答')
    if (refs.referenced) return t('部分可回答')
    return t('未验证')
  }

  function buildBusinessQuestionRequirementRows(asset = {}) {
    const rows = [
      [t('对象'), asset.required_objects || asset.requiredObjects || asset.objects],
      [t('属性'), asset.required_attributes || asset.requiredAttributes || asset.attributes],
      [t('关系'), asset.required_relationships || asset.requiredRelationships || asset.relationships],
      [t('指标/规则'), asset.required_metrics || asset.requiredMetrics || asset.required_rules || asset.requiredRules],
      [t('来源字段'), asset.required_source_fields || asset.requiredSourceFields || asset.source_fields],
    ]
    return rows
      .map(([name, value]) => ({
        name,
        alias: normalizeKnowledgeListValue(value).join('、') || '-',
        type: t('所需语义'),
        status: normalizeKnowledgeListValue(value).length ? t('已识别') : t('待识别'),
      }))
      .filter(row => row.alias !== '-')
  }

  function buildBusinessQuestionGapRows(asset = {}) {
    const gapSources = [
      [t('缺对象'), asset.missing_objects || asset.missingObjects || asset.missing_entities || asset.missingEntities],
      [t('缺属性'), asset.missing_attributes || asset.missingAttributes],
      [t('缺关系'), asset.missing_relationships || asset.missingRelationships || asset.missing_relations || asset.missingRelations],
      [t('缺字段映射'), asset.missing_mappings || asset.missingMappings || asset.missing_source_fields || asset.missingSourceFields],
      [t('缺规则'), asset.missing_rules || asset.missingRules],
      [t('缺依据'), asset.missing_evidence || asset.missingEvidence],
    ]
    return gapSources.flatMap(([type, value]) => normalizeKnowledgeListValue(value).map(item => ({
      name: type,
      alias: item,
      type: t('模型缺口'),
      status: t('待补齐'),
    })))
  }

  function formatBusinessQuestionGapValue(value = '') {
    const text = String(value || '').trim()
    if (!text) return ''
    if (text.includes('.')) {
      const [className, ...rest] = text.split('.')
      const classLabel = getOntologyClassAlias(className) || className
      return `${classLabel}.${rest.join('.')}`
    }
    const objectLabel = getOntologyClassAlias(text)
    return objectLabel && objectLabel !== text ? `${objectLabel}（${text}）` : text
  }

  function formatQuestionReferenceTargetType(value = '') {
    const map = {
      object: '本体对象',
      attribute: '本体属性',
      relation: '本体关系',
      relationship: t('本体关系'),
      domain: t('业务域'),
      mapping_rule: t('映射规则'),
      field_mapping: t('字段映射'),
      rule: t('规则'),
    }
    return map[String(value || '').toLowerCase()] || t('本体目标')
  }

  function formatQuestionReferenceStatus(value = '') {
    const map = {
      supported: t('已支持'),
      partial: t('部分支持'),
      missing: t('缺失'),
      ambiguous: t('待确认'),
      unverified: t('未验证'),
    }
    return map[String(value || '').toLowerCase()] || value || t('未验证')
  }

  function formatQuestionSupportRole(value = '') {
    const map = {
      required_object: t('所需对象'),
      required_attribute: t('所需属性'),
      relationship_path: t('关系路径'),
      metric_rule: t('指标规则'),
      source_field_mapping: t('字段映射'),
      identity_rule: t('身份规则'),
      filter_condition: t('筛选条件'),
      time_dimension: t('时间维度'),
    }
    return map[String(value || '').toLowerCase()] || value || '-'
  }

  function buildQuestionReferenceRows(asset = {}) {
    const questionOntologyReferences = asset.questionOntologyReferences || {}
    const targets = Array.isArray(questionOntologyReferences.targets) ? questionOntologyReferences.targets : []
    return targets.map(target => ({
      name: formatQuestionReferenceTargetType(target.targetType || target.target_type),
      alias: target.targetKey || target.target_key || '-',
      type: formatQuestionSupportRole(target.supportRole || target.support_role),
      status: formatQuestionReferenceStatus(target.validationStatus || target.validation_status),
      description: target.reason || target.missingReason || target.missing_reason || '-',
    }))
  }

  function resolveQuestionReferenceTargetLabel(target = {}) {
    const targetType = String(target.targetType || target.target_type || '').toLowerCase()
    const targetKey = target.targetKey || target.target_key || ''
    if (targetType === 'attribute' && targetKey.includes('.')) {
      const [className, ...attributeParts] = targetKey.split('.')
      const classLabel = getOntologyClassAlias(className) || className
      return `${classLabel}.${attributeParts.join('.')}`
    }
    if (targetType === 'object') return getOntologyClassAlias(targetKey) || targetKey
    return targetKey || '-'
  }

  function buildQuestionReferenceEvidenceRows(asset = {}) {
    const validation = resolveBusinessQuestionValidation(asset)
    const questionOntologyReferences = asset.questionOntologyReferences
      || asset.question_ontology_references
      || validation.questionOntologyReferences
      || validation.question_ontology_references
      || {}
    const targets = Array.isArray(questionOntologyReferences.targets) ? questionOntologyReferences.targets : []
    return targets.flatMap((target, targetIndex) => {
      const raw = target.raw || {}
      const evidenceRefs = Array.isArray(raw.evidence_refs)
        ? raw.evidence_refs
        : Array.isArray(raw.evidenceRefs)
          ? raw.evidenceRefs
          : Array.isArray(target.evidence_refs)
            ? target.evidence_refs
            : Array.isArray(target.evidenceRefs)
              ? target.evidenceRefs
              : []
      if (evidenceRefs.length) {
        return evidenceRefs.map((item, evidenceIndex) => ({
          name: item.title || item.name || item.path || `${formatQuestionReferenceTargetType(target.targetType || target.target_type)} ${targetIndex + 1}`,
          alias: item.detail || item.reason || item.description || resolveQuestionReferenceTargetLabel(target),
          type: item.type || formatQuestionSupportRole(target.supportRole || target.support_role),
          status: item.status === 'found'
            ? t('已找到')
            : item.status === 'missing'
              ? t('缺失')
              : formatQuestionReferenceStatus(target.validationStatus || target.validation_status),
          key: `${target.targetKey || target.target_key || targetIndex}-${evidenceIndex}`,
        }))
      }
      return [{
        name: resolveQuestionReferenceTargetLabel(target),
        alias: target.reason || target.missingReason || target.missing_reason || formatQuestionSupportRole(target.supportRole || target.support_role),
        type: formatQuestionReferenceTargetType(target.targetType || target.target_type),
        status: formatQuestionReferenceStatus(target.validationStatus || target.validation_status),
        key: `${target.targetKey || target.target_key || targetIndex}`,
      }]
    })
  }

  function buildQuestionValidationEvidenceRows(asset = {}) {
    const validation = asset.latestValidation || asset.latest_validation || {}
    const evidencePath = Array.isArray(asset.validationEvidencePath)
      ? asset.validationEvidencePath
      : Array.isArray(validation.evidence_path)
        ? validation.evidence_path
        : Array.isArray(validation.evidencePath)
          ? validation.evidencePath
          : Array.isArray(asset.evidence_path)
            ? asset.evidence_path
            : Array.isArray(asset.evidencePath)
              ? asset.evidencePath
              : []
    return evidencePath.map(item => {
      const targetName = item.entity || item.key || item.target || ''
      const attrText = Array.isArray(item.attrs) && item.attrs.length
        ? item.attrs.join('、')
        : ''
      const targetText = [targetName, attrText].filter(Boolean).join('：')
      return {
        name: item.title || item.name || targetName || item.type || t('依据'),
        alias: item.detail
        || item.reason
        || item.description
        || item.relation
        || targetText
        || [item.entity || item.key, item.attribute].filter(Boolean).join('.')
        || '-',
        type: item.status === 'missing' ? t('缺口') : t('支撑'),
        status: item.status === 'missing' ? t('缺失') : t('已找到'),
      }
    })
  }

  function resolveBusinessQuestionValidation(asset = {}) {
    return asset.latestValidation || asset.latest_validation || {}
  }

  function getBusinessQuestionValidationStatus(asset = {}) {
    const validation = resolveBusinessQuestionValidation(asset)
    return String(validation.validation_status || asset.validation_status || asset.validationStatus || 'not_validated').toLowerCase()
  }

  function buildKnowledgeQuestionSupportSections(asset = {}, node = {}, refs = {}) {
    const requirementRows = buildBusinessQuestionRequirementRows(asset)
    const questionReferenceRows = buildQuestionReferenceRows(asset)
    const validationEvidenceRows = buildQuestionReferenceEvidenceRows(asset).length
      ? buildQuestionReferenceEvidenceRows(asset)
      : buildQuestionValidationEvidenceRows(asset)
    const gapRows = buildBusinessQuestionGapRows(asset)
    const linkedGapRows = questionReferenceRows
      .filter(row => [t('缺失'), t('部分支持'), t('待确认')].includes(row.status))
      .map(row => ({
        name: row.status,
        alias: row.alias,
        type: row.type,
        status: row.description && row.description !== '-' ? row.description : '待补齐',
      }))
    const mergedGapRows = [...linkedGapRows, ...gapRows]
    const supportedCount = questionReferenceRows.filter(row => row.status === '已支持').length
    const partialCount = questionReferenceRows.filter(row => row.status === '部分支持').length
    const missingCount = questionReferenceRows.filter(row => row.status === '缺失').length
    return [
      {
        type: 'knowledge-question-support',
        title: t('业务问题支持'),
        supportStatus: resolveBusinessQuestionSupportStatus(asset, refs),
        question: asset.question || asset.question_text || asset.title || node.title || '-',
        goal: asset.business_goal || asset.businessGoal || asset.description || node.summary || '-',
        expectedAnswer: asset.expected_answer_shape || asset.expectedAnswerShape || asset.expected_output || '-',
        requirementRows,
        gapRows: mergedGapRows,
        questionOntologyReferences: asset.questionOntologyReferences || {},
      },
      {
        type: 'info',
        title: t('问题定义'),
        items: asItems([
          { label: t('问题'), value: asset.question || asset.question_text || asset.title || node.title || '-', wide: true },
          { label: t('业务目标'), value: asset.business_goal || asset.businessGoal || asset.description || '-', wide: true },
          { label: t('问题类型'), value: asset.question_type || asset.scenario_type || asset.type || '-' },
          { label: t('期望输出'), value: asset.expected_answer_shape || asset.expectedAnswerShape || asset.expected_output || '-' },
        ]),
      },
      {
        type: 'table',
        title: t('所需语义'),
        rows: requirementRows,
        columns: [
          { key: 'name', label: t('类别'), width: '20%' },
          { key: 'alias', label: t('内容'), width: '56%' },
          { key: 'status', label: t('状态'), width: '24%' },
        ],
      },
      {
        type: 'stats',
        title: t('当前支持情况'),
        items: asItems([
          { label: t('可答性'), value: resolveBusinessQuestionSupportStatus(asset, refs) },
          { label: t('支撑目标'), value: String(questionReferenceRows.length) },
          { label: t('已支持'), value: String(supportedCount) },
          { label: t('部分/缺失'), value: String(partialCount + missingCount) },
        ]),
      },
      {
        type: 'table',
        title: questionReferenceRows.length ? t('问题支撑链路') : t('最近验证链路'),
        rows: questionReferenceRows.length ? questionReferenceRows : validationEvidenceRows,
        columns: [
          { key: 'name', label: t('目标类型'), width: '20%' },
          { key: 'alias', label: t('目标'), width: '34%' },
          { key: 'type', label: t('作用'), width: '22%' },
          { key: 'status', label: t('状态'), width: '14%' },
        ],
      },
      {
        type: 'table',
        title: t('模型缺口'),
        rows: mergedGapRows,
        columns: [
          { key: 'name', label: t('缺口'), width: '24%' },
          { key: 'alias', label: t('内容'), width: '56%' },
          { key: 'status', label: t('状态'), width: '20%' },
        ],
      },
      {
        type: 'note',
        title: t('联动入口'),
        text: questionReferenceRows.length
          ? t('可根据上方支撑链路定位对象、属性、关系、字段映射和规则；缺失项应反向驱动 AI 补齐建模。')
          : t('当前问题还没有关联到本体对象、属性或关系。'),
      },
    ]
  }

  function resolveBusinessQuestionText(asset = {}, fallback = t('业务问题')) {
    return String(asset.question_text || asset.question || asset.text || asset.question_title || asset.title || asset.name || fallback).trim() || fallback
  }

  function formatBusinessQuestionOrigin(value = '') {
    const labels = {
      ai_generated: t('AI 生成'),
      imported: t('导入'),
      user_created: t('手动添加'),
      manual: t('手动添加'),
      mixed_edited: t('编辑后保存（原始方式未记录）'),
    }
    return labels[String(value || '').trim().toLowerCase()] || t('来源未记录')
  }

  function formatBusinessQuestionCreator(asset = {}) {
    return asset.created_by_name
      || asset.createdByName
      || asset.creator_name
      || asset.creatorName
      || (asset.created_by || asset.createdBy ? t('用户 {0}', [asset.created_by || asset.createdBy]) : t('系统'))
  }

  function formatBusinessQuestionDateTime(value = '') {
    return value ? formatAppDateTime(value, {
      year: 'numeric',
      month: '2-digit',
      day: '2-digit',
      hour: '2-digit',
      minute: '2-digit',
    }) : t('未记录')
  }

  function formatBusinessQuestionValidationActor(value = '') {
    const labels = {
      harness_agent: 'AI Agent',
      agent: 'AI Agent',
      tool: t('平台验证工具'),
      manual: t('人工确认'),
      user: t('人工确认'),
    }
    return labels[String(value || '').trim().toLowerCase()] || value || t('未记录')
  }

  function businessQuestionList(asset = {}, snakeKey = '', camelKey = '') {
    const value = asset[snakeKey] ?? asset[camelKey]
    return normalizeKnowledgeListValue(value).filter(Boolean)
  }

  function businessQuestionEvidenceKind(value = '', item = {}) {
    const raw = String(value || item.type || item.targetType || item.target_type || '').trim().toLowerCase()
    if (['object', 'entity', '对象', '本体对象'].includes(raw)) return 'object'
    if (['attribute', 'field', '属性', '字段', '本体属性'].includes(raw) || item.attribute) return 'attribute'
    if (['relation', 'relationship', '关系', '本体关系'].includes(raw) || item.relation) return 'relation'
    if (['rule', 'metric', '规则', '指标'].includes(raw)) return 'rule'
    return 'other'
  }

  function businessQuestionEvidenceKindLabel(kind = '') {
    return {
      object: t('业务对象'),
      attribute: t('字段/属性'),
      relation: t('关系路径'),
      rule: t('指标/规则'),
      other: t('其他依据'),
    }[kind] || t('其他依据')
  }

  function businessQuestionEvidenceFallbackRole(kind = '') {
    return {
      object: t('验证记录确认该业务对象存在'),
      attribute: t('验证记录将该字段列为问题所需字段'),
      relation: t('验证记录将该关系列为对象间的查询路径'),
      rule: t('验证记录将该规则列为查询或计算口径'),
      other: t('验证记录包含这项内容'),
    }[kind] || t('验证记录包含这项内容')
  }

  function formatBusinessQuestionEvidenceTarget(item = {}, kind = '') {
    const rawTarget = item.targetKey
      || item.target_key
      || item.target
      || item.key
      || item.relation
      || [item.entity, item.attribute].filter(Boolean).join('.')
      || item.entity
      || item.name
      || item.title
      || '-'
    const target = String(rawTarget || '-').trim() || '-'
    if (kind === 'object') {
      const alias = getOntologyClassAlias(target)
      return alias && alias !== target ? `${alias}（${target}）` : target
    }
    return formatBusinessQuestionGapValue(target) || target
  }

  function buildBusinessQuestionEvidenceFacts(asset = {}) {
    const validation = resolveBusinessQuestionValidation(asset)
    const questionReferences = asset.questionOntologyReferences
      || asset.question_ontology_references
      || validation.questionOntologyReferences
      || validation.question_ontology_references
      || {}
    const targets = Array.isArray(questionReferences.targets) ? questionReferences.targets : []
    const validationPath = Array.isArray(validation.evidence_path)
      ? validation.evidence_path
      : Array.isArray(validation.evidencePath)
        ? validation.evidencePath
        : Array.isArray(asset.evidence_path)
          ? asset.evidence_path
          : Array.isArray(asset.evidencePath)
            ? asset.evidencePath
            : []
    const sourceRows = targets.length ? targets : validationPath
    const seen = new Set()
    return sourceRows.map((item, index) => {
      const rawStatus = String(item.validationStatus || item.validation_status || item.status || 'supported').toLowerCase()
      const kind = businessQuestionEvidenceKind(item.targetType || item.target_type || item.type, item)
      const target = formatBusinessQuestionEvidenceTarget(item, kind)
      const explicitReason = item.reason || item.detail || item.description || item.missingReason || item.missing_reason || ''
      const supportRole = formatQuestionSupportRole(item.supportRole || item.support_role)
      return {
        key: `${kind}-${target}-${index}`,
        kind,
        category: businessQuestionEvidenceKindLabel(kind),
        target,
        role: supportRole && supportRole !== '-' ? supportRole : businessQuestionEvidenceFallbackRole(kind),
        explanation: explicitReason || t('{0}；当前记录未说明它与问题条件的具体对应关系。', [businessQuestionEvidenceFallbackRole(kind)]),
        status: ['missing', t('缺失')].includes(rawStatus) ? t('缺失') : formatQuestionReferenceStatus(rawStatus),
        hasExplicitReason: Boolean(explicitReason),
      }
    }).filter(row => {
      const key = `${row.kind}|${row.target}|${row.status}`
      if (seen.has(key)) return false
      seen.add(key)
      return true
    })
  }

  function buildBusinessQuestionRequirementProfile(asset = {}) {
    return {
      object: businessQuestionList(asset, 'expected_entities', 'expectedEntities'),
      relation: businessQuestionList(asset, 'expected_relations', 'expectedRelations'),
      attribute: businessQuestionList(asset, 'expected_attributes', 'expectedAttributes'),
    }
  }

  function buildBusinessQuestionEvidenceChain(asset = {}) {
    const validation = resolveBusinessQuestionValidation(asset)
    const evidencePath = Array.isArray(validation.evidence_path)
      ? validation.evidence_path
      : Array.isArray(asset.evidence_path)
        ? asset.evidence_path
        : []
    const objects = evidencePath.filter(item => item.type === 'object' || (item.entity && !item.attribute && !item.relation))
    const attributes = evidencePath.filter(item => item.type === 'attribute' || item.attribute)
    const relations = evidencePath.filter(item => item.type === 'relationship' || item.relation)

    const rels = Array.isArray(ontologyRelationships?.value)
      ? ontologyRelationships.value
      : Array.isArray(ontologyRelationships)
        ? ontologyRelationships
        : []
    const relationMap = {}
    rels.forEach(rel => {
      const key = rel.relationship_key || rel.relation_key || rel.edge_name || ''
      if (key) relationMap[key] = rel
    })

    const nodes = []
    const edges = []
    const seenNodeIds = new Set()

    objects.forEach(item => {
      const nodeId = item.entity || item.key || item.title || ''
      if (!nodeId || seenNodeIds.has(nodeId)) return
      seenNodeIds.add(nodeId)
      nodes.push({
        id: nodeId,
        kind: 'object',
        label: item.title || item.entity || nodeId,
        entity: item.entity,
        status: item.status === 'missing' ? 'missing' : 'supported',
      })
    })

    attributes.forEach(item => {
      const nodeId = [item.entity, item.attribute].filter(Boolean).join('.') || item.title || ''
      if (!nodeId || seenNodeIds.has(nodeId)) return
      seenNodeIds.add(nodeId)
      nodes.push({
        id: nodeId,
        kind: 'attribute',
        label: item.title || item.attribute || nodeId,
        entity: item.entity,
        attribute: item.attribute,
        status: item.status === 'missing' ? 'missing' : 'supported',
      })
      if (item.entity) {
        edges.push({
          from: item.entity,
          to: nodeId,
          label: item.title || t('统计字段'),
          kind: 'attribute',
        })
      }
    })

    relations.forEach(item => {
      const rel = relationMap[item.relation] || {}
      const from = rel.from_class || ''
      const to = rel.to_class || ''
      if (from && to) {
        edges.push({
          from,
          to,
          label: item.title || item.relation || '',
          relation: item.relation,
          kind: 'relationship',
          status: item.status === 'missing' ? 'missing' : 'supported',
        })
      }
    })

    return {
      nodes,
      edges,
      objectCount: objects.length,
      attributeCount: attributes.length,
      relationCount: relations.length,
    }
  }

  function countBusinessQuestionEvidence(rows = []) {
    return rows.reduce((counts, row) => {
      if (row.status === '缺失') return counts
      counts[row.kind] = (counts[row.kind] || 0) + 1
      return counts
    }, { object: 0, relation: 0, attribute: 0, rule: 0, other: 0 })
  }

  function describeBusinessQuestionRequirements(profile = {}) {
    const parts = [
      profile.object?.length ? t('{0} 个业务对象', [profile.object.length]) : '',
      profile.relation?.length ? t('{0} 条关系', [profile.relation.length]) : '',
      profile.attribute?.length ? t('{0} 个字段/属性', [profile.attribute.length]) : '',
    ].filter(Boolean)
    return parts.join('、') || t('未保存明确的对象、关系或字段要求')
  }

  function describeBusinessQuestionEvidence(counts = {}) {
    const parts = [
      counts.object ? t('{0} 条对象依据', [counts.object]) : '',
      counts.relation ? t('{0} 条关系依据', [counts.relation]) : '',
      counts.attribute ? t('{0} 条属性依据', [counts.attribute]) : '',
      counts.rule ? t('{0} 条规则依据', [counts.rule]) : '',
      counts.other ? t('{0} 条其他依据', [counts.other]) : '',
    ].filter(Boolean)
    return parts.join('、') || t('0 条可核对依据')
  }

  function missingBusinessQuestionEvidenceKinds(requirements = {}, counts = {}) {
    return ['object', 'relation', 'attribute'].filter(kind => (
      requirements[kind]?.length && Number(counts[kind] || 0) < requirements[kind].length
    ))
  }

  function joinBusinessQuestionLabels(labels = []) {
    if (labels.length <= 1) return labels[0] || ''
    return t('{0}和{1}', [labels.slice(0, -1).join('、'), labels.at(-1)])
  }

  function businessQuestionStatusTone(status = '') {
    if (status === 'answerable') return 'success'
    if (['partially_answerable', 'partial', 'ambiguous'].includes(status)) return 'warning'
    if (['not_answerable', 'unanswerable', 'missing', 'failed'].includes(status)) return 'danger'
    return 'neutral'
  }

  function businessQuestionConclusionTitle(status = '', scopeIncomplete = false) {
    if (status === 'answerable' && scopeIncomplete) return t('当前记录为“可回答”，但依据链不完整')
    if (status === 'answerable') return t('当前验证记录为“可回答”')
    if (['partially_answerable', 'partial'].includes(status)) return t('当前只能部分回答')
    if (status === 'ambiguous') return t('当前问题口径需要确认')
    if (['not_answerable', 'unanswerable', 'missing', 'failed'].includes(status)) return t('当前暂不能可靠回答')
    return t('尚未执行问题验证')
  }

  function resolveBusinessQuestionPriority(asset = {}) {
    const raw = String(asset.priority || asset.questionPriority || asset.priority_level || '').trim().toLowerCase()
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

  function buildBusinessQuestionValidationSections(asset = {}) {
    const validation = resolveBusinessQuestionValidation(asset)
    const status = getBusinessQuestionValidationStatus(asset)
    const userStatusLabels = {
      answerable: t('可回答'),
      partially_answerable: t('部分可回答'),
      partial: t('部分可回答'),
      not_answerable: t('暂不可回答'),
      unanswerable: t('暂不可回答'),
      missing: t('暂不可回答'),
      failed: t('暂不可回答'),
      ambiguous: t('需要确认口径'),
      not_validated: t('未验证'),
      unverified: t('未验证'),
      pending: t('未验证'),
    }
    const label = resolveBusinessQuestionText(asset)
    const priority = resolveBusinessQuestionPriority(asset)
    const questionId = asset.question_id || asset.questionId || asset.id || ''
    const validationActionLabel = status === 'not_validated' ? t('验证问题') : t('重新验证')
    const missingEntities = Array.isArray(validation.missing_entities)
      ? validation.missing_entities
      : Array.isArray(validation.missingEntities)
        ? validation.missingEntities
        : Array.isArray(asset.missing_entities)
          ? asset.missing_entities
          : Array.isArray(asset.missingEntities)
            ? asset.missingEntities
            : []
    const missingRelations = Array.isArray(validation.missing_relations)
      ? validation.missing_relations
      : Array.isArray(validation.missingRelations)
        ? validation.missingRelations
        : Array.isArray(asset.missing_relations)
          ? asset.missing_relations
          : Array.isArray(asset.missingRelations)
            ? asset.missingRelations
            : []
    const missingAttributes = Array.isArray(validation.missing_attributes)
      ? validation.missing_attributes
      : Array.isArray(validation.missingAttributes)
        ? validation.missingAttributes
        : Array.isArray(asset.missing_attributes)
          ? asset.missing_attributes
          : Array.isArray(asset.missingAttributes)
            ? asset.missingAttributes
            : []
    const questionText = resolveBusinessQuestionText(asset)
    const userStatus = userStatusLabels[status] || t('未验证')
    const evidenceRows = buildBusinessQuestionEvidenceFacts(asset)
    const evidenceCounts = countBusinessQuestionEvidence(evidenceRows)
    const requirements = buildBusinessQuestionRequirementProfile(asset)
    const missingEvidenceKinds = missingBusinessQuestionEvidenceKinds(requirements, evidenceCounts)
    const scopeIncomplete = Boolean(missingEvidenceKinds.length || !evidenceRows.length)
    const ambiguityNotes = validation.ambiguity_notes || validation.ambiguityNotes || asset.ambiguity_notes || asset.ambiguityNotes || ''
    const assessmentSummary = status === 'not_validated'
      ? t('尚未生成验证记录。验证后应分别说明对象、关系和字段如何支撑这个问题。')
      : [
          t('问题定义需要 {0}。', [describeBusinessQuestionRequirements(requirements)]),
          t('本次验证记录了 {0}。', [describeBusinessQuestionEvidence(evidenceCounts)]),
          ambiguityNotes ? t('口径说明：{0}', [ambiguityNotes]) : '',
        ].filter(Boolean).join('\n')
    const persistedGapLines = [
      missingEntities.length ? t('缺少业务对象：{0}', [missingEntities.map(formatBusinessQuestionGapValue).join('、')]) : '',
      missingRelations.length ? t('缺少关系：{0}', [missingRelations.map(formatBusinessQuestionGapValue).join('、')]) : '',
      missingAttributes.length ? t('缺少字段或属性：{0}', [missingAttributes.map(formatBusinessQuestionGapValue).join('、')]) : '',
    ].filter(Boolean)
    const evidenceChain = buildBusinessQuestionEvidenceChain(asset)
    const sections = [
      {
        type: 'business-question-overview',
        title: t('问题内容'),
        supportStatus: userStatus,
        tone: businessQuestionStatusTone(status),
        priority,
        priorityLabel: resolveBusinessQuestionPriorityLabel(priority),
        question: questionText,
      },
      {
        type: 'business-question-assessment',
        title: t('验证结论'),
        tone: businessQuestionStatusTone(status),
        supportStatus: userStatus,
        headline: businessQuestionConclusionTitle(status, scopeIncomplete),
        summaryText: assessmentSummary,
      },
      {
        type: 'business-question-evidence-chain',
        title: t('支撑依据'),
        nodes: evidenceChain.nodes,
        edges: evidenceChain.edges,
        summary: {
          objectCount: evidenceChain.objectCount,
          relationCount: evidenceChain.relationCount,
          attributeCount: evidenceChain.attributeCount,
        },
        emptyText: t('本次验证没有保存可核对的对象、关系、字段或规则依据。'),
      },
      persistedGapLines.length ? {
        type: 'note',
        title: t('已识别缺口'),
        className: 'important-note',
        text: persistedGapLines.join('\n'),
      } : null,
      questionId ? {
        type: 'actions',
        title: t('问题操作'),
        variant: 'icon',
        actions: [{
          key: 'validate_business_question',
          label: validationActionLabel,
          type: status === 'not_validated' || scopeIncomplete ? 'primary' : 'default',
          variant: 'validation',
          questionId,
          questionTitle: label,
          asset,
        }],
      } : null,
      {
        type: 'business-question-meta',
        title: t('问题信息'),
        metadata: [
          { label: t('添加方式'), value: formatBusinessQuestionOrigin(asset.origin) },
          { label: t('添加人'), value: formatBusinessQuestionCreator(asset) },
          { label: t('添加时间'), value: formatBusinessQuestionDateTime(asset.created_at || asset.createdAt) },
          { label: t('问题集'), value: asset.question_set_name || asset.questionSetName || '未分组问题', wide: true },
          { label: t('业务场景'), value: asset.scenario_type || asset.scenarioType || '未记录' },
        ],
      },
    ]
    return sections.filter(Boolean)
  }

  const editableKnowledgeAssetTypes = new Set(['object', 'term', 'rule', 'flow'])

  function isEditableKnowledgeAssetType(assetType = '') {
    return editableKnowledgeAssetTypes.has(assetType)
  }

  /**
   * 人工状态动作：只允许「候选 / 已废弃」之间的切换。
   * 「已采纳」是平台按本体落点判定的事实，页面不给按钮，避免状态与落点两份真相打架。
   */
  function buildKnowledgeStatusAction(assetType = 'asset', asset = {}) {
    if (!asset) return null
    const status = knowledgeAssetStatus(asset)
    return {
      key: 'mark_knowledge_asset_status',
      label: status.deprecated ? t('恢复为候选') : t('标记为已废弃'),
      type: 'default',
      danger: !status.deprecated,
      statusValue: status.deprecated ? 'candidate' : 'deprecated',
      assetType,
      asset,
    }
  }

  function buildKnowledgeOperationSection(assetType = 'asset', asset = null, refs = {}) {
    if (!isEditableKnowledgeAssetType(assetType)) return null
    const label = formatKnowledgeAssetType(assetType)
    const actions = asset
      ? [
          { key: 'edit_knowledge_asset', label: t('编辑'), type: 'default', assetType, asset },
          buildKnowledgeStatusAction(assetType, asset),
          { key: 'delete_knowledge_asset', label: t('删除'), type: 'default', danger: true, assetType, asset },
          ...(buildKnowledgeModelingActionItems(assetType, asset, refs) || []),
        ].filter(Boolean)
      : [
          { key: 'create_knowledge_asset', label: t('新增{0}', [label]), type: 'primary', assetType },
        ]
    return { type: 'actions', title: t('知识资产操作'), variant: 'icon', actions }
  }

  function countAdoptedKnowledgeRows(rows = []) {
    return rows.filter(row => knowledgeAssetStatus(row).adopted).length
  }

  function countReferencedKnowledgeRows(rows = [], assetType = 'asset') {
    return rows.filter(row => row.ontologyReferences?.referenced).length
  }

  function buildKnowledgeGroupOverviewSections(title = t('知识资产分类'), assetType = 'asset', rows = []) {
    const referencedCount = countReferencedKnowledgeRows(rows, assetType)
    const adoptedCount = countAdoptedKnowledgeRows(rows)
    const total = rows.length
    const avgConfidence = total
      ? rows.reduce((sum, row) => sum + (Number(row.confidence) || 0), 0) / total
      : NaN
    const baseStats = [
      { label: t('知识资产'), value: String(total) },
      { label: t('已采纳（有本体落点）'), value: `${adoptedCount}/${total}` },
      { label: t('落点覆盖'), value: `${referencedCount}/${total}` },
      { label: t('平均置信度'), value: formatKnowledgeConfidence(avgConfidence) },
    ]
    const objectStats = [
      ...baseStats,
      { label: t('属性数量'), value: String(rows.reduce((sum, row) => sum + (Array.isArray(row.attributes) ? row.attributes.length : 0), 0)) },
    ]
    const termStats = [
      ...baseStats,
      { label: t('别名数量'), value: String(rows.reduce((sum, row) => sum + (Array.isArray(row.aliases) ? row.aliases.length : 0), 0)) },
      { label: t('关联对象'), value: String(rows.filter(row => row.related_object_id || row.related_object_name).length) },
    ]
    const ruleStats = [
      ...baseStats,
      { label: t('高风险规则'), value: String(rows.filter(row => ['high', '高', '高风险'].includes(String(row.severity || '').toLowerCase())).length) },
      { label: t('有生效条件'), value: String(rows.filter(row => row.condition_expression).length) },
    ]
    const flowStats = [
      ...baseStats,
      { label: t('参与者'), value: String(uniqueNonEmptyStrings(rows.flatMap(row => Array.isArray(row.participants) ? row.participants : [])).length) },
      { label: t('流程节点'), value: String(rows.reduce((sum, row) => sum + (Array.isArray(row.nodes) ? row.nodes.length : 0), 0)) },
    ]
    const relationStats = [
      ...baseStats,
      { label: t('两端齐全'), value: String(rows.filter(row => (row.subject_object_name || row.subject_object_id) && (row.object_object_name || row.object_object_id)).length) },
      { label: t('关系类型'), value: String(uniqueNonEmptyStrings(rows.map(row => row.predicate || row.name)).length) },
    ]
    const statsByType = {
      object: objectStats,
      term: termStats,
      rule: ruleStats,
      flow: flowStats,
      relation: relationStats,
    }
    const overviewTitleByType = {
      object: '对象概览',
      term: t('术语概览'),
      rule: t('规则概览'),
      flow: t('业务流程概览'),
      relation: '关系概览',
      question: t('业务问题概览'),
    }
    const focusTextByType = {
      object: '重点看对象是否应进入本体、对象属性是否完整，以及来源表字段是否能支撑后续映射。',
      term: t('重点看术语定义、别名和关联对象，避免同义词重复建模或字段含义误解。'),
      rule: t('重点看规则适用范围、条件表达和风险等级，判断它应进入质量检查、映射规则还是业务问题验证。'),
      flow: t('重点看流程参与者、关键节点和流转条件，判断是否需要补充业务事件或对象关系。'),
      relation: '重点看起点概念、终点概念和关系是否完整，判断这些关系是否应写入本体。',
      question: t('重点看问题是否可由当前本体和字段映射验证，未覆盖的问题应反向驱动对象、属性或关系补充。'),
    }
    return [
      {
        type: 'stats',
        title: overviewTitleByType[assetType] || t('{0}概览', [title]),
        items: asItems(statsByType[assetType] || baseStats),
      },
      {
        type: 'note',
        title: t('用户应关注'),
        text: focusTextByType[assetType] || t('重点看哪些知识资产已有本体落点，哪些仍需要继续处理。'),
      },
    ]
  }

  function buildKnowledgeGroupDrawerSections(node = {}, activeTab = 'detail') {
    const payload = node.payload || {}
    const assetType = payload.assetType || 'asset'
    const rows = Array.isArray(payload.rows) ? payload.rows : []
    const title = node.title || formatKnowledgeAssetType(assetType)
    const listRows = buildKnowledgeGroupListRows(rows, assetType)
    const referenceRows = buildKnowledgeGroupReferenceRows(rows, assetType)
    const referencedCount = countReferencedKnowledgeRows(rows, assetType)
    const knowledgeOperationSection = buildKnowledgeOperationSection(assetType)
    const sections = {
      detail: [
        ...buildKnowledgeGroupOverviewSections(title, assetType, rows),
        ...(knowledgeOperationSection ? [knowledgeOperationSection] : []),
      ],
      list: [
        {
          type: 'table',
          title: t('知识清单'),
          rows: listRows,
          columns: [
            { key: 'name', label: t('名称'), width: '18%' },
            { key: 'alias', label: t('业务含义'), width: '34%' },
            { key: 'type', label: t('类型'), width: '14%' },
            { key: 'ontology', label: t('关联本体'), width: '20%' },
            { key: 'status', label: t('状态'), width: '14%' },
          ],
        },
      ],
      references: [
        {
          type: 'stats',
          title: t('本体引用概览'),
          items: asItems([
            { label: t('知识资产'), value: String(rows.length) },
            { label: t('已引用'), value: String(referencedCount) },
            { label: t('未引用'), value: String(Math.max(rows.length - referencedCount, 0)) },
            { label: t('引用率'), value: rows.length ? `${Math.round((referencedCount / rows.length) * 100)}%` : '-' },
          ]),
        },
        { type: 'table', title: t('引用明细'), rows: referenceRows },
        { type: 'note', title: t('使用建议'), text: t('未引用知识不是错误，它表示仍可作为新增对象、补充属性、关系两端、质量规则或业务问题验证的候选依据。') },
      ],
      history: [
        {
          type: 'history',
          title: t('知识资产分类时间线'),
          rows: buildKnowledgeGroupHistoryRows(rows, assetType),
        },
        {
          type: 'table',
          title: t('最近知识快照'),
          rows: listRows.slice(0, 8),
        },
      ],
    }
    return (sections[activeTab] || sections.detail).filter(Boolean)
  }

  function buildSourceQualitySummaryRows(summary = {}) {
    const dangerIfPositive = value => Number(value || 0) > 0 ? 'warning' : 'good'
    const rawStatus = String(summary.status || '').trim()
    const statusLabels = {
      通过: t('通过'),
      无问题: t('通过'),
      未评估: t('未评估'),
      存在问题: t('存在问题'),
      待评估: t('未评估'),
    }
    return [
      {
        key: 'status',
        label: t('质量状态'),
        value: statusLabels[rawStatus] || summary.status || t('未评估'),
        level: summary.status === '存在问题' ? 'danger' : 'normal',
        tooltip: t('质量评估的最终结论；“未评估”表示还没有可计分的权威依据，建议先运行质量评估。'),
      },
      {
        key: 'null',
        label: t('空值'),
        value: summary.nullFields !== undefined ? t('{0} 个字段', [summary.nullFields]) : summary.nullRate || '-',
        level: dangerIfPositive(summary.nullFields),
        tooltip: t('存在缺失值的字段数量；空值会影响完整性和映射结果。'),
      },
      {
        key: 'duplicate',
        label: t('重复'),
        value: summary.duplicateFields !== undefined ? t('{0} 个字段', [summary.duplicateFields]) : summary.duplicateRate || '-',
        level: dangerIfPositive(summary.duplicateFields),
        tooltip: t('存在重复值或重复业务记录组合的字段数量。'),
      },
      {
        key: 'format',
        label: t('格式异常'),
        value: summary.formatIssueFields !== undefined ? t('{0} 个字段', [summary.formatIssueFields]) : summary.formatIssueRate || '-',
        level: dangerIfPositive(summary.formatIssueFields),
        tooltip: t('值格式不符合 Schema 约束的字段数量。'),
      },
      {
        key: 'enum',
        label: t('枚举值异常'),
        value: summary.enumIssueFields !== undefined ? t('{0} 个字段', [summary.enumIssueFields]) : summary.enumSummary || '-',
        level: dangerIfPositive(summary.enumIssueFields),
        tooltip: t('出现枚举范围之外取值的字段数量。'),
      },
    ].filter(item => item.value !== undefined && item.value !== null && item.value !== '')
  }

  function buildSourceQualitySummarySection(title = '', summary = {}) {
    if (!summary?.hasQualitySource) return null
    const rows = buildSourceQualitySummaryRows(summary)
    return rows.length ? { type: 'source-quality-summary', title, rows } : null
  }

  function buildDatasourceQualityReportSection(report = {}, summary = {}, options = {}) {
    const hasReport = Boolean(report?.hasReport || summary?.hasQualitySource)
    const rawScore = report?.score ?? summary?.score
    const score = rawScore === undefined || rawScore === null || rawScore === ''
      ? null
      : Number(rawScore)
    const reportSummary = report?.summary && typeof report.summary === 'object' ? report.summary : {}
    const dimensions = Array.isArray(report?.dimensions) ? report.dimensions : []
    const issues = Array.isArray(report?.issues) ? report.issues : []
    const recommendations = Array.isArray(report?.recommendations) ? report.recommendations : []
    return {
      type: 'quality-report',
      title: t('质量评估报告'),
      hasReport,
      score,
      level: report?.level || summary?.level || 'unknown',
      levelLabel: report?.levelLabel || (score === null ? t('待评估') : hasReport ? t('已评估') : t('未评估')),
      qualityStatus: report?.qualityStatus || reportSummary.quality_status || summary?.qualityStatus || summary?.quality_status || (score === null ? 'partial' : hasReport ? 'assessed' : 'unassessed'),
      governanceStatus: report?.governanceStatus || reportSummary.governance_status || summary?.governanceStatus || summary?.governance_status || '',
      scanCoverage: report?.scanCoverage || reportSummary.scan_coverage || summary?.scanCoverage || summary?.scan_coverage || {},
      unassessedDimensions: Array.isArray(report?.unassessedDimensions)
        ? report.unassessedDimensions
        : Array.isArray(reportSummary.unassessed_dimensions) ? reportSummary.unassessed_dimensions : [],
      dimensionEvidence: report?.dimensionEvidence || reportSummary.dimension_evidence || {},
      completedAt: report?.completedAt || summary?.updatedAt || '',
      message: report?.message || (hasReport ? '' : t('尚未生成质量评估报告。建议先完成质量评估，再继续复核结构、知识提取和本体建模。')),
      actions: hasReport
        ? [
            ...(report?.qualityRunId
              ? [{
                  key: 'open_quality_run_result',
                  label: issues.length || Number(reportSummary.blocking_issue_count || 0) ? t('处理问题') : t('查看完整结果'),
                  type: 'primary',
                  qualityRunId: report.qualityRunId,
                  sourceId: options.sourceId,
                }]
              : []),
            {
              key: 'open_quality_history',
              label: t('历史报告'),
              type: 'default',
              sourceId: options.sourceId,
            },
            {
              key: 'open_quality_center',
              label: t('打开质量中心'),
              type: 'default',
              sourceId: options.sourceId,
            },
          ]
        : [{
            key: 'assess_quality',
            label: t('立即评估'),
            type: 'primary',
            sourceId: options.sourceId,
          },
          {
            key: 'open_quality_center',
            label: t('打开质量中心'),
            type: 'default',
            sourceId: options.sourceId,
          }],
      dimensions,
      issues: issues.slice(0, 6),
      issueCount: issues.length,
      blockingCount: Number(
        report?.blockingCount
        ?? reportSummary.blocking_issue_count
        ?? summary?.blockingIssues
        ?? summary?.blocking_issue_count
        ?? 0,
      ),
      recommendations: recommendations.slice(0, 4),
      artifacts: Array.isArray(report?.artifacts) ? report.artifacts : [],
    }
  }

  function formatQualityIssueType(value = '') {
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

  function formatQualityIssueStatus(value = '') {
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

  function buildQualityIssueAlias(item = {}) {
    const raw = item.alias || item.description || item.message || item.detail || ''
    const text = String(raw || '')
      .trim()
      .replace(/源端固化行全量聚合发现/g, '数据全量检查发现')
      .replace(/源端固化行全量聚合表明/g, '数据全量检查表明')
      .replace(/源端全量聚合发现/g, '数据全量检查发现')
      .replace(/源端全量聚合表明/g, '数据全量检查表明')
      .replace(/重复候选粒度|候选粒度/g, '业务记录组合')
    if (text && !/^存在数据质量问题[。.]?$/i.test(text)) return text
    const target = [
      item.tableName || item.table_name || item.table ? t('表：{0}', [item.tableName || item.table_name || item.table]) : '',
      item.fieldName || item.field_name || item.field || item.column ? t('字段：{0}', [item.fieldName || item.field_name || item.field || item.column]) : '',
    ].filter(Boolean).join('，')
    return target || '-'
  }

  function buildQualityIssueTargetText(item = {}) {
    const tableName = String(item.tableName || item.table_name || item.table || item.sourceTable || item.source_table || '').trim()
    const fieldName = String(item.fieldName || item.field_name || item.field || item.column || item.column_name || item.columnName || '').trim()
    if (tableName && fieldName) return `${tableName}.${fieldName}`
    if (fieldName) return fieldName
    if (tableName) return tableName
    return ''
  }

  function buildQualityIssueScopeText(item = {}) {
    if (item.scopeText || item.scope_note || item.scopeNote) return item.scopeText || item.scope_note || item.scopeNote
    const rawScope = String(item.scanScope || item.scan_scope || item.scope || item.data_scope || item.sample_scope || '').trim().toLowerCase()
    const sampleSize = Number(item.sampleSize || item.sample_size || item.sample_count || item.sampleCount || item.total_rows || item.row_count || 0)
    if (rawScope === 'full' || rawScope === 'full_scan' || rawScope === 'all' || item.is_full_scan === true) {
      return t('全量检查：当前可访问数据范围的全量扫描。')
    }
    if (rawScope === 'sample' || rawScope === 'sampled' || rawScope === 'sampling' || rawScope === '抽样' || sampleSize > 0 || Array.isArray(item.sample_rows)) {
      return t('抽样检查：本次样本{0}，不等同于全量质量审计。', [sampleSize > 0 ? t(' {0} 行', [sampleSize]) : ''])
    }
    return ''
  }

  function buildQualityIssueName(item = {}, index = 0) {
    const raw = item.name || item.title || item.field || ''
    const text = String(raw || '').trim()
    if (text && !/^(问题|质量问题)\s*\d+$/i.test(text) && !/^存在数据质量问题[。.]?$/i.test(text)) return text
    const tableName = item.tableName || item.table_name || item.table || ''
    const fieldName = item.fieldName || item.field_name || item.field || item.column || ''
    const type = formatQualityIssueType(item.type || item.dimension || item.category)
    if (tableName && fieldName) return t('{0}.{1} {2}需关注', [tableName, fieldName, type])
    if (fieldName) return t('{0} {1}需关注', [fieldName, type])
    if (tableName) return t('{0} {1}需关注', [tableName, type])
    return t('{0}需关注 {1}', [type, index + 1])
  }

  function buildSourceQualityIssueRows(issues = [], context = {}) {
    return (Array.isArray(issues) ? issues : [])
      .map((item, index) => {
        const sourceIssue = item.sourceIssue && typeof item.sourceIssue === 'object' ? item.sourceIssue : item
        const sampleValues = Array.isArray(item.sampleValues || sourceIssue.sample_values || sourceIssue.sampleValues)
          ? (item.sampleValues || sourceIssue.sample_values || sourceIssue.sampleValues)
          : [sourceIssue.sample_value ?? sourceIssue.sampleValue].filter(value => value !== undefined && value !== null && value !== '')
        const resolutionOptions = (Array.isArray(item.resolutionOptions || sourceIssue.resolution_options || sourceIssue.resolutionOptions)
          ? (item.resolutionOptions || sourceIssue.resolution_options || sourceIssue.resolutionOptions)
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
          name: buildQualityIssueName(item, index),
          alias: buildQualityIssueAlias(item),
          target: buildQualityIssueTargetText(item) || item.target,
          scopeText: buildQualityIssueScopeText(item),
          type: formatQualityIssueType(item.type || item.dimension || item.category),
          status: formatQualityIssueStatus(item.status || item.level || item.severity),
          affectedCount: Number(item.affectedCount ?? sourceIssue.affected_count ?? sourceIssue.affectedCount ?? 0),
          affectedRowCount: Number(item.affectedRowCount ?? sourceIssue.affected_row_count ?? sourceIssue.affectedRowCount ?? sourceIssue.affected_count ?? sourceIssue.affectedCount ?? 0),
          sampleValues,
          resolutionOptions,
          // 行动闭环定位信息：逐条问题可直接定位、预览、AI 处理或标记处置
          tableName: item.tableName || item.table_name || sourceIssue.table_name || sourceIssue.tableName || '',
          fieldName: item.fieldName || item.field_name || sourceIssue.field_name || sourceIssue.fieldName || '',
          datasourceId: Number(context.sourceId || item.datasourceId || sourceIssue.datasource_id || 0) || null,
          findingId: String(
            item.findingId || sourceIssue.finding_id || sourceIssue.findingId
            || (sourceIssue.source_ref && typeof sourceIssue.source_ref === 'object' ? sourceIssue.source_ref.finding_id : '')
            || '',
          ).trim(),
          description: String(item.description || sourceIssue.description || sourceIssue.recommendation || '').trim(),
        }
      })
      .filter(row => row.alias !== '-' || !/数据质量需关注\s+\d+/.test(row.name))
  }

  function buildSourceTableOntologyRows(fields = []) {
    const objects = new Map()
    fields.forEach(field => {
      ;(field.mappings || []).forEach(mapping => {
        const className = mapping.className || mapping.targetClass || ''
        if (!className) return
        const key = className
        const current = objects.get(key) || {
          name: mapping.classAlias || getOntologyClassAlias(className) || className,
          alias: className,
          type: '本体对象',
          ontology: '表到对象',
          role: 0,
          status: '已生成',
        }
        current.role += 1
        objects.set(key, current)
      })
    })
    return Array.from(objects.values()).map(row => ({
      ...row,
      role: t('{0} 个字段支撑', [row.role]),
    }))
  }

  function analyticsSemanticTypeLabel(type = '') {
    const labels = {
      term: t('业务术语'),
      rule: t('业务规则'),
    }
    return labels[type] || t('问数语义')
  }

  function normalizeAnalyticsSemanticTags(asset = {}, metadata = {}, smartqa = {}) {
    const raw = smartqa.knowledgeTags || smartqa.knowledge_tags || metadata.tags || asset.knowledgeTags || asset.knowledge_tags || []
    if (Array.isArray(raw)) return raw.map(item => String(item || '').trim()).filter(Boolean)
    return String(raw || '').split(/[，,;；\n]/).map(item => item.trim()).filter(Boolean)
  }

  function normalizeAnalyticsSemanticRefs(value = []) {
    if (!Array.isArray(value)) return []
    return value.map(item => {
      if (typeof item === 'string') return { label: item, value: item }
      const attributeKeys = Array.isArray(item.attribute_keys) ? item.attribute_keys : []
      const tableField = [item.table_name || item.tableName, item.field_name || item.fieldName || item.field]
        .filter(Boolean)
        .join('.')
      const ontologyTarget = [
        item.entity_name || item.entityName || item.entity_key || item.entityKey,
        attributeKeys.length ? attributeKeys.join('、') : '',
      ].filter(Boolean).join(' / ')
      const questionTarget = item.question_text || item.questionText || item.question_title || item.questionTitle || item.question || ''
      const questionId = item.question_id || item.questionId || ''
      const title = item.title || item.name || questionTarget || ontologyTarget || tableField || item.target_key || item.key || item.evidence_ref || item.ref || (questionId ? t('业务问题 {0}', [questionId]) : '') || ''
      const type = item.target_type || item.evidence_type || item.type || item.role || ''
      return {
        label: title || type || t('关联项'),
        value: item.summary || item.reason || item.excerpt || item.description || item.note || '-',
      }
    }).filter(item => item.label)
  }

  function buildAnalyticsSemanticRelationRows(asset = {}) {
    const relationGroups = [
      {
        label: t('业务问题'),
        meaning: t('这个术语或规则会帮助这些问题被正确理解、验证或回答。'),
        refs: normalizeAnalyticsSemanticRefs(asset.questionRefs || asset.question_refs),
      },
      {
        label: t('本体模型'),
        meaning: t('这个术语或规则已经被本体对象、属性或关系引用。'),
        refs: normalizeAnalyticsSemanticRefs(asset.ontologyRefs || asset.ontology_refs),
      },
      {
        label: t('数据字段'),
        meaning: t('问数落到这些表字段时，需要使用这个术语或规则解释口径。'),
        refs: normalizeAnalyticsSemanticRefs(asset.fieldRefs || asset.field_refs),
      },
      {
        label: t('知识资产'),
        meaning: t('这些资产或依据支撑了当前术语或规则的提取。'),
        refs: normalizeAnalyticsSemanticRefs(asset.evidenceRefs || asset.evidence_refs),
      },
    ]
    return relationGroups.flatMap(group => group.refs.map(ref => ({
      target: group.label,
      name: ref.label && ref.label !== '关联项' ? ref.label : group.label,
      role: ref.value && ref.value !== ref.label ? ref.value : group.meaning,
    })))
  }

  function buildAnalyticsSemanticGroupDrawerSections(node = {}) {
    const rows = Array.isArray(node.payload?.rows) ? node.payload.rows : []
    const assetType = node.analyticsSemanticType || node.payload?.assetType
    const relationCount = rows.reduce((sum, item) => sum + [
      ...(item.questionRefs || item.question_refs || []),
      ...(item.ontologyRefs || item.ontology_refs || []),
      ...(item.fieldRefs || item.field_refs || []),
      ...(item.evidenceRefs || item.evidence_refs || []),
    ].length, 0)
    return [
      {
        type: 'stats',
        title: analyticsSemanticTypeLabel(assetType),
        items: [
          { label: t('总数'), value: rows.length },
          { label: t('关联'), value: relationCount },
        ],
      },
      {
        type: 'info',
        title: analyticsSemanticTypeLabel(assetType),
        items: asItems([
          { label: t('类型'), value: node.title || analyticsSemanticTypeLabel(node.analyticsSemanticType) },
          { label: t('资产数'), value: t('{0} 条', [rows.length]) },
          { label: t('用途'), value: assetType === 'term' ? t('解释问数里的业务词') : t('约束问数查询口径'), wide: true },
        ]),
      },
      {
        type: 'table',
        title: t('语义资产'),
        columns: [
          { key: 'name', label: t('名称') },
          { key: 'type', label: t('类型') },
          { key: 'role', label: t('说明') },
        ],
        rows: rows.map(item => ({
          name: item.name || t('未命名语义'),
          type: analyticsSemanticTypeLabel(item.assetType || item.asset_type),
          role: item.description || '-',
        })),
      },
    ]
  }

  function buildAnalyticsSemanticAssetDrawerSections(node = {}) {
    const asset = node.payload || node || {}
    const metadata = asset.metadata || asset.metadata_json || {}
    const smartqa = metadata.smartqa || {}
    const assetType = asset.assetType || asset.asset_type || node.analyticsSemanticType
    const isTerm = assetType === 'term'
    const tags = normalizeAnalyticsSemanticTags(asset, metadata, smartqa)
    const aliases = Array.isArray(asset.aliases) ? asset.aliases : []
    const termExample = smartqa.termExample || smartqa.term_example || asset.termExample || asset.term_example || ''
    const relationRows = buildAnalyticsSemanticRelationRows(asset)

    const sections = [
      {
        type: 'info',
        title: isTerm ? t('业务术语') : t('业务规则'),
        className: 'analytics-semantic-detail',
        items: asItems(isTerm ? [
          {
            label: t('名称'),
            value: asset.name || node.title || '未命名术语',
            wide: true,
            className: 'analytics-semantic-name',
          },
          {
            label: t('术语说明'),
            value: asset.description || '暂无术语说明。',
            wide: true,
            className: 'analytics-semantic-main-text',
          },
          { label: t('别名'), value: aliases.length ? aliases.join('、') : '暂无别名', wide: true },
          {
            label: t('示例'),
            value: termExample || '暂无示例',
            wide: true,
            className: 'analytics-semantic-example',
          },
        ] : [
          {
            label: t('名称'),
            value: asset.name || node.title || '未命名规则',
            wide: true,
            className: 'analytics-semantic-name',
          },
          {
            label: t('规则说明'),
            value: asset.description || '暂无规则说明。',
            wide: true,
            className: 'analytics-semantic-main-text',
          },
          { label: t('标签'), value: tags.length ? tags.join('、') : '暂无标签', wide: true },
        ]),
      },
    ]
    if (relationRows.length) {
      sections.push({
        type: 'info',
        title: t('关联说明'),
        className: 'analytics-semantic-detail analytics-semantic-relation-note',
        items: asItems([
          {
            label: t('含义'),
            value: '关联表示这个语义已经被业务问题、本体模型、数据字段或知识资产引用，用来说明它会在哪些问数场景里生效、由哪些依据支撑。',
            wide: true,
            className: 'analytics-semantic-main-text',
          },
        ]),
      })
      sections.push({
        type: 'table',
        title: t('具体关联'),
        className: 'analytics-semantic-relations',
        columns: [
          { key: 'target', label: t('关联到'), width: '18%' },
          { key: 'name', label: t('具体对象'), width: '34%' },
          { key: 'role', label: t('说明') },
        ],
        rows: relationRows,
      })
    }
    return sections
  }

  function buildDrawerSections(node = {}, activeTab = 'detail', options = {}) {
    const safeNode = node || {}
    const nodeType = safeNode.nodeType || safeNode.type || resolveNodeType(safeNode)
    if (safeNode.type === 'versions' || Array.isArray(safeNode.payload?.versions)) return buildVersionHistoryDrawerSections(safeNode)
    if (nodeType === 'datasource') return buildDatasourceDrawerSections(safeNode, activeTab)
    if (nodeType === 'table') return buildTableDrawerSections(safeNode, activeTab)
    if (nodeType === 'field') return buildFieldDrawerSections(safeNode, activeTab, options)
    if (nodeType === 'knowledge-group') return buildKnowledgeGroupDrawerSections(safeNode, activeTab)
    if (nodeType === 'knowledge-asset') return buildKnowledgeAssetDrawerSections(normalizeKnowledgeAssetDrawerNode(safeNode), activeTab)
    if (nodeType === 'knowledge-flow-node') return buildKnowledgeFlowNodeDrawerSections(safeNode)
    if (nodeType === 'knowledge-flow-edge') return buildKnowledgeFlowEdgeDrawerSections(safeNode)
    if (nodeType === 'analytics-semantic-group') return buildAnalyticsSemanticGroupDrawerSections(safeNode)
    if (nodeType === 'analytics-semantic-asset') return buildAnalyticsSemanticAssetDrawerSections(safeNode)
    if (nodeType === 'question-group') return []
    if (nodeType === 'business-question') return buildBusinessQuestionValidationSections(normalizeBusinessQuestionDrawerNode(safeNode))
    if (nodeType === 'ontology-domain') return buildOntologyDomainDrawerSections(safeNode, activeTab)
    if (nodeType === 'ontology-object') return buildOntologyObjectDrawerSections(safeNode, activeTab)
    if (nodeType === 'ontology-attribute') return buildOntologyAttributeDrawerSections(safeNode, activeTab)
    if (nodeType === 'ontology-relation-group') return buildOntologyRelationGroupDrawerSections(safeNode, activeTab)
    if (nodeType === 'ontology-relation') return buildOntologyRelationDrawerSections(safeNode, activeTab)
    return buildGenericDrawerSections(safeNode, activeTab)
  }

  function buildVersionHistoryDrawerSections(node = {}) {
    const versions = Array.isArray(node.payload?.versions) ? node.payload.versions : []
    const governanceView = node.payload?.governanceView || 'governanceCandidates'
    const rollback = latestRollbackInfo()
    const restores = restoreHistoryList()
    const presentation = resolveReleaseGovernancePresentation(governanceView)
    const candidates = filterReleaseCandidatesForGovernanceView(
      node.payload?.releaseCandidates,
      governanceView,
    )
    const sectionActions = []
    const permissions = governancePermissions?.value || governancePermissions || {}
    const snapshots = Array.isArray(workbenchValidationSnapshots?.value)
      ? workbenchValidationSnapshots.value
      : (Array.isArray(workbenchValidationSnapshots) ? workbenchValidationSnapshots : [])
    const activeSnapshot = workbenchActiveValidationSnapshot?.value || workbenchActiveValidationSnapshot || null
    const activeFindings = Array.isArray(workbenchValidationFindings?.value)
      ? workbenchValidationFindings.value
      : (Array.isArray(workbenchValidationFindings) ? workbenchValidationFindings : [])
    const findingsByCandidate = workbenchValidationFindingsByCandidate?.value
      || workbenchValidationFindingsByCandidate
      || {}
    const loadingByCandidate = workbenchValidationLoadingByCandidate?.value
      || workbenchValidationLoadingByCandidate
      || {}
    const errorsByCandidate = workbenchValidationErrorsByCandidate?.value
      || workbenchValidationErrorsByCandidate
      || {}
    const qualityLabel = value => ({
      passed: t('通过'),
      waiver_required: t('需要风险豁免'),
      released_with_waiver: t('已带风险发布'),
      blocked: t('暂无法发布'),
      validating: t('检查中'),
      legacy_unverified: t('历史版本待检查'),
    }[String(value || '').toLowerCase()] || t('未评估'))
    // 过期原因的技术标识 → 用户可读说明
    const STALE_REASON_LABELS = {
      source_schema: t('来源结构已变化'),
      source_context: t('来源上下文已变化'),
      target_context: t('目标环境已变化'),
      preview: t('样例检查需要重新执行'),
      data_preview: t('样例检查需要重新执行'),
      llm_runtime: t('AI 运行配置已变化'),
      prompt: t('AI 生成说明已变化'),
    }
    const snapshotForCandidate = candidate => {
      const activeId = Number(candidate?.active_validation_snapshot_id || 0)
      if (activeId && Number(activeSnapshot?.id) === activeId) return activeSnapshot
      return snapshots.find(item => Number(item?.id) === activeId) || null
    }
    const findingsForCandidate = candidate => (
      Array.isArray(findingsByCandidate?.[candidate?.id])
        ? findingsByCandidate[candidate.id]
        : Number(candidate?.active_validation_snapshot_id || 0) === Number(activeSnapshot?.id || 0)
        ? activeFindings
        : []
    )
    // 2026-11-06（用户拍板）：待提交版本只展示**当前仍可发布**的候选；已撤回/已过期版本
    // 不能继续混在「待提交」里（用户会把它们当成还能发布的版本，而且它们的问题清单不代表
    // 当前草稿）。分组规则：
    // - active：pending/approved/validating 且候选内容与当前工作稿一致；
    // - stale：pending 但草稿在候选之后又变了（检查结果已过期，不能再发布这份版本）；
    // - cancelled：已撤回/拒绝的终态候选，只作为历史记录展示，不提供发布/豁免动作。
    const lifecycleOfCandidate = (item = {}) => {
      const status = String(item?.status || '').trim().toLowerCase()
      if (status === 'cancelled') return 'cancelled'
      if (['published', 'superseded', 'archived'].includes(status)) return 'published'
      const matchesWorkingCopy = item?.working_copy_alignment
        && typeof item.working_copy_alignment === 'object'
        ? item.working_copy_alignment.matches_working_copy
        : undefined
      if (matchesWorkingCopy === false) return 'stale'
      if (['pending_confirmation', 'pending_review', 'approved', 'validating'].includes(status)) return 'active'
      // 历史 rejected 候选仍按可确认候选处理（后端会把 rejected 归一成 pending_confirmation）。
      if (status === 'rejected') return 'active'
      return 'stale'
    }
    const candidateLifecycleOrder = { active: 0, stale: 1, cancelled: 2, published: 3 }
    candidates.sort((left, right) => (
      (candidateLifecycleOrder[lifecycleOfCandidate(left)] ?? 9)
      - (candidateLifecycleOrder[lifecycleOfCandidate(right)] ?? 9)
    ))
    const activeCandidateCount = candidates.filter(item => lifecycleOfCandidate(item) === 'active').length
    const inactiveCandidateCount = candidates.filter(item => ['stale', 'cancelled'].includes(lifecycleOfCandidate(item))).length
    return [
      {
        type: 'version-history',
        title: presentation.title,
        description: [
          presentation.description,
          // 回退只改工作稿、不改已固化版本 —— 在标题描述里点明，用户才知道列表里的 v1.15 为何仍在。
          rollback ? t('{0} 详见「恢复记录」。', [rollback.hint]) : '',
        ].filter(Boolean).join(' '),
        emptyText: presentation.emptyText,
        actions: sectionActions,
        // 2026-11-06：待提交版本只把「当前可继续发布」的候选算作待提交；
        // 已取消/已过期候选移到下方「已取消 / 已过期」分组，不计入待提交数量。
        activeCandidateCount,
        inactiveCandidateCount,
        rows: [
          ...candidates.map((item, index) => {
            const snapshot = snapshotForCandidate(item)
            const findings = findingsForCandidate(item).filter(finding => Number(finding.snapshot_id) === Number(item.active_validation_snapshot_id))
            const problemFindings = findings.filter(isReleaseProblemFinding)
              .sort((a, b) => Number(b.blocks_version_publish) - Number(a.blocks_version_publish))
            const summary = item.quality_summary || snapshot?.summary || {}
            const declaredQualityStatus = String(item.release_quality_status || snapshot?.quality_status || '').toLowerCase()
            const fatalCount = Number(summary.fatal || 0)
            const errorCount = Number(summary.error || 0)
            const hasFatal = findings.some(finding => (
              finding?.blocks_version_publish &&
              ['failed', 'skipped'].includes(String(finding?.status || '').toLowerCase())
              && String(finding?.severity || '').toLowerCase() === 'fatal'
            ))
            const hasNonWaivableBlocker = hasFatal || findings.some(finding => (
              ['failed', 'skipped'].includes(String(finding?.status || '').toLowerCase())
              && String(finding?.severity || '').toLowerCase() === 'error'
              && finding?.blocks_version_publish
              && (String(finding?.status || '').toLowerCase() !== 'failed' || !finding?.waivable)
            ))
            const qualityStatus = hasNonWaivableBlocker ? 'blocked' : declaredQualityStatus
            const hasWaivableError = findings.length
              ? findings.some(finding => (
                String(finding?.status || '').toLowerCase() === 'failed'
                && String(finding?.severity || '').toLowerCase() === 'error'
                && finding?.blocks_version_publish && finding?.waivable
              ))
              : errorCount > 0 && Number(summary.failed || 0) > 0
            const validationReady = item.validation_status === 'completed'
              && Number(item.active_validation_snapshot_id) > 0
              && (!snapshot || snapshot.status === 'completed')
              && !loadingByCandidate?.[item.id]
            const candidateQualityLabel = qualityStatus === 'released_with_waiver' ? t('已记录风险') : qualityLabel(qualityStatus)
            const lifecycle = lifecycleOfCandidate(item)
            const actions = []
            const candidateStatus = item.status === 'pending_review'
              ? 'approved'
              : item.status === 'rejected'
                ? 'pending_confirmation'
                : item.status
            if (permissions.canPublish && lifecycle === 'active' && (item.risk_summary?.collection_issues || []).some(issue => issue.code === 'identity_contract_changed')) {
              actions.push({ key: 'accept-identity-rebuild', label: t('接受全量重建'), type: 'primary' })
              actions.push({ key: 'review-identity-migration', label: t('处理身份变更'), type: 'default' })
            }
            if (hasWaivableError && !hasNonWaivableBlocker && validationReady && permissions.canConfirm && qualityStatus !== 'released_with_waiver' && candidateStatus === 'pending_confirmation') {
              actions.push({ key: 'record-release-waiver', label: t('记录风险豁免'), type: 'primary' })
            }
            if (qualityStatus === 'released_with_waiver' && item.waiver_decision_id && permissions.canConfirm && !['published', 'publishing', 'released', 'archived'].includes(candidateStatus)) {
              actions.push({ key: 'revoke-release-waiver', label: t('撤销豁免'), type: 'default' })
            }
            const canConfirmAndPublish = permissions.canPublish && (candidateStatus === 'approved' || permissions.canConfirm)
            if (presentation.operationMode === 'candidate' && ['validating', 'pending_confirmation', 'approved'].includes(candidateStatus) && canConfirmAndPublish && !hasNonWaivableBlocker
              && (candidateStatus === 'validating' || ['passed', 'released_with_waiver'].includes(qualityStatus))) {
              actions.push({ key: 'confirm-and-publish-release-candidate', label: t('确认发布'), type: 'primary' })
            }
            if (presentation.operationMode === 'candidate' && permissions.canConfirm && !permissions.canPublish
              && candidateStatus === 'pending_confirmation' && !hasNonWaivableBlocker && ['passed', 'released_with_waiver'].includes(qualityStatus)) {
              actions.push({ key: 'confirm-release-candidate', label: t('确认版本'), type: 'primary' })
            }
            if (permissions.canConfirm && ['pending_confirmation', 'approved'].includes(candidateStatus)) {
              actions.push({ key: 'refresh-release-validation', label: t('重新检查'), type: 'default' })
            }
            // 往回走：撤回待提交版本（与创建候选同权限），候选进入已取消终态，本体回到草稿
            if (permissions.canEdit && ['pending_confirmation', 'approved'].includes(candidateStatus)) {
              actions.push({ key: 'cancel-release-candidate', label: t('撤回版本'), danger: true })
            }
            // 已取消 / 已过期版本：不再提供发布、豁免、撤回等会改变结论的动作，
            // 唯一有效下一步是「用当前草稿重新创建待提交版本」。
            const lifecycleLabel = lifecycle === 'cancelled'
              ? t('已取消')
              : lifecycle === 'stale'
                ? t('已过期')
                : ''
            const lifecycleStatusText = lifecycle === 'cancelled'
              ? t('已取消 · 已撤回，不会再发布')
              : lifecycle === 'stale'
                ? t('已过期 · 草稿已有新变更')
                : `${formatVersionStatus(candidateStatus)} · ${candidateQualityLabel}`
            const lifecycleDescription = lifecycle === 'cancelled'
              ? t('该版本已撤回（取消），不会再发布，历史检查结果仅用于审计；如需发布，请用当前草稿重新创建待提交版本。')
              : lifecycle === 'stale'
                ? t('该版本创建后草稿又有新变更，历史检查结果已不能代表当前内容；如需发布，请用当前草稿重新创建待提交版本。')
                : ''
            if (lifecycle !== 'active') {
              // 已取消/已过期版本不在头部给动作：详情区的说明卡里提供
              // 「查看当前草稿的发布检查 / 用当前草稿重新创建」两个明确下一步，
              // 避免同一动作在头部和正文重复出现。
              actions.length = 0
            }
            return {
              key: `candidate-${item.id || index}`,
              candidateId: item.id,
              waiverDecisionId: item.waiver_decision_id,
              rowType: 'release-candidate',
              // pending = 待提交；inactive = 已取消/已过期（版本列表单独分组，不再混在待提交里）
              lifecycleGroup: lifecycle === 'active' ? 'pending' : 'inactive',
              lifecycleStatus: lifecycle,
              version: item.version || t('待提交版本 {0}', [index + 1]),
              status: lifecycleStatusText,
              statusShort: lifecycle === 'active' ? candidateQualityLabel : lifecycleLabel,
              // 已取消/已过期版本的说明由详情区的 lifecycle 说明卡统一承载，
              // 不再显示「检查通过后确认即可发布」这类与状态矛盾的话术。
              summary: lifecycle === 'active'
                ? (item.description || t('已从草稿保存的一份版本，检查通过后确认即可发布'))
                : '',
              facts: [],
              workingCopyChanged: lifecycle === 'active' ? !item.working_copy_alignment?.matches_working_copy : false,
              description: lifecycle === 'active'
                ? [
                  item.description || t('已从草稿保存的一份版本，检查通过后确认即可发布'),
                  item.working_copy_alignment?.message,
                ].filter(Boolean).join(' · ')
                : lifecycleDescription,
              createdAt: formatStandardDateTime(item.created_at),
              createdBy: '',
              releaseQualityStatus: qualityStatus,
              releaseQualityLabel: lifecycle === 'active' ? candidateQualityLabel : lifecycleLabel,
              validationStatus: item.validation_status || snapshot?.status || 'not_evaluated',
              knownDefectCount: fatalCount + errorCount,
              validationProblems: problemFindings.map(finding => ({ ...finding, ...releaseProblemPresentation(finding), candidate_id: item.id })),
              validationDetailsReady: validationReady && findings.length > 0,
              validationLoading: Boolean(loadingByCandidate?.[item.id]),
              validationError: String(errorsByCandidate?.[item.id] || ''),
              validationSnapshotId: snapshot?.id || item.active_validation_snapshot_id || null,
              validationSnapshotAt: snapshot?.completed_at || snapshot?.created_at || null,
              targetEligibility: item.target_eligibility || snapshot?.target_eligibility || {},
              hasFatal,
              actions,
            }
          }),
          ...(presentation.includeVersions ? versions : []).map((item, index) => {
            const releaseQualityStatus = String(item.release_quality_status || 'legacy_unverified').toLowerCase()
            const freshness = item.freshness && typeof item.freshness === 'object' ? item.freshness : {}
            const targetEligibility = item.target_eligibility && typeof item.target_eligibility === 'object'
              ? item.target_eligibility
              : {}
            const eligibilityStates = Object.values(targetEligibility).map(value => String(value || '').toLowerCase())
            const currentEligibility = String(
              item.current_target_eligibility
              || freshness.target_eligibility
              || (eligibilityStates.includes('stale')
                ? 'stale'
                : eligibilityStates.includes('blocked')
                  ? 'blocked'
                  : eligibilityStates.includes('not_evaluated')
                    ? 'not_evaluated'
                    : eligibilityStates.includes('ready')
                      ? 'ready'
                      : 'not_evaluated'),
            ).toLowerCase()
            const staleReasons = Array.isArray(freshness.stale_reasons)
              ? freshness.stale_reasons
              : (Array.isArray(item.stale_reasons) ? item.stale_reasons : [])
            // 用户可读的资格与过期原因说明，替代技术术语直出
            const targetStatusLabel = {
              ready: t('目标环境已就绪，可直接同步'),
              stale: t('需要重新确认目标环境后再同步'),
              blocked: t('目标环境同步被阻断，需处理后重试'),
              not_evaluated: t('尚未核验目标环境'),
            }[currentEligibility] || t('尚未核验目标环境')
            const staleReasonTexts = staleReasons.map(reason => STALE_REASON_LABELS[
              String(reason || '').toLowerCase()
            ] || String(reason || '').trim()).filter(Boolean)
            const qualityText = qualityLabel(releaseQualityStatus)
            return {
              key: item.id || item.version || index,
              versionId: item.version_id || item.id,
              rowType: 'published-version',
              candidateId: item.change_details?.release_candidate_id,
              version: item.version || item.model_version || t('版本 {0}', [index + 1]),
              status: qualityText,
              statusShort: qualityText,
              summary: item.description || item.change_summary || item.summary || t('未填写版本说明'),
              facts: [
                { label: t('发布质量'), value: qualityText },
                { label: t('目标同步资格'), value: targetStatusLabel },
                ...(staleReasonTexts.length
                  ? [{ label: t('需要重新检查的原因'), value: staleReasonTexts.join('、') }]
                  : []),
              ],
              description: [
                item.description || item.change_summary || item.summary || t('暂无说明'),
                t('发布质量：{0}', [qualityText]),
                t('目标同步资格：{0}', [targetStatusLabel]),
                staleReasonTexts.length ? t('需要重新检查的原因：{0}', [staleReasonTexts.join('、')]) : '',
              ].filter(Boolean).join(' · '),
              createdAt: formatStandardDateTime(item.published_at || item.created_at || item.updated_at),
              createdBy: item.created_by_name || item.created_by || item.publisher || '',
              releaseQualityStatus,
              releaseQualityLabel: qualityText,
              knownDefectCount: Number(item.known_defect_count || 0),
              validationSnapshotId: item.release_validation_snapshot_id || item.validation?.snapshot_id || null,
              targetEligibility,
              currentEligibility,
              freshness,
              staleReasons,
              actions: [
                { key: 'compare-published-version', label: t('与草稿对比') },
                ...(permissions.canPublish && item.change_details?.identity_transition && item.change_details?.release_candidate_id ? [
                  { key: 'review-identity-migration', label: t('处理身份变更') },
                  { key: 'accept-identity-rebuild', label: t('接受全量重建') },
                ] : []),
                ...(permissions.canEdit ? [{ key: 'restore-published-version', label: t('恢复为草稿') }] : []),
              ],
            }
          }),
          // 恢复记录（release_kind=checkpoint）：回退会留下一条，但默认列表只返回已固化版本，
          // 所以这里单列出来，用户才能在「版本与发布」里看到回退发生过、恢复到哪个版本。
          ...(presentation.includeVersions
            ? restores.map((item, index) => {
              const details = item.change_details && typeof item.change_details === 'object' ? item.change_details : {}
              const manifest = item.release_manifest && typeof item.release_manifest === 'object' ? item.release_manifest : {}
              const sourceVersion = details.rollback_source_version
                || manifest.rollback_source_version
                || (manifest.rollback_source_manifest || {}).version
                || ''
              const recordedAt = formatStandardDateTime(item.published_at || item.created_at || item.updated_at)
              return {
                key: `restore-${item.version_id || item.id || index}`,
                rowType: 'restore-record',
                version: item.version || t('恢复记录 {0}', [index + 1]),
                status: t('恢复记录'),
                statusShort: t('恢复记录'),
                summary: item.change_summary || t('一次版本恢复操作记录'),
                facts: [
                  ...(sourceVersion ? [{ label: t('来源版本'), value: sourceVersion }] : []),
                  { label: t('记录时间'), value: recordedAt || '-' },
                ],
                description: [
                  sourceVersion ? t('由 {0} 恢复生成的草稿', [sourceVersion]) : t('一次版本恢复操作记录'),
                  t('恢复只改草稿，不会修改任何已固化版本。'),
                ].join(' '),
                createdAt: recordedAt || '',
                createdBy: '',
                actions: [],
              }
            })
            : []),
        ],
      },
    ]
  }

  function buildDatasourceDrawerSections(node = {}, activeTab = 'detail') {
    const detail = node.detail || {}
    const datasourceQualityIssues = buildSourceQualityIssueRows(detail.qualityIssues, {
      sourceId: node.datasourceId || node.rawSource?.id || detail.actions?.find(action => action.key === 'assess_quality')?.sourceId,
    })
    const sections = {
      detail: [
        { type: 'info', title: t('数据来源信息'), items: asItems(detail.basic) },
        // 导入结果体检（2026-10-15）：文件型数据来源给一份"来源 ↔ 归一化 ↔ 落库"的三方对账，
        // 三方差不为零就红——这是判断"到底有没有丢行"的唯一入口（对齐 AI 读侧的 import_health）。
        {
          type: 'import-health',
          title: t('导入结果体检'),
          health: node.importHealth || null,
        },
        // 质量评估报告区块已移除：质量评估并非接入必选项，右侧详情浮框不再渲染
        // 「质量评估报告」卡片（质量结论统一在数据质量中心查看）。
        {
          type: 'info',
          title: detail.file?.length ? t('文件信息') : t('连接信息'),
          items: asItems(detail.file?.length ? detail.file : detail.connection),
        },
        { type: 'info', title: t('数据概况'), items: asItems(detail.stats) },
      ],
      mapping: [
        { type: 'note', title: t('接入到建模口径'), text: t('数据来源先完成结构识别、采样和质量评估，再作为本体建模、字段映射与转换规则的依据输入。') },
        { type: 'info', title: t('连接/文件来源'), items: asItems(detail.file?.length ? detail.file : detail.connection) },
      ],
      // 问题 TAB 只呈现与质量评估报告同源的问题清单；每条问题的说明与处理方式
      // 已在问题行内展示，不再渲染无问题关联的通用建议列表。
      issues: [
        {
          type: 'source-quality-list',
          title: t('数据来源质量问题'),
          tone: 'issue',
          rows: datasourceQualityIssues,
          emptyText: t('当前没有检测到质量问题。'),
        },
      ],
      sync: [
        { type: 'stats', title: t('治理相关数据量'), items: asItems(detail.stats) },
        { type: 'note', title: t('治理入口'), text: t('工作台展示数据来源的结构识别、采样和治理产物；发布批次和执行状态统一到数据同步模块查看。') },
      ],
    }
    return compactSections(sections[activeTab] || sections.detail)
  }

  function buildTableDrawerSections(node = {}, activeTab = 'detail') {
    const detail = node.detail || {}
    const fields = detail.fields || []
    const tableName = node.tableName || node.title || ''
    const tableObjectRows = buildSourceTableOntologyRows(fields)
    const tableQualityIssues = buildSourceQualityIssueRows(detail.qualityIssues, {
      sourceId: node.datasourceId || node.rawSource?.id || 0,
    })
    const sections = {
      detail: [
        { type: 'info', title: t('表信息'), items: asItems(detail.basic) },
        buildSourceQualitySummarySection(t('表级质量摘要'), detail.qualitySummary),
        { type: 'info', title: t('数据概况'), items: asItems(detail.stats) },
      ],
      mapping: [
        {
          type: 'table',
          title: t('表到本体对象'),
          rows: tableObjectRows,
          emptyText: t('暂无映射记录'),
        },
        { type: 'note', title: t('表级建模口径'), text: t('表级规则用于判断该表是生成独立对象、并入已有对象、拆分为多个对象，还是仅作为关系/枚举依据。字段级规则在下方映射卡片中维护。') },
      ],
      // 与数据来源问题 TAB 口径一致：只保留与质量报告同源的问题清单
      issues: [
        {
          type: 'table',
          title: t('表级质量问题'),
          rows: tableQualityIssues,
          columns: [
            { key: 'name', label: t('问题'), width: '20%' },
            { key: 'alias', label: t('说明'), width: '40%' },
            { key: 'type', label: t('维度'), width: '16%' },
            { key: 'status', label: t('状态'), width: '12%' },
            { key: '_actions', label: t('处理'), width: '12%' },
          ],
          rowActions: [
            { key: 'quality-locate', label: t('定位') },
            { key: 'quality-ai', label: t('AI 处理') },
          ],
        },
      ],
    }
    return compactSections(sections[activeTab] || sections.detail)
  }

  // 「字段处理情况」优先展示真实映射事实（与数据来源画布同源），
  // 不依赖按需生成的 AI 建模建议任务结果
  function buildTreatmentFromFieldMappingFacts(mappingRows = [], fieldRow = {}) {
    const rows = Array.isArray(mappingRows) ? mappingRows : []
    const mappedRows = rows.filter(row => row.mappingId)
    if (!mappedRows.length) {
      return {
        type: 'unmapped',
        label: t('尚未映射'),
        mapping_count: 0,
        rule_count: 0,
        mappings: [],
      }
    }
    const kinds = new Set(mappedRows.map(row => String(row.mappingType || '').toLowerCase()))
    const ruleText = mappedRows
      .map(row => [row.mappingRules, row.executionRule, row.detail].filter(Boolean).join(' '))
      .join(' ')
      .toLowerCase()
    let type = 'direct'
    let label = t('直接映射')
    // 与数据来源画布一致：规则文本与映射类型共同判定合并/拆分/转换
    if (['merge', 'merged', 'concat', 'combine', 'many_to_one'].some(item => kinds.has(item))
      || /merge|concat|join|合并|拼接/.test(ruleText)) {
      type = 'merge'
      label = t('与其他字段合并')
    } else if (['split', 'one_to_many'].some(item => kinds.has(item)) || /split|拆分/.test(ruleText)) {
      type = 'split'
      label = t('拆分到多个属性')
    } else if (['transform', 'conversion', 'convert'].some(item => kinds.has(item)) || /transform|转换/.test(ruleText)) {
      type = 'transform'
      label = t('转换后映射')
    }
    const ignoredRows = mappedRows.filter(row => row.status === '已忽略')
    if (ignoredRows.length && ignoredRows.length === mappedRows.length) {
      type = 'discarded'
      label = t('明确不参与建模')
    }
    const mappings = mappedRows.map(row => {
      const sourceText = String(row.sourceLabel || '')
      const dotIndex = sourceText.indexOf('.')
      return {
        source_fields: [{
          label: sourceText,
          table_name: dotIndex > 0 ? sourceText.slice(0, dotIndex) : '',
          field_name: dotIndex > 0 ? sourceText.slice(dotIndex + 1) : (row.name || sourceText),
        }],
        target_path: row.targetLabel || '',
        mapping_type: row.mappingType || 'direct',
      }
    })
    const ruleCount = mappedRows.filter(row => row.executionRule && !/缺失|暂无|^-$/.test(String(row.executionRule || ''))).length
    return {
      type,
      label,
      mapping_count: mappedRows.length,
      rule_count: ruleCount,
      mappings,
    }
  }

  function buildFieldDrawerSections(node = {}, activeTab = 'detail', options = {}) {
    const detail = node.detail || {}
    const tableName = node.tableName || node.payload?.tableName || node.payload?.table_name || ''
    const fieldName = node.fieldName || node.title || node.payload?.fieldName || node.payload?.field_name || ''
    const fieldRow = {
      name: node.title || node.fieldName || '',
      alias: node.alias || node.subtitle || '',
      type: detail.basic?.find(item => item.label === '数据类型')?.value || '',
      nullable: detail.basic?.find(item => item.label === '是否为空')?.value || '',
      nullRate: detail.basic?.find(item => item.label === '空值率')?.value || detail.qualitySummary?.nullRate || '',
      enumSummary: detail.basic?.find(item => item.label === '枚举摘要')?.value || detail.qualitySummary?.enumSummary || '',
      ontology: node.mappingSummary || detail.mapping?.find(item => item.label === '映射目标')?.value || '未映射',
      mappingTargets: node.mappingSummary || detail.mapping?.find(item => item.label === '映射目标')?.value || t('未映射'),
      role: detail.mapping?.find(item => item.label === '映射角色')?.value || '',
      status: detail.mapping?.find(item => item.label === '质量状态')?.value || '',
      mappings: node.mappings || [],
      mappingRules: node.mappingRules || detail.mapping?.find(item => item.label === '数据规则映射')?.value || '',
      // 处置状态必须带进来：「字段处理情况」区块与树/画布同源判定，
      // 漏了它会把已忽略字段显示成「尚未映射」（2026-09-17 用户实测）。
      disposition: node.disposition || '',
      ignored: node.ignored === true,
    }
    const fieldMappingRows = buildSourceFieldMappingFlowRows([fieldRow], tableName)
    const fieldQualityIssues = buildSourceQualityIssueRows(detail.qualityIssues, {
      sourceId: node.datasourceId || node.rawSource?.id || 0,
    })
    const fieldModelingAdvice = {
      ...(options.fieldModelingAdvice || { status: 'idle' }),
      // 处理情况与数据来源画布同源：直接用真实映射事实，AI 建议任务结果不再影响该区块
      current_treatment: buildTreatmentFromFieldMappingFacts(fieldMappingRows, fieldRow),
    }
    const fieldLocator = {
      datasourceId: node.datasourceId || node.payload?.datasourceId || node.payload?.datasource_id || null,
      schemaName: node.schemaName || node.payload?.schemaName || node.payload?.schema_name || '',
      tableName,
      fieldName,
    }
    const sections = {
      detail: [
        { type: 'info', title: t('字段信息'), items: asItems(detail.basic) },
        { type: 'field-modeling-advice', mode: 'treatment', title: t('字段处理情况'), state: fieldModelingAdvice, locator: fieldLocator },
        { type: 'field-modeling-advice', mode: 'advice', title: t('AI 处理建议'), state: fieldModelingAdvice, locator: fieldLocator },
        { type: 'field-modeling-advice', mode: 'samples', title: t('典型值'), state: fieldModelingAdvice, locator: fieldLocator },
      ],
      mapping: [
        {
          type: 'mapping-flow',
          title: t('字段到本体属性'),
          rows: fieldMappingRows,
          objectName: t('本体属性'),
          rowActions: [
          ],
        },
        { type: 'note', title: t('可调整动作'), text: t('字段映射应说明目标对象、目标属性、转换规则、身份规则参与情况和质量状态。未映射字段可以映射到已有属性、新建属性、合并/拆分到多个属性，或标记为不建模并说明原因。') },
      ],
      issues: [
        {
          type: 'table',
          title: t('字段质量问题'),
          rows: fieldQualityIssues,
          columns: [
            { key: 'name', label: t('问题'), width: '22%' },
            { key: 'alias', label: t('说明'), width: '38%' },
            { key: 'type', label: t('维度'), width: '16%' },
            { key: 'status', label: t('状态'), width: '12%' },
            { key: '_actions', label: t('处理'), width: '12%' },
          ],
          rowActions: [
            { key: 'quality-locate', label: t('定位') },
            { key: 'quality-ai', label: t('AI 处理') },
          ],
        },
        { type: 'note', title: fieldMappingRows.some(row => row.status === '未映射' || row.status === '待补映射') ? t('规则缺失') : t('规则检查'), text: fieldMappingRows.some(row => row.status === '未映射' || row.status === '待补映射') ? t('该字段尚未形成可执行映射规则，需要确认映射目标或明确不参与建模。') : t('该字段已有映射，请复核转换规则、身份规则和质量状态是否准确。') },
      ],
    }
    return (sections[activeTab] || sections.detail).filter(Boolean)
  }

  function buildKnowledgeAssetDrawerSections(node = {}, activeTab = 'detail') {
    const asset = node.payload || {}
    const assetType = node.knowledgeAssetType || asset.assetType || asset.type || 'asset'
    // 落点事实优先取后端随资产回传的 adoption；单独加载的引用索引作为补充（带 metadata/confidence）
    const refs = resolveKnowledgeReferences(asset, node.ontologyReferences || asset.ontologyReferences || {})
    const assetStatus = knowledgeAssetStatus(asset)
    const referencedObjects = refs.classNames?.join('、') || '-'
    const referenceRows = buildKnowledgeReferenceRows(refs, asset, node)
    const referenceCards = buildKnowledgeReferenceCards(refs, asset, node)
    const evidenceCards = buildKnowledgeEvidenceCards(asset, node, refs)
    const compactEvidenceRows = buildCompactKnowledgeEvidenceRows(asset, node)
    const baseItems = buildKnowledgeAssetSemanticOverview(asset, node, assetType).items
    const objectDetailSections = [
      { type: 'info', title: t('对象详情'), items: asItems([
        ...baseItems,
        { label: t('知识角色'), value: asset.is_core ? '核心对象' : '业务对象' },
        { label: t('业务定义'), value: asset.definition || node.summary || '暂无业务定义。', wide: true },
      ]) },
      {
        type: 'table',
        title: t('对象属性'),
        rows: buildKnowledgeObjectAttributeRows(asset),
        columns: [
          { key: 'name', label: t('属性名'), width: '24%' },
          { key: 'type', label: t('类型'), width: '16%' },
          { key: 'isPk', label: t('主键'), width: '12%' },
          { key: 'isRequired', label: t('必填'), width: '12%' },
          { key: 'description', label: t('描述'), width: '36%' },
        ],
      },
      {
        // 对象不止有属性，还有它能做什么：流程沉淀的动作/函数
        type: 'table',
        title: t('动作 / 函数'),
        rows: buildKnowledgeObjectActionRows(asset),
        columns: [
          { key: 'name', label: t('动作名'), width: '28%' },
          { key: 'kind', label: t('类型'), width: '18%' },
          { key: 'definition', label: t('说明'), width: '54%' },
        ],
      },
      // 对象反向追踪：该对象作为参与者/actor 出现在哪些业务流程中
      buildKnowledgeObjectFlowTraceSection(asset),
    ]
    const relationDetailSections = [
      {
        // 关系的 A -> B 小图：起点对象、关系谓词、终点对象
        type: 'knowledge-relation-diagram',
        title: t('关系结构'),
        subject: asset.subject_object_name || asset.subjectObjectName || '',
        subjectId: asset.subject_object_id ?? asset.subjectObjectId ?? null,
        predicate: asset.predicate || node.title || '',
        target: asset.object_object_name || asset.objectObjectName || '',
        targetId: asset.object_object_id ?? asset.objectObjectId ?? null,
        relationType: asset.relation_type || asset.relationType || '',
        summary: asset.description || '',
      },
      { type: 'info', title: t('关系详情'), items: asItems([
        ...baseItems,
        { label: t('起点对象'), value: asset.subject_object_name || asset.subjectObjectName || '-' },
        { label: t('关系描述'), value: asset.predicate || node.title || '-' },
        { label: t('终点对象'), value: asset.object_object_name || asset.objectObjectName || '-' },
        { label: t('关系类型'), value: asset.relation_type || '-' },
        { label: t('依据类型'), value: asset.evidence_type || '-' },
        { label: t('关系说明'), value: asset.description || `${asset.subject_object_name || '起点对象'} ${asset.predicate || node.title || '关联'} ${asset.object_object_name || '终点对象'}`, wide: true },
      ]) },
    ]
    // 流程详情浮框只保留有实际意义的内容：
    // 流程图形在中间画布展示、参与者/本体线索/沉淀口径在画布与沉淀流程中可见，不再在浮框重复；
    // 流程沉淀操作放在抽屉固定底栏（非 inline），始终可见
    const flowDetailSections = [
      { type: 'info', title: t('业务流程详情'), items: asItems([
        ...baseItems,
        { label: t('流程类型'), value: asset.flow_type || '-' },
        { label: t('流程说明'), value: asset.description || node.summary || '暂无流程说明。', wide: true },
      ]) },
      {
        // 流程沉淀：画布保存时后端自动把流程内容沉淀为知识资产（默认状态为候选，设计文档 §17）。
        // 操作放在抽屉固定底栏（非 inline），始终可见，不会随正文滚动被遮挡
        type: 'actions',
        title: t('流程沉淀'),
        actions: [
          { key: 'sediment_flow_all', label: t('沉淀为知识资产（对象/动作/状态/规则/关系）'), type: 'primary', assetType, asset },
        ],
      },
    ]
    const ruleDetailSections = [
      { type: 'info', title: t('规则详情'), items: asItems([
        ...baseItems,
        { label: t('规则类型'), value: asset.rule_kind || '-' },
        { label: t('适用范围'), value: asset.applicable_scope || '-' },
        { label: t('风险等级'), value: asset.severity || '-' },
        { label: t('规则说明'), value: asset.description || node.summary || '暂无规则说明。', wide: true },
      ]) },
      { type: 'info', title: t('规则表达'), items: asItems([
        { label: t('生效条件'), value: asset.condition_expression || '-' },
        { label: t('业务公式'), value: asset.business_formula || '-' },
      ]) },
    ]
    const termDetailSections = [
      { type: 'info', title: t('术语详情'), items: asItems([
        ...baseItems,
        { label: t('英文名'), value: asset.english_name || '-' },
        { label: t('别名'), value: formatKnowledgeList(asset.aliases) },
        { label: t('关联对象'), value: asset.related_object_id || '-' },
        { label: t('术语定义'), value: asset.definition || node.summary || '暂无术语定义。', wide: true },
        { label: t('字段映射提示'), value: asset.field_mapping_hint || '暂无字段映射提示。', wide: true },
      ]) },
    ]
    const questionDetailSections = buildKnowledgeQuestionSupportSections(asset, node, refs)
    const typedDetailSections = {
      object: objectDetailSections,
      relation: relationDetailSections,
      flow: flowDetailSections,
      rule: ruleDetailSections,
      term: termDetailSections,
      question: questionDetailSections,
    }
    const knowledgeOperationSection = buildKnowledgeOperationSection(assetType, asset, refs)
    // 对象详情的操作区与其它类型同一套动作（编辑 / 状态 / 删除 / AI 建模），不再各写一份
    const knowledgeObjectActions = assetType === 'object'
      ? {
        type: 'actions',
        title: t('知识资产操作'),
        variant: 'icon',
        actions: [
            { key: 'edit_knowledge_asset', label: t('编辑'), type: 'default', assetType, asset },
            buildKnowledgeStatusAction(assetType, asset),
            { key: 'delete_knowledge_asset', label: t('删除'), type: 'default', danger: true, assetType, asset },
            ...(buildKnowledgeModelingActionItems(assetType, asset, refs) || []),
          ].filter(Boolean),
        }
      : knowledgeOperationSection
    const sections = {
      detail: [
        ...(knowledgeObjectActions ? [knowledgeObjectActions] : []),
        ...(typedDetailSections[assetType] || [
          { type: 'info', title: t('知识资产详情'), items: asItems(baseItems) },
          { type: 'note', title: t('知识摘要'), text: node.summary || asset.definition || asset.description || asset.question || '-' },
        ]),
        { type: 'evidence-card-list', title: t('依据摘要'), rows: compactEvidenceRows },
      ],
      evidence: [
        { type: 'info', title: t('抽取依据'), items: asItems([
          { label: t('来源'), value: formatKnowledgeEvidenceSource(asset) },
          { label: t('提取方式'), value: formatKnowledgeEvidenceMethod(asset) },
          { label: t('提取时间'), value: formatDateTime(asset.created_at || asset.createdAt || asset.extracted_at || asset.extractedAt) },
          { label: t('提取人'), value: formatKnowledgeCreator(asset) || '系统自动提取' },
          { label: t('置信度'), value: formatKnowledgeConfidence(asset.confidence) },
        ]) },
        { type: 'evidence-card-list', title: t('来源与依据明细'), rows: evidenceCards },
      ],
      references: [
        { type: 'info', title: t('本体落点'), items: asItems([
          { label: t('状态'), value: `${assetStatus.effectiveLabel}（状态是决定，落点是事实：本体引用后即为"已采纳"）` },
          { label: t('落点数量'), value: String(refs.targets?.length || refs.referenceCount || 0) },
          { label: t('落点对象'), value: referencedObjects },
          { label: t('落点说明'), value: assetStatus.adoptionSummary, wide: true },
        ]) },
        { type: 'knowledge-reference-card-list', title: t('落点链路'), rows: referenceCards },
      ],
      history: [
        { type: 'history', title: t('知识资产时间线'), rows: [
          { time: formatHistoryTime(asset.created_at), title: t('知识抽取入库'), summary: t('来源任务 {0}', [asset.created_from_job_id || asset.extraction_task_id || '-']) },
          { time: formatHistoryTime(asset.updated_at), title: t('知识资产更新'), summary: asset.has_risk || asset.hasRisk ? formatKnowledgeList(asset.risk_reasons || asset.riskReasons) : t('资产内容已保存，可继续通过自然语言或页面编辑。') },
          { time: refs.referenced ? t('当前') : '', title: refs.referenced ? t('已被本体引用') : t('尚未被本体引用'), summary: refs.referenced ? t('关联 {0}', [referencedObjects]) : t('可在后续建模中作为依据使用。') },
        ].filter(row => row.time || row.title) },
        { type: 'table', title: t('当前落点快照'), rows: referenceRows },
      ],
    }
    return compactSections(sections.detail)
  }

  function stringifyRule(rule) {
    if (!rule) return '-'
    if (typeof rule === 'string') return rule
    if (Array.isArray(rule)) return rule.map(item => stringifyRule(item)).filter(item => item && item !== '-').join('；') || '-'
    return rule.description || rule.expression || rule.strategy || rule.template || JSON.stringify(rule)
  }

  function parseRuleObject(rule) {
    if (!rule) return {}
    if (typeof rule === 'object' && !Array.isArray(rule)) return rule
    if (typeof rule !== 'string') return {}
    try {
      const parsed = JSON.parse(rule)
      return parsed && typeof parsed === 'object' && !Array.isArray(parsed) ? parsed : {}
    } catch {
      return {}
    }
  }

  function formatObjectLabel(className = '') {
    const alias = getOntologyClassAlias(className)
    return alias && alias !== className ? `${alias}（${className}）` : className || '-'
  }

  function readSourceSchemaTables() {
    const value = sourceSchemaTables?.value ?? sourceSchemaTables
    return Array.isArray(value) ? value : []
  }

  function escapeRegExp(text = '') {
    return String(text).replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
  }

  // 把物理表名/字段名（table_<hash>、field_<hash>）替换为业务展示名，
  // 供关系详情浮框把技术标识翻译成用户能看懂的业务术语。
  function buildSourceBusinessNameIndex() {
    const tableNames = new Map()
    const fieldNames = new Map()
    for (const table of readSourceSchemaTables()) {
      const physicalTable = String(table.tableName || table.table_name || '').trim()
      const businessTable = String(
        table.tableAlias || table.table_alias || table.tableRef || table.table_ref
        || table.table_comment || table.display_name || '',
      ).trim()
      if (physicalTable) tableNames.set(physicalTable, businessTable || physicalTable)
      for (const field of (table.fields || [])) {
        const physicalField = String(field.fieldName || field.field_name || '').trim()
        const businessField = String(
          field.fieldAlias || field.field_alias || field.alias || field.display_name
          || field.comment || field.semantic_name || '',
        ).trim()
        if (physicalField) fieldNames.set(physicalField, businessField || physicalField)
      }
    }
    return { tableNames, fieldNames }
  }

  function humanizePhysicalTokens(text = '') {
    const { tableNames, fieldNames } = buildSourceBusinessNameIndex()
    const map = new Map()
    for (const [key, value] of fieldNames) if (value !== key) map.set(key, value)
    for (const [key, value] of tableNames) if (value !== key) map.set(key, value)
    if (!map.size) return String(text || '')
    const keys = [...map.keys()].sort((a, b) => b.length - a.length)
    const pattern = new RegExp(`\\b(${keys.map(escapeRegExp).join('|')})\\b`, 'g')
    return String(text || '').replace(pattern, match => map.get(match) ?? match)
  }

  function humanizeJoinCondition(condition = '') {
    return humanizePhysicalTokens(String(condition || ''))
      .replace(/\s+AND\s+/gi, ' 且 ')
  }

  /**
   * 关联字段（连接条件）——与关系编辑弹框的「关联字段」同一件事，用一行 `源表.源字段 = 目标表.目标字段` 表达。
   * 2026-10-10：详情浮框改成"把编辑弹框的内容结构化呈现"，所以这里给的是**连接条件**而不是两串字段清单。
   */
  function formatRelationJoinCondition(rel = {}) {
    const rule = parseRuleObject(rel.mapping_rule || rel.relationship_rule || rel.join_rule || rel.rule)
    const condition = String(rule.join_condition || '').trim()
    if (condition) return humanizeJoinCondition(condition)
    const rows = Array.isArray(rule.join_rows) ? rule.join_rows : []
    const pairs = rows
      .filter(row => row?.from_table && row?.from_field && row?.to_table && row?.to_field)
      .map(row => `${row.from_table}.${row.from_field} = ${row.to_table}.${row.to_field}`)
    if (pairs.length) return humanizeJoinCondition(pairs.join(' AND '))
    const endpointFields = formatRelationEndpointFields(rel)
    return endpointFields ? humanizeJoinCondition(endpointFields.replace(/、/g, ' = ')) : ''
  }

  /** 这批样本能产出多少条关系数据（与关系编辑弹框「样本试连」里的口径和数字完全一致） */
  function formatRelationFetchHint(rel = {}) {
    const evidence = relationValidationEvidence(rel)
    const fetch = evidence?.relation_fetch
    const stats = fetch?.available ? (fetch.stats || null) : null
    if (!stats) return ''
    if (Number(stats.edge_count || 0) > 0) {
      return t('这批样本能产出 {0} 条关系数据（扫描 {1} 行，其中连接键为空 {2} 行）', [stats.edge_count, stats.source_row_count, stats.blank_key_row_count || 0])
    }
    // 跨跳关系需要补一次跨表关联才渲染得出端点；本次没取到那段关联数据时如实说明
    if (Number(stats.context_missing_row_count || 0) > 0 || fetch?.context_resolution_note) {
      return t('这批样本要按连接字段补一次跨表关联才能算出关系数据，本次没取到那段关联数据，因此这里显示 0 条——不影响正式发布，同步执行期会重新解析')
    }
    return t('这批样本产出 0 条关系数据（扫描 {0} 行，其中连接键为空 {1} 行）——样本里没有能连上的行，不影响正式发布', [stats.source_row_count || 0, stats.blank_key_row_count || 0])
  }

  function relationSemanticStrengthLabel(value) {
    return { strong: t('强'), medium: t('中'), weak: t('弱') }[String(value || '').trim().toLowerCase()] || ''
  }

  // 2026-10-10（用户）：关系详情不再展示「来源表清单」（与两端对象重复），formatRelationSourceTables 随之删除。

  function formatRelationEndpointFields(rel = {}) {
    const refs = []
    const sourceRefs = Array.isArray(rel.source_field_refs) ? rel.source_field_refs : []
    for (const ref of sourceRefs) {
      if (!ref || typeof ref !== 'object') continue
      const table = ref.table_name || ref.table || ''
      const field = ref.field_name || ref.field || ''
      if (field) refs.push(table ? `${table}.${field}` : field)
    }
    if (!refs.length) {
      const rule = parseRuleObject(rel.mapping_rule || rel.relationship_rule || rel.join_rule || rel.rule)
      const condition = String(rule.join_condition || '')
      const re = /([A-Za-z0-9_]+)\s*\.\s*([A-Za-z0-9_]+)/g
      let match
      while ((match = re.exec(condition))) refs.push(`${match[1]}.${match[2]}`)
    }
    if (!refs.length) {
      refs.push(...[
        rel.from_field,
        rel.source_field,
        rel.left_field,
        rel.to_field,
        rel.target_field,
        rel.right_field,
      ].filter(Boolean))
    }
    return uniqueNonEmptyStrings(refs.map(ref => humanizePhysicalTokens(String(ref)))).join('、')
  }

  // 2026-10-10（用户）：关系详情不再展示长句「按…连接两端数据；起点…终点…」（技术口径），
  // 原来的 formatRelationRuleSummary 已删除；关联字段改由 formatRelationJoinCondition 给一行等式。
  // （被它顺带引用的 humanizeIdentityExpression / classBusinessLabel 仍被对象/属性详情使用，保留。）

  function cardinalityLabel(value) {
    return {
      one_to_one: t('一对一'),
      one_to_many: t('一对多'),
      many_to_one: t('多对一'),
      many_to_many: t('多对多'),
    }[value] || value || '—'
  }

  function materializationStatusPresentation(rel = {}) {
    const objectPresentation = objectRelationshipPresentation(rel)
    if (objectPresentation) return objectPresentation
    const mode = rel.materialization_mode || 'source_backed'
    const status = rel.materialization_status || 'pending'
    // 2026-10-10：文案与关系编辑弹框统一——「仅保存语义说明」→「只写语义」，
    // 用户看的其实是"这条关系会不会产生数据"。
    if (mode === 'semantic_only' && status === 'not_required') return { modeLabel: t('只写语义，不产生数据'), statusLabel: t('不产生数据'), statusColor: 'default', hint: '' }
    return {
      modeLabel: mode === 'semantic_only' ? t('只写语义，不产生数据') : mode === 'deferred' ? t('稍后配置；尚未安排实例生成') : t('按来源数据生成，发布时检查同步条件'),
      statusLabel: { pending: t('待配置/验证'), validated: t('受控样本中已观察到连接实例'), blocked: t('已阻断'), stale: t('需复核') }[status] || t('待配置/验证'),
      statusColor: { pending: 'warning', validated: 'success', blocked: 'error', stale: 'processing' }[status] || 'warning',
      hint: '',
    }
  }

  function relationValidationEvidence(rel = {}) {
    if (rel.validation_evidence && typeof rel.validation_evidence === 'object') return rel.validation_evidence
    const refs = Array.isArray(rel.evidence_refs) ? rel.evidence_refs : []
    return refs.find(item => item?.evidence_type === 'relationship_source_validation') || null
  }

  function buildRelationJoinExpectations(rel = {}) {
    const evidence = relationValidationEvidence(rel)
    const joins = Array.isArray(evidence?.join_evidence) ? evidence.join_evidence : []
    const scannedRowCount = Number(evidence?.relation_fetch?.stats?.source_row_count || 0)
    return joins.map(item => {
      const condition = humanizePhysicalTokens(item.condition || `${item.source_field} = ${item.target_field}`)
      const matchRate = Number(item.match_rate || 0)
      const matchedRowCount = Number(item.matched_row_count ?? 0)
      const sourceNonEmptyRowCount = Number(item.source_non_empty_row_count ?? 0)
      const hasJoinKeys = sourceNonEmptyRowCount > 0
      const matchRatePercent = hasJoinKeys ? `${(matchRate * 100).toFixed(1)}%` : ''
      // 命中率只做提示、不再有阻断语义（2026-09-21）：受控样本内 0 命中不等于全量连不上，
      // 因此不再用红色 error（红色保留给端点身份/规则契约等真正的阻断项）。
      const matchRateColor = matchRate >= 0.8 ? 'success' : 'warning'
      return {
        condition,
        matchRate,
        matchRatePercent,
        matchRateLabel: hasJoinKeys
          ? t('命中率 {0}（{1}/{2}）', [matchRatePercent, matchedRowCount, sourceNonEmptyRowCount])
          : t('样本关联字段为空（扫描 {0} 行）', [scannedRowCount || 0]),
        matchRateColor,
        matchedRowCount,
        sourceNonEmptyRowCount,
        scannedRowCount,
        hasJoinKeys,
        orphanRowCount: item.orphan_row_count ?? 0,
        inferredCardinalityLabel: cardinalityLabel(item.inferred_cardinality),
        declaredCardinalityLabel: item.declared_cardinality ? cardinalityLabel(item.declared_cardinality) : '',
        matchedSampleKeys: Array.isArray(item.matched_sample_keys) ? item.matched_sample_keys : [],
        orphanSampleKeys: Array.isArray(item.orphan_sample_keys) ? item.orphan_sample_keys : [],
      }
    })
  }

  function buildRelationMaterialization(rel = {}) {
    if (isObjectRelationship(rel.relationship_definition)) return objectRelationshipPresentation(rel)
    const presentation = materializationStatusPresentation(rel)
    const rule = parseRuleObject(rel.relationship_rule || rel.mapping_rule || rel.rule)
    const driver = rule.materialization_driver || {}
    const driverTable = humanizePhysicalTokens(driver.table || '')
    // 2026-10-10：详情里只回显"关系数据由哪张表产生"；是否来源关系决定要不要展示「样本试连」。
    return {
      modeLabel: presentation.modeLabel,
      statusLabel: presentation.statusLabel,
      statusColor: presentation.statusColor,
      driverTable,
      hasDriver: Boolean(driverTable),
      isSourceBacked: String(rel.materialization_mode || 'source_backed') === 'source_backed',
    }
  }

  function findAttributeMappings(className = '', attributeName = '') {
    return effectiveMappingDefinitions.value.filter(definition => {
      const target = definition.target && typeof definition.target === 'object' ? definition.target : {}
      const targetClass = definition.targetClass
        || definition.className
        || target.entity_key
        || target.entityKey
        || target.class_name
        || target.className
        || ''
      const targetAttribute = definition.targetAttribute
        || definition.attributeName
        || target.attribute_name
        || target.attributeName
        || ''
      return ontologyMappingTargetMatches(targetClass, targetAttribute, className, attributeName)
    })
  }

  function getMappingOperationLabel(mappingType = '', hasSource = true) {
    if (!hasSource) return t('新增')
    const normalized = String(mappingType || '').toLowerCase()
    if (['merge', 'merged', 'combine', 'many_to_one'].includes(normalized)) return t('合并')
    if (['split', 'one_to_many'].includes(normalized)) return t('拆分')
    if (['transform', 'transformed', 'expression', 'rule'].includes(normalized)) return t('转义')
    if (['identity', 'id', 'primary_key'].includes(normalized)) return t('身份')
    if (['field_ignore', 'field_delete'].includes(normalized)) return t('忽略')
    return t('映射')
  }

  function buildMappingSourceLabel(mapping = {}) {
    const fields = mapping.sourceFields?.length
      ? mapping.sourceFields
      : [{ tableName: mapping.sourceTable, fieldName: mapping.sourceField }]
    const labels = uniqueNonEmptyStrings(fields.map(item => (
      item.tableName && item.fieldName
        ? `${item.tableName}.${item.fieldName}`
        : item.fieldName || ''
    )))
    return labels.join('、')
  }

  function buildObjectMappingFlowRows(attrRows = [], objectLabel = '') {
    return attrRows.map(row => {
      const hasSource = row.ontology && row.ontology !== '新建属性/未绑定源字段'
      return {
        ...row,
        sourceLabel: hasSource ? row.ontology : t('未绑定来源字段'),
        targetLabel: t('{0}.{1}', [objectLabel || t('本体对象'), row.alias || row.name]),
        operationLabel: getMappingOperationLabel(row.mappingType, hasSource),
        detail: row.mappingRules || row.role || (hasSource ? t('直接字段映射') : t('需要补齐来源或确认新建属性')),
        executionRule: row.mappingRules || (hasSource ? t('直接字段映射') : t('规则缺失')),
        ruleStatus: resolveConfiguredRuleStatus(row.mappingRules, hasSource ? t('直接字段映射') : ''),
      }
    })
  }

  function formatIdentityRuleLabel(rule = '') {
    const text = String(rule || '').trim()
    const labels = {
      single_table: t('单表主键'),
      singleTable: t('单表主键'),
      composite_key: t('组合主键'),
      compositeKey: t('组合主键'),
      multi_source: t('多来源合成主键'),
      multiSource: t('多来源合成主键'),
      generated: t('系统生成主键'),
      manual: t('人工指定主键'),
      none: t('待配置'),
    }
    return labels[text] || text || t('待配置')
  }

  function formatIdentityStrategyLabel(identityRule = {}) {
    const rule = identityRule && typeof identityRule === 'object' ? identityRule : {}
    const strategy = String(rule.strategy || rule.rule_kind || rule.kind || '').trim()
    const keyFields = Array.isArray(rule.source_key_fields) ? rule.source_key_fields : []
    if (['generated', 'system_generated', 'uuid'].includes(strategy)) return t('系统生成主键')
    if (['manual', 'declared_pk', 'source_key'].includes(strategy)) {
      return keyFields.length > 1 ? t('组合主键') : t('单表主键')
    }
    if (keyFields.length > 1) return t('组合主键')
    return formatIdentityRuleLabel(strategy) || t('单表主键')
  }

  function buildAttributeGenerationSummary(generation = {}) {
    const spec = generation && typeof generation === 'object' ? generation : {}
    if (!Object.keys(spec).length) return t('未设置样例生成方式，将按属性类型默认生成。')
    const strategyLabels = {
      enum_choice: t('从允许值中选择'),
      template_sequence: t('按序号生成'),
      uniform: t('在范围内随机生成'),
      boolean_weighted: t('按比例生成真假值'),
      reference: '引用关联对象取值',
      use_observed_values: t('沿用已观测样例值'),
    }
    const parts = [
      strategyLabels[spec.strategy]
        || (String(spec.strategy || '').trim() ? String(spec.strategy).trim() : t('按属性类型默认生成')),
    ]
    if (String(spec.template || '').trim()) parts.push(t('模板：{0}', [String(spec.template).trim()]))
    const nullRate = Number(spec.null_rate)
    if (Number.isFinite(nullRate) && nullRate > 0) parts.push(t('约 {0}% 为空', [Math.round(nullRate * 100)]))
    return parts.join('；')
  }

  function formatAttributeMappingStatus(mappingStatus = '') {
    return ({
      unmapped: t('未映射'),
      mapped: t('已映射'),
      ignored: t('已忽略'),
      pending: t('待处理'),
      draft: t('草稿'),
    }[String(mappingStatus || '').trim().toLowerCase()] || String(mappingStatus || '').trim() || t('未映射'))
  }

  function formatPrimaryKeyFields(attrRows = []) {
    return attrRows
      .filter(row => row.role === '身份规则')
      .map(row => row.alias && row.alias !== row.name ? `${row.alias}（${row.name}）` : row.alias || row.name)
      .filter(Boolean)
      .join('、') || '-'
  }

  function parseSourceFieldRef(value = '') {
    const [tableName, ...fieldParts] = String(value || '').split('.')
    return {
      tableName: String(tableName || '').trim(),
      fieldName: String(fieldParts.join('.') || '').trim(),
    }
  }

  function uniqueSourceFieldRefs(fields = []) {
    const seen = new Set()
    return fields
      .map(field => ({
        tableName: String(field.tableName || field.table_name || field.table || '').trim(),
        fieldName: String(field.fieldName || field.field_name || field.name || '').trim(),
      }))
      .filter(field => {
        if (!field.tableName || !field.fieldName) return false
        const key = `${field.tableName.toLowerCase()}::${field.fieldName.toLowerCase()}`
        if (seen.has(key)) return false
        seen.add(key)
        return true
      })
  }

  function buildAttributeMappingFlowRows(mappings = [], node = {}, attr = {}) {
    const attrName = node.attributeName || attr.attr_key || attr.name || attr.name_en || node.title || ''
    const attrAlias = attr.alias || attr.name_zh || attr.display_name || node.title || attrName
    const objectLabel = node.classAlias || node.className || t('本体对象')
    const targetLabel = `${objectLabel}.${attrAlias || attrName}`
    const rows = mappings.map((mapping, index) => {
      const sourceLabel = buildMappingSourceLabel(mapping)
      const mappingPresentation = mapping.mappingPresentation
        || resolveMappingPresentation(mapping, attr)
      return {
        key: mapping.id || `${mapping.sourceTable || 'source'}-${mapping.sourceField || index}`,
        mappingId: mapping.id,
        rawDefinition: mapping.rawDefinition,
        name: mapping.sourceField || `mapping_${index + 1}`,
        alias: mapping.sourceFields?.[0]?.fieldComment || mapping.sourceField || sourceLabel,
        type: mapping.sourceFields?.[0]?.fieldType || '-',
        ontology: `${mapping.targetClass}.${mapping.targetAttribute}`,
        targetFields: [{
          class_name: mapping.targetClass || node.className || '',
          attribute_name: mapping.targetAttribute || attrName || '',
          attribute_alias: (
            mapping.targetAttributeAlias
            && mapping.targetAttributeAlias !== mapping.targetAttribute
              ? mapping.targetAttributeAlias
              : attrAlias
          ) || mapping.targetAttribute || attrName || '',
        }],
        sourceLabel: sourceLabel || t('未绑定来源字段'),
        sourceFields: mapping.sourceFields?.length
          ? mapping.sourceFields.map(field => {
            const fieldName = field.fieldName || field.field_name || field.name || ''
            const fieldComment = field.fieldComment || field.field_comment || field.comment || field.alias || ''
            const tableName = field.tableName || field.table_name || mapping.sourceTable || ''
            const datasourceName = field.datasourceName || field.datasource_name || mapping.datasourceName || ''
            return {
              key: `${tableName}-${fieldName}-${index}`,
              title: fieldComment && fieldComment !== fieldName
                ? `${fieldComment}（${fieldName}）`
                : fieldName,
              subtitle: [datasourceName, tableName].filter(Boolean).join(' / ') || t('来源字段'),
            }
          }).filter(field => field.title)
          : (sourceLabel && sourceLabel !== '未绑定来源字段'
            ? [{
              key: `source-${mapping.sourceTable || ''}-${mapping.sourceField || index}`,
              title: mapping.sourceField || sourceLabel,
              subtitle: [mapping.datasourceName || '', mapping.sourceTable || ''].filter(Boolean).join(' / ') || t('来源字段'),
            }]
            : []),
        targetLabel,
        operationLabel: getMappingOperationLabel(mapping.mappingType, Boolean(sourceLabel)),
        detail: mapping.mappingRule || mappingPresentation.mappingTypeLabel,
        role: mappingPresentation.isIdentity ? t('身份规则') : t('字段映射'),
        status: ['ignored', 'unresolved'].includes(String(mapping.status || '').trim().toLowerCase())
          ? (String(mapping.status).trim().toLowerCase() === 'ignored' ? t('已忽略') : t('待处理'))
          : t('已映射'),
        mappingRules: mapping.mappingRule || mappingPresentation.mappingTypeLabel,
        executionRule: mapping.executionRule || mapping.mappingRule || mappingPresentation.mappingTypeLabel,
        ruleStatus: mappingPresentation.statusLabel,
        mappingType: mapping.mappingType || 'direct',
        mappingPresentation,
        hasExecutableRule: mappingPresentation.hasExecutableRule,
      }
    })
    if (rows.length) return rows
    const unmappedPresentation = resolveMappingPresentation({
      mappingType: 'direct',
      hasMapping: true,
      hasExecutableRule: false,
      ruleCanvasStatus: 'missing',
    }, attr)
    return [{
      key: `${node.className || 'ontology'}-${attrName || 'attribute'}-unmapped`,
      name: attrName || 'attribute',
      alias: attrAlias || attrName,
      type: attr.type || attr.data_type || attr.value_type || '-',
      ontology: t('{0}.{1}', [node.className || t('本体对象'), attrName || t('属性')]),
      sourceLabel: t('未绑定来源字段'),
      targetLabel,
      operationLabel: t('新增'),
      detail: t('暂无来源字段，需要确认是新建属性、计算属性，还是遗漏映射。'),
      role: unmappedPresentation.isIdentity ? t('身份规则') : t('业务属性'),
      status: t('待补映射'),
      mappingRules: stringifyRule(attr.mapping_rule || attr.data_mapping_rule) || unmappedPresentation.mappingTypeLabel,
      executionRule: stringifyRule(attr.mapping_rule || attr.data_mapping_rule) || unmappedPresentation.statusLabel,
      ruleStatus: unmappedPresentation.statusLabel,
      mappingType: unmappedPresentation.mappingType,
      mappingPresentation: unmappedPresentation,
      hasExecutableRule: unmappedPresentation.hasExecutableRule,
    }]
  }

  function buildVersionDrawerSections(
    versions = workbenchVersionHistory,
    governanceView = 'governanceCandidates',
  ) {
    return buildVersionHistoryDrawerSections({
      payload: {
        versions: Array.isArray(versions?.value) ? versions.value : versions,
        releaseCandidates: Array.isArray(workbenchReleaseCandidates?.value)
          ? workbenchReleaseCandidates.value
          : (workbenchReleaseCandidates || []),
        governanceView,
      },
    })
  }

  function buildWorkingCopyDrawerSections() {
    const summary = workbenchLifecycleSummary?.value || workbenchLifecycleSummary || {}
    const workingCopy = summary.working_copy || {}
    const candidate = summary.latest_candidate
    const candidateAligned = candidate && ['pending_confirmation', 'validating', 'pending_review', 'approved'].includes(candidate.status)
      ? candidate.working_copy_alignment?.matches_working_copy : null
    const rollback = latestRollbackInfo()
    const diff = workingCopy.diff_from_published || {}
    const permissions = governancePermissions?.value || governancePermissions || {}
    const classDelta = [
      Number(diff.added_class_count || 0),
      Number(diff.removed_class_count || 0),
      Number(diff.modified_class_count || 0),
    ]
    const relationshipDelta = [
      Number(diff.added_relationship_count || 0),
      Number(diff.removed_relationship_count || 0),
      Number(diff.modified_relationship_count || 0),
    ]
    // 2026-10-31 后端 lifecycle diff 增加了属性变更计数（attribute_added/removed/type_changed/renamed），
    // 前端「版本与发布 → 草稿状态」需要展示属性增量；此前只加了展示、漏了变量定义，
    // 打开「版本与发布」TAB 直接 ReferenceError: attributeDelta is not defined（2026-11-05 真机）。
    const attributeDelta = [
      Number(diff.added_attribute_count || 0),
      Number(diff.removed_attribute_count || 0),
      Number(diff.attribute_type_changed_count || 0) + Number(diff.renamed_attribute_count || 0),
    ]
    const mappingChanged = Boolean(workingCopy.mapping_changed_since_published)
    const formatDelta = (counts) => {
      const [added, removed, modified] = counts
      const parts = []
      if (added) parts.push(t('新增 {0}', [added]))
      if (removed) parts.push(t('删除 {0}', [removed]))
      if (modified) parts.push(t('修改 {0}', [modified]))
      return parts.length ? parts.join(' · ') : t('无变化')
    }
    const changedTotal = classDelta.reduce((sum, item) => sum + item, 0)
      + attributeDelta.reduce((sum, item) => sum + item, 0)
      + relationshipDelta.reduce((sum, item) => sum + item, 0)
      + (mappingChanged ? 1 : 0)
    return [
      {
        type: 'info',
        title: t('草稿状态'),
        actions: permissions.canEdit
          ? [{ key: 'create-release-candidate', label: t('创建待提交版本'), type: 'primary' }]
          : [],
        items: [
          {
            label: t('与待提交版本相比'),
            value: candidateAligned == null ? t('暂无可比版本') : candidateAligned ? t('内容一致') : t('内容有变化'),
          },
          {
            label: t('与正式发布版本相比'),
            value: workingCopy.changed_since_published ? t('有尚未发布的变更') : t('内容一致'),
            tone: workingCopy.changed_since_published ? 'changed' : 'clean',
          },
          // 回退标识：回退只改工作稿、不改已固化版本，草稿状态必须点明来源，否则用户以为回退没生效。
          ...(rollback
            ? [{
              label: t('草稿来源'),
              value: rollback.hint,
              tone: 'changed',
            }]
            : []),
        ],
      },
      {
        type: 'change-summary',
        title: t('变更内容'),
        description: t('与最近已固化版本相比，逐类呈现草稿改了些什么'),
        hasChanges: changedTotal > 0,
        emptyText: t('草稿与已固化版本一致，暂无变更'),
        items: [
          {
            key: 'classes',
            label: t('对象'),
            value: formatDelta(classDelta),
            tone: classDelta.some(item => item) ? 'changed' : 'none',
          },
          {
            key: 'attributes',
            label: t('属性'),
            value: formatDelta(attributeDelta),
            tone: attributeDelta.some(item => item) ? 'changed' : 'none',
          },
          {
            key: 'relationships',
            label: t('关系'),
            value: formatDelta(relationshipDelta),
            tone: relationshipDelta.some(item => item) ? 'changed' : 'none',
          },
          {
            key: 'mapping',
            label: t('映射规则'),
            value: mappingChanged ? t('有修改') : t('没有修改'),
            tone: mappingChanged ? 'changed' : 'none',
          },
        ],
      },
    ]
  }

  function buildSourceFieldMappingFlowRows(fields = [], tableName = '') {
    return fields.flatMap(field => {
      const sourceLabel = tableName ? `${tableName}.${field.name}` : field.name
      if (field.mappings?.length) {
        return field.mappings.map((mapping, index) => {
          const mappingPresentation = mapping.mappingPresentation
            || resolveMappingPresentation(mapping, mapping)
          const targetAlias = uniqueNonEmptyStrings([
            mapping.classAlias || getOntologyClassAlias(mapping.className),
            mapping.attributeAlias || mapping.attributeName,
          ]).join('.')
          return {
            key: `${field.name}-${mapping.className || 'ontology'}-${mapping.attributeName || index}`,
            mappingId: mapping.mappingId || mapping.id || '',
            rawDefinition: mapping.rawDefinition || null,
            name: field.name,
            alias: field.alias,
            type: field.type,
            sourceLabel,
            targetLabel: targetAlias || t('{0}.{1}', [mapping.className || t('本体对象'), mapping.attributeName || t('属性')]),
            operationLabel: getMappingOperationLabel(mapping.mappingType, true),
            detail: mapping.mappingRule || mappingPresentation.mappingTypeLabel,
            role: mappingPresentation.isIdentity ? t('身份规则') : (mapping.role || field.role || t('字段映射')),
            status: ['ignored', 'unresolved'].includes(String(mapping.status || field.status || '').trim().toLowerCase())
              ? (String(mapping.status || field.status).trim().toLowerCase() === 'ignored' ? t('已忽略') : t('待处理'))
              : t('已映射'),
            mappingRules: mapping.mappingRule || field.mappingRules || mappingPresentation.mappingTypeLabel,
            executionRule: mapping.executionRule || mapping.mappingRule || field.mappingRules || mappingPresentation.mappingTypeLabel,
            ruleStatus: mappingPresentation.statusLabel,
            ontology: `${mapping.className || ''}.${mapping.attributeName || ''}`,
            mappingType: mapping.mappingType || mappingPresentation.mappingType,
            mappingPresentation,
            hasExecutableRule: mappingPresentation.hasExecutableRule,
            raw: { ...field.raw, field, mapping },
          }
        })
      }
      // 被明确忽略的字段：忽略记录没有目标属性，不会出现在 field.mappings 里
      // （normalizeMappingDefinitions 会过滤掉无目标记录），所以必须按 field.disposition
      // 单独判一次，否则字段详情会显示"未映射"，与树圆点/画布列表的「已忽略」互相矛盾。
      if (field.ignored === true || String(field.disposition || '').trim().toLowerCase() === 'ignored') {
        return [{
          key: `${field.name}-ignored`,
          name: field.name,
          alias: field.alias,
          type: field.type,
          sourceLabel,
          targetLabel: t('已忽略（不参与建模）'),
          operationLabel: t('已忽略'),
          detail: t('该字段被明确标记为不参与建模，不是遗漏。需要重新建模时改回映射即可。'),
          role: field.role || t('已忽略字段'),
          status: t('已忽略'),
          mappingRules: field.mappingRules || t('已忽略'),
          executionRule: field.mappingRules || t('已忽略'),
          ruleStatus: t('已忽略'),
          ontology: t('已忽略'),
          raw: field.raw || field,
        }]
      }
      return [{
        key: `${field.name}-unmapped`,
        name: field.name,
        alias: field.alias,
        type: field.type,
        sourceLabel,
        targetLabel: t('未绑定本体属性'),
        operationLabel: t('待补'),
        detail: t('该源字段尚未进入本体属性映射，需要确认是遗漏映射、计算字段，还是不参与建模。'),
        role: field.role || t('未归类字段'),
        status: field.status || t('未映射'),
        mappingRules: field.mappingRules || t('暂无规则'),
        executionRule: field.mappingRules || t('规则缺失'),
        ruleStatus: t('规则缺失'),
        ontology: field.ontology || t('未映射'),
        raw: field.raw || field,
      }]
    })
  }

  function buildOntologyAttributeRows(cls = {}) {
    const identityRule = cls.identity_rule || cls.primary_key_rule || cls.id_rule || null
    return (cls.attributes || [])
      .filter(attr => !isPlatformSyntheticAttribute(attr || {}))
      .map((attr, index) => {
      // 与左侧对象树、映射规则树、对象结构图共用同一套稳定键取值（attr_key 优先）：
      // 映射定义的 target.attribute_name 用的是稳定键，用展示名(name/name_en 驼峰)匹配
      // 会把已有映射误判成「未配置 / 未绑定来源字段」。
      const attrName = resolveOntologyAttributeKey(attr, index)
      const mappings = findAttributeMappings(cls.class_name, attrName)
      const attrIdentityRule = attr.identity_rule || attr.identityRule || attr.primary_key_rule || attr.id_rule || null
      const hasIdentityRule = hasMeaningfulOntologyIdentityRule(attr)
        || (Boolean(attr.is_primary_key || attr.primary_key || attr.is_pk) && hasMeaningfulOntologyIdentityRule(identityRule))
      const sourceFields = uniqueNonEmptyStrings(mappings.flatMap(mapping => (
        mapping.sourceFields?.length
          ? mapping.sourceFields.map(item => `${item.tableName || '-'}.${item.fieldName}`)
          : [`${mapping.sourceTable || '-'}.${mapping.sourceField}`]
      )))
      const sourceFieldRefs = uniqueNonEmptyStrings(mappings.flatMap(mapping => (
        mapping.sourceFields?.length
          ? mapping.sourceFields.map(item => `${item.tableName || item.table_name || mapping.sourceTable || ''}.${item.fieldName || item.field_name || mapping.sourceField || ''}`)
          : [`${mapping.sourceTable || ''}.${mapping.sourceField || ''}`]
      )))
        .map(parseSourceFieldRef)
        .filter(item => item.tableName && item.fieldName)
      const directSource = uniqueNonEmptyStrings([
        attr.source_table && attr.source_field ? `${attr.source_table}.${attr.source_field}` : '',
        attr.table_name && attr.field_name ? `${attr.table_name}.${attr.field_name}` : '',
      ])
      const directSourceRefs = directSource
        .map(parseSourceFieldRef)
        .filter(item => item.tableName && item.fieldName)
      const hasSource = Boolean(sourceFieldRefs.length || directSourceRefs.length)
      const mappingType = mappings.length > 1 ? 'merge' : mappings[0]?.mappingType || (hasSource ? 'direct' : '')
      const mappingForPresentation = mappings.length
        ? { ...mappings[0], mappingType }
        : hasSource
          ? { mappingType, hasExecutableRule: false, ruleCanvasStatus: 'missing' }
          : null
      const mappingPresentation = resolveMappingPresentation(mappingForPresentation, {
        ...attr,
        ...(hasIdentityRule ? { identity_rule: attrIdentityRule || identityRule } : {}),
      })
      const mappingRules = uniqueNonEmptyStrings(mappings.map(item => item.mappingRule).filter(Boolean)).join('；')
        || stringifyRule(attr.mapping_rule || attr.data_mapping_rule)
        || (mappingPresentation.statusKey === 'empty' ? '' : mappingPresentation.mappingTypeLabel)
      const rowStatus = mappingPresentation.statusKey === 'ignored'
        ? t('已忽略')
        : ['direct', 'identity', 'configured'].includes(mappingPresentation.statusKey)
          ? t('已映射')
          : t('待补映射')
      // 这条属性是否处于有效锁（自身锁 / 随对象或业务域锁）—— 用户 2026-10-14：
      // 「已锁定的对象、属性、业务域…是否应该在画布、浮框中也有所显示？」
      const lockState = lockStateOf('attribute', {
        ...attr,
        name: attrName,
        class_name: cls.class_name,
        entity_key: cls.entity_key || cls.class_name,
        domain_key: cls.domain_key || cls.domainKey || cls.domain_id || cls.domain,
      })
      return {
        name: attrName,
        alias: attr.alias || attr.name_zh || attr.display_name || attrName,
        type: attr.type || attr.data_type || attr.value_type || 'string',
        ontology: uniqueNonEmptyStrings([...sourceFields, ...directSource]).join('、') || t('新建属性/未绑定源字段'),
        role: mappingPresentation.isIdentity ? t('身份规则') : t('业务属性'),
        status: rowStatus,
        // 锁：列表行渲染成胶囊（`WorkbenchAttributeList`），文案走同一份 `ontologyLockSummary`
        locked: Boolean(lockState),
        lockScope: String(lockState?.scope || ''),
        lockSummary: ontologyLockSummary(lockState),
        hasSource,
        sourceFields: uniqueSourceFieldRefs([...sourceFieldRefs, ...directSourceRefs]),
        sourceLabel: hasSource ? uniqueNonEmptyStrings([...sourceFields, ...directSource]).join('、') : t('未绑定来源字段'),
        targetLabel: t('{0}.{1}', [cls.class_alias || cls.name_zh || cls.class_name || t('本体对象'), attr.alias || attr.name_zh || attr.display_name || attrName]),
        operationLabel: getMappingOperationLabel(mappingType, hasSource),
        mappingType,
        mappingId: mappings[0]?.id || '',
        rawDefinition: mappings[0]?.rawDefinition || null,
        mappingRules,
        executionRule: mappingRules || mappingPresentation.statusLabel,
        ruleStatus: mappingPresentation.statusLabel,
        mappingPresentation,
        hasExecutableRule: mappingPresentation.hasExecutableRule,
        identityRule: attrIdentityRule || (mappingPresentation.isIdentity ? identityRule : null),
        generationRuleRef: attr.generation_rule_ref || attr.generationRuleRef || '',
        raw: attr,
      }
    })
  }

  function buildOntologyObjectDrawerSections(node = {}, activeTab = 'detail') {
    const payload = resolveReportObject(node, ontologyClasses?.value ?? ontologyClasses)
    if (!payload) return [] // selected object no longer exists in this model
    const attrRows = buildOntologyAttributeRows(payload)
    const className = payload.class_name || node.className || ''
    // 这个对象是否被锁（自身 / 随业务域）—— 用户 2026-10-14：只有资源树挂胶囊，浮框里看不出来。
    const objectLockState = lockStateOf('entity', {
      ...payload,
      class_name: className,
      domain_key: payload.domain_key || payload.domainKey || payload.domain_id || payload.domain || node.domainKey,
    })
    // 用户 2026-10-14：「对象详情浮框中的属性映射的区块没有必要显示」⇒ 这里**删掉**了那行汇总。
    // 原因：同屏的「属性列表」每个属性自己就写着「来源字段 / 直接映射 / 未绑定来源字段」，
    // 浮框的「对象定义」只留对象级事实（中文名/英文名/业务域/锁定/**身份规则**）。
    // 用户 2026-10-14：**对象级**缺口也要有一句话 + 入口 —— 属性映射是属性级缺口，「身份规则不完整」是对象级缺口。
    // ⚠️ 判据必须用**接口真的交给前端的**那份规则（真机核对过 `/structured/graph` 的返回）：
    //   类级 `cls.identity_rule` = `{datasource_id, id_expression, primary_source_table, source_key_fields, strategy}`，
    //   身份属性的 `source_field_refs.identity_rule` 是同一份；
    //   **接口不带 `sample_validation`**（DB 里那份是持久化的**旧**校验结论，可能已过期）⇒
    //   前端判不了"发布会不会被拦"，只能判"规则本身缺什么"，并把缺的项如实列出来。
    //   （`table_7c6f2dfd` 就是"规则已完整、但 DB 里旧结论仍写 blocked"的情形，已在 bugs.md 登记待查。）
    const identityAttr = (payload.attributes || payload.attrs || []).find(item => (
      item?.source_field_refs?.identity_rule
      || item?.sourceFieldRefs?.identityRule
      || item?.is_primary_key
      || item?.is_pk
    ))
    const identityRule = {
      ...(identityAttr?.source_field_refs?.identity_rule || {}),
      ...(payload.identity_rule || payload.identityRule || {}),
    }
    const identityMissing = []
    if (!String(identityRule.primary_source_table || '').trim()) identityMissing.push(t('主来源表'))
    if (!(Array.isArray(identityRule.source_key_fields) ? identityRule.source_key_fields : []).length) identityMissing.push(t('身份字段'))
    if (!String(identityRule.id_expression || '').trim()) identityMissing.push(t('ID 表达式'))
    if (!Number(identityRule.datasource_id || 0)) identityMissing.push(t('数据来源'))
    const identitySummary = identityMissing.length
      ? t('{0}{1}', [t('不完整：还缺 {0}', [identityMissing.join('、')]), t('。点下方「编辑对象」，在「对象身份与来源」里补齐（缺身份规则会在发布/同步时失败）')])
      : t('已配置')
    const modelingReport = typeof context.getModelingReport === 'function'
      ? (context.getModelingReport() || {})
      : (context.modelingReport || {})
    const quality = context.workbenchQualitySummary?.value ?? context.workbenchQualitySummary
    const objectIssueRows = (quality?.quality_issues || []).filter(issue => {
      const values = [
        issue?.target,
        issue?.entity_key,
        issue?.ontology_object_key,
        ...(issue?.scope_entity_keys || []),
        ...(issue?.attribute_targets || []).map(item => item?.entity_key || item?.class_name || item),
        ...(Array.isArray(issue?.targets) ? issue.targets : []),
      ].map(value => String(value || '').trim()).filter(Boolean)
      return values.some(value => value === className || value.startsWith(`${className}.`))
    })
    const facts = objectReportFacts({ ...payload, class_name: className }, attrRows, ontologyRelationships?.value || [], modelingReport)
    const mappedAttributeCount = facts.attributes.filter(attr => attr.configured).length
    const executableAttributeCount = facts.attributes.filter(attr => attr.executable).length
    const objectLabel = payload.class_alias || payload.name_zh || node.title || className
    const analysis = analyzeObjectPrinciples({ object: { ...payload, class_name: className }, facts,
      classes: ontologyClasses?.value ?? ontologyClasses ?? [], report: modelingReport, sourceTables: readSourceSchemaTables(), questions: (workbenchQuestionSummary?.value ?? workbenchQuestionSummary)?.question_rows || [], identityMissing })
    const buildReportSection = {
      type: 'ontology-build-report', title: t('对象建设报告'),
      data: {
        ...facts, refreshReport: context.refreshObjectReport, projectId: projectId?.value ?? projectId, ontologyId: ontologyId?.value ?? ontologyId, objectName: className, objectLabel, attributeCount: attrRows.length, mappedAttributeCount, executableAttributeCount,
        editable: governancePermissions?.value?.canEdit !== false,
        issues: objectIssueRows.map(issue => issue.title || issue.message || issue.detail || issue.issue_kind).filter(Boolean),
        analysis, gapItems: analysis.findings.map(f => f.gap),
        nextActions: analysis.findings.map(f => `[${f.code}] ${f.action}`),
      },
    }
    // 原「身份与来源」区块（主来源表/源键字段/ID 表达式/样本校验）已于 2026-09-17 按用户要求移除：
    // 这些字段在对象弹框与属性列表里都能看到（属性行带 role=身份规则），浮框里重复展示没有意义。
    const capabilitySection = {
      type: 'capability-list',
      title: t('业务能力'),
      objectName: className,
      projectId,
      ontologyId,
      editable: governancePermissions?.value?.canEdit !== false,
      rows: {
        actions: Array.isArray(payload.actions) ? payload.actions : [],
        functions: Array.isArray(payload.functions) ? payload.functions : [],
      },
    }
    const sections = {
      detail: [
        {
          type: 'info',
          title: t('对象定义'),
          items: asItems([
            { label: t('中文名'), value: payload.class_alias || payload.name_zh || node.title || '-' },
            { label: t('英文名'), value: payload.class_name || node.className || '-' },
            { label: t('业务域'), value: payload.domain || payload.domain_name || node.domainKey || '-' },
            // 锁定状态：与左侧资源树的「已锁定 / 随上级锁」同一份判定（`workbenchOntologyLocks.js`）
            { label: t('锁定'), value: ontologyLockSummary(objectLockState) },
            // 身份规则到没到位（对象级）：与属性行的「身份规则」角色互为粗细两层
            { label: t('身份规则'), value: identitySummary, wide: true },
            // 「属性映射 7/7 已接来源字段」这一行已按用户要求删除（2026-10-14）：属性列表逐行已写清来源与映射状态。
            { label: t('说明'), value: payload.description || payload.summary || node.summary || '-', wide: true },
          ]),
        },
        // 「身份与来源」区块已移除（2026-09-17 用户要求：该区块对用户没有意义）；
        // 身份规则仍然在属性列表里按属性呈现（role=身份规则）与治理待办里校验，信息没有丢。
        buildReportSection,
        buildGovernanceIssueSection({ objectKey: className }),
        buildOntologyQuestionSupportSection('object', className, {
          label: payload.class_alias || payload.name_zh || node.title || className,
        }),
        {
          type: 'attribute-list',
          title: t('属性列表'),
          // 不在这里再写一句"N 条属性已锁定"：对象定义里的「锁定」行 + 每行自己的胶囊已经是同一件事，
          // 说三遍就成了噪音（用户口径：一处信息一个权威出口）。
          rows: attrRows,
          objectName: payload.class_name || node.className || '',
          createAction: { key: 'create-attribute', label: t('新增属性') },
          rowActions: [
            { key: 'edit-attribute', label: t('编辑') },
            { key: 'delete-attribute', label: t('删除'), type: 'text' },
          ],
        },
        // 知识资产放在属性列表下方、作为最后一块信息内容（2026-09-17 用户要求）：
        // 它的作用是"这条对象有哪些知识依据"，属于补充说明，不该挡在属性前面。
        buildOntologyKnowledgeEvidenceSection('object', className, {
          label: payload.class_alias || payload.name_zh || node.title || className,
        }),
        {
          type: 'actions',
          title: t('本体操作'),
          actions: [
            { key: 'edit_ontology_object', label: t('编辑对象'), type: 'primary', object: payload },
            { key: 'delete_ontology_object', label: t('删除对象'), type: 'default', danger: true, object: payload },
          ],
        },
      ].filter(Boolean),
      capabilities: [capabilitySection],
    }
    return compactSections(sections[activeTab] || sections.detail)
  }

  function buildOntologyDomainDrawerSections(node = {}, activeTab = 'detail') {
    const payload = node.payload || {}
    const objects = Array.isArray(payload.objects) ? payload.objects : []
    const objectRows = objects.map(cls => ({
      name: cls.class_name || '',
      alias: cls.class_alias || cls.name_zh || cls.class_name || '',
      type: '本体对象',
      ontology: `${cls.attributes?.length || 0} 个属性`,
      role: cls.identity_rule || cls.primary_key_rule ? '已定义身份规则' : '待检查身份规则',
      status: cls.description ? '有业务说明' : '待补说明',
    }))
    const attrCount = objects.reduce((sum, cls) => sum + Number(cls.attributes?.length || 0), 0)
    const relationCount = (ontologyRelationships.value || []).filter(rel => {
      const classNames = new Set(objects.map(cls => cls.class_name))
      return classNames.has(rel.from_class) || classNames.has(rel.to_class)
    }).length
    const sections = {
      detail: [
        {
          type: 'info',
          title: t('业务域定义'),
          items: asItems([
            { label: t('业务域'), value: node.title || payload.name || payload.name_zh || '-' },
            { label: t('域标识'), value: node.domainKey || payload.domain_key || '-' },
            { label: t('说明'), value: payload.description || payload.summary || '用于组织一组业务对象、关系和字段映射口径。' },
          ]),
        },
        {
          type: 'stats',
          title: t('域内建模概览'),
          items: asItems([
            { label: t('对象'), value: String(objects.length) },
            { label: t('属性'), value: String(attrCount) },
            { label: t('相关关系'), value: String(relationCount) },
          ]),
        },
        { type: 'table', title: t('域内对象'), rows: objectRows },
      ],
      mapping: [
        { type: 'table', title: t('域内对象与来源覆盖'), rows: objectRows },
        { type: 'note', title: t('联动图谱'), text: t('选择业务域后，关系视图按业务域过滤；结构视图聚焦该域内对象，便于检查域边界、对象归属和跨域关系。') },
        { type: 'note', title: t('分域原则'), text: t('业务域用于表达稳定业务边界，不应仅按数据库 schema 或表名前缀机械分组；跨域关系要保留清晰端点和业务语义。') },
      ],
    }
    return compactSections(sections[activeTab] || sections.detail)
  }

  function buildOntologyAttributeDrawerSections(node = {}, activeTab = 'detail') {
    const attr = node.payload || {}
    const attrName = node.attributeName || attr.attr_key || attr.name || attr.name_en || node.title
    const attrAlias = attr.alias || attr.name_zh || attr.display_name || node.title || attrName
    const dataType = attr.type || attr.data_type || attr.value_type || 'string'
    const attributeTargetKey = [node.className, attrName].filter(Boolean).join('.')
    const mappings = findAttributeMappings(node.className, attrName)
    const mappingRows = buildAttributeMappingFlowRows(mappings, node, attr)
    const isIdentity = mappingRows.some(row => row.role === '身份规则')
      || Boolean(attr.is_primary_key || attr.primary_key || attr.is_pk)
    const contractForm = hydrateAttributeContractForm(attr)
    const contractSummary = formatAttributeContractSummary(contractForm, dataType)
    const generationSummary = buildAttributeGenerationSummary(attr.generation_spec || {})
    const identityRule = attr.identity_rule || attr.identityRule || node.identityRule || {}
    const identityKeyFields = Array.isArray(identityRule.source_key_fields) ? identityRule.source_key_fields : []
    const identityTable = identityRule.primary_source_table || attr.source_table || ''
    const sourceFieldCount = mappingRows.reduce((sum, row) => (
      sum + (Array.isArray(row.sourceFields) && row.sourceFields.length
        ? row.sourceFields.length
        : (row.sourceLabel && row.sourceLabel !== '未绑定来源字段' ? 1 : 0))
    ), 0)
    const sections = {
      detail: [
        {
          type: 'info',
          title: t('属性定义'),
          items: asItems([
            { label: t('中文名'), value: attrAlias || '-' },
            { label: t('英文名'), value: attrName || '-' },
            { label: t('所属对象'), value: node.classAlias || node.className || '-' },
            { label: t('数据类型'), value: dataType || '-' },
            { label: t('角色'), value: isIdentity ? '身份规则' : '业务属性' },
            { label: t('是否必填'), value: attr.required === true || attr.nullable === false ? '是' : '否' },
            { label: t('启用状态'), value: attr.enabled === false || attr.enable === false ? '停用（不进入发布产物）' : '启用' },
            { label: t('映射状态'), value: formatAttributeMappingStatus(attr.mapping_status) },
            { label: t('业务说明'), value: attr.description || '未填写业务说明。', wide: true },
          ]),
        },
        buildGovernanceIssueSection({ objectKey: node.className || '', attributeKey: attrName || '' }),
        {
          type: 'info',
          title: t('约束与生成'),
          items: asItems([
            {
              label: t('合法性约束'),
              value: contractSummary || '未设置额外约束，仅按类型与空值规则校验。',
              wide: true,
            },
            { label: t('样例生成'), value: generationSummary, wide: true },
            ...(isIdentity ? [
              { label: t('身份规则'), value: formatIdentityStrategyLabel(identityRule) },
              { label: t('主来源表'), value: identityTable || '-' },
              { label: t('源键字段'), value: identityKeyFields.join('、') || '-' },
              ...(String(identityRule.id_expression || '').trim()
                ? [{ label: t('ID 表达式'), value: String(identityRule.id_expression).trim() }]
                : []),
            ] : []),
          ]),
        },
        {
          type: 'mapping-flow',
          title: t('字段映射明细'),
          rows: mappingRows,
          objectName: node.classAlias || node.className || t('本体对象'),
          rowActions: [
          ],
        },
        {
          type: 'stats',
          title: t('来源覆盖概览'),
          items: asItems([
            { label: t('来源字段数'), value: String(sourceFieldCount) },
            { label: t('映射方式'), value: uniqueNonEmptyStrings(mappingRows.map(row => row.operationLabel)).join('、') || '待补映射' },
            { label: t('规则状态'), value: uniqueNonEmptyStrings(mappingRows.map(row => row.ruleStatus)).join('、') || '规则缺失' },
          ]),
        },
        buildOntologyKnowledgeEvidenceSection('attribute', attributeTargetKey, {
          label: t('{0}.{1}', [node.classAlias || node.className || t('本体对象'), attrAlias || attrName]),
        }),
        buildOntologyQuestionSupportSection('attribute', attributeTargetKey, {
          label: t('{0}.{1}', [node.classAlias || node.className || t('本体对象'), attrAlias || attrName]),
        }),
        {
          type: 'actions',
          title: t('本体操作'),
          actions: [
            { key: 'edit_ontology_attribute', label: t('编辑属性'), type: 'primary', attribute: attr, className: node.className },
            { key: 'delete_ontology_attribute', label: t('删除属性'), type: 'default', danger: true, attribute: attr, className: node.className },
          ],
        },
      ].filter(Boolean),
    }
    return compactSections(sections[activeTab] || sections.detail)
  }

  function buildOntologyRelationGroupDrawerSections(node = {}, activeTab = 'detail') {
    const payload = node.payload || {}
    const relations = Array.isArray(payload.relations) ? payload.relations : (ontologyRelationships.value || [])
    const rows = relations.map(rel => ({
      name: `${rel.from_class || '-'} -> ${rel.to_class || '-'}`,
      alias: rel.relationship_key || rel.relation_key || buildRelationKey(rel),
      type: rel.edge_alias || rel.predicate_zh || rel.edge_name || rel.predicate_en || rel.name || node.title || '-',
      ontology: uniqueNonEmptyStrings([rel.source_table, rel.table_name, ...(rel.source_tables || [])]).join('、') || '-',
      status: rel.from_class && rel.to_class ? '两端齐全' : '两端待补',
    }))
    const endpointObjects = uniqueNonEmptyStrings(relations.flatMap(rel => [rel.from_class, rel.to_class]))
    return [
      {
        type: 'info',
        title: t('关系分组'),
        items: asItems([
          { label: t('业务关系'), value: node.title || payload.relationGroupName || t('当前本体关系') },
          { label: t('关系数量'), value: String(relations.length) },
          { label: t('涉及对象'), value: endpointObjects.join('、') || '-', wide: true },
        ]),
      },
      { type: 'table', title: t('关系清单'), rows, className: 'relation-group-table' },
    ]
  }

  function buildOntologyRelationDrawerSections(node = {}, activeTab = 'detail') {
    const rel = node.payload || {}
    const sourceClass = rel.from_class || rel.source_class || rel.source || ''
    const targetClass = rel.to_class || rel.target_class || rel.target || ''
    const predicateZh = rel.edge_alias || rel.predicate_zh || rel.name_zh || node.summary || t('关联')
    const relationKey = rel.relationship_key || rel.relation_key || buildRelationKey(rel) || '-'
    const relationDescription = rel.description || `${formatObjectLabel(sourceClass)} ${predicateZh} ${formatObjectLabel(targetClass)}。`
    const objectMode = isObjectRelationship(rel.relationship_definition)
    const materialization = buildRelationMaterialization(rel)
    const joinExpectations = objectMode ? [] : buildRelationJoinExpectations(rel)
    const classes = ontologyClasses?.value || ontologyClasses || []
    const sourceAttributes = relationshipAttributeOptions(classes, sourceClass)
    const targetAttributes = relationshipAttributeOptions(classes, targetClass)
    const businessConditions = (rel.relationship_definition?.match?.conditions || []).map(condition => {
      const source = sourceAttributes.find(item => item.value === condition.source_attribute)?.label || condition.source_attribute
      const target = targetAttributes.find(item => item.value === condition.target_attribute)?.label || condition.target_attribute
      return `${source || '未选属性'} = ${target || '未选属性'}`
    }).join(' 且 ')
    const definitionSections = objectMode ? [{ type: 'info', title: t('对象关系定义与验证'), items: asItems([
      { label: t('业务属性条件'), value: businessConditions || t('尚未配置'), wide: true },
      { label: t('生成意图'), value: materialization.modeLabel, wide: true },
      { label: t('验证状态'), value: materialization.statusLabel, wide: true },
      { label: t('依赖'), value: relationshipDependencies(rel).map(relationshipDependencyLabel).join('；') || t('暂无依赖检查结果'), wide: true },
      { label: t('验证证据'), value: relationValidationEvidence(rel)
        ? [relationValidationEvidence(rel).message || relationValidationEvidence(rel).summary || t('已记录验证证据'), relationValidationEvidence(rel).checked_at || relationValidationEvidence(rel).validated_at || ''].filter(Boolean).join(' · ')
        : t('尚无验证证据'), wide: true },
    ]) }] : []
    // 2026-10-10（用户）：详情浮框改成**把编辑弹框的内容结构化呈现**，并去掉冗余：
    //  - 保留：两端对象 + 关系名、关系描述、关联字段（连接条件）、基数、语义强度、关系数据来源（模式+状态）、样本试连结论
    //  - 去掉：来源表清单（与两端对象重复）、长句「按…连接两端数据；起点…终点…」（技术口径）、技术标识/英文标识、
    //          样本试连里的逐条连接条件与键样本（弹框那边同样收掉了）
    return [
      {
        type: 'relation-summary',
        title: t('关系说明'),
        predicate: predicateZh,
        source: formatObjectLabel(sourceClass),
        target: formatObjectLabel(targetClass),
        description: relationDescription,
        joinCondition: objectMode ? '' : formatRelationJoinCondition(rel),
        cardinality: cardinalityLabel(rel.cardinality),
        semanticStrength: relationSemanticStrengthLabel(rel.semantic_strength),
        materialization,
        joinExpectations,
        relationFetchHint: objectMode ? '' : formatRelationFetchHint(rel),
        junction: explicitJunctionBinding(rel),
        hasDriver: Boolean(materialization?.hasDriver),
      },
      ...definitionSections,
      // 2026-10-10（用户）：编辑/删除关系按统一规范放到浮框**底部**（与数据来源、本体对象详情一致）：
      // 挂成 type='actions' 段，宿主 WorkbenchResourceDetailPanel 会自动把它收进固定底部动作条。
      {
        type: 'actions',
        title: t('关系操作'),
        actions: [
          { key: 'edit_ontology_relation', label: t('编辑关系'), type: 'primary', relation: rel },
          { key: 'delete_ontology_relation', label: t('删除关系'), type: 'default', danger: true, relation: rel },
        ],
      },
      buildGovernanceIssueSection({ relationKey }),
      buildOntologyKnowledgeEvidenceSection('relationship', relationKey, {
        label: `${formatObjectLabel(sourceClass)} ${predicateZh} ${formatObjectLabel(targetClass)}`,
      }),
      buildOntologyQuestionSupportSection('relation', relationKey, {
        label: `${formatObjectLabel(sourceClass)} ${predicateZh} ${formatObjectLabel(targetClass)}`,
      }),
    ]
  }

  function buildCoverageDrawerSections() {
    return [
      {
        type: 'field-coverage',
        title: t('字段覆盖'),
        summary: workbenchCoverageSummary?.value || workbenchCoverageSummary || {},
      },
    ]
  }

  function buildQualityRiskRows() {
    const summary = workbenchQualitySummary?.value || workbenchQualitySummary || {}
    const issues = Array.isArray(summary.quality_issues) ? summary.quality_issues : []
    return issues
      .map((issue, index) => ({
        key: issue.id || issue.key || `quality-risk-${index}`,
        category: issue.category || issue.dimension || t('质量风险'),
        name: issue.title || issue.name || issue.issue || issue.message || t('未命名风险'),
        suggestion: issue.suggestion || issue.action || issue.description || t('请进入相关资源详情或 AI 工作台处理。'),
        severity: issue.severity || issue.level || issue.status || 'warning',
        target: issue.target || issue.source || issue.resource || '',
      }))
      .filter(row => row.name)
      .slice(0, 12)
  }

  function buildGenericDrawerSections(node = {}, activeTab = 'detail') {
    const name = node.title || t('当前对象')
    const kind = node.kind || t('资源')
    const sections = {
      detail: [
        { type: 'note', title: t('基础信息'), text: t('{0}：{1}。{2}', [kind, name, node.summary || t('暂无摘要')]) },
      ],
      coverage: buildCoverageDrawerSections(),
      versions: buildVersionDrawerSections(),
    }
    return compactSections(sections[activeTab] || sections.detail)
  }

  function buildModelingDecisionTraceSections(trace = {}) {
    if (!trace || trace.available !== true) {
      return [{
        type: 'info',
        title: t('建模决策留痕'),
        description: t('完整建模或大规模增量建模时，AI 会在写入前保存候选采纳/拒绝决策。'),
        items: [
          { label: t('状态'), value: t('暂无决策留痕') },
          { label: t('说明'), value: t('当前草稿还没有新的建模决策记录。完成一次建模分析后，可以在这里查看采用或放弃各个对象的依据。') },
        ],
      }]
    }
    const sections = [
      {
        type: 'stats',
        title: t('决策概览'),
        items: [
          { label: t('候选决策'), value: String(trace.decision_count || 0) },
          { label: t('孤立对象闭环'), value: String(trace.isolated_object_count || 0) },
          { label: t('枚举归并'), value: String(trace.enum_merge_count || 0) },
          { label: t('业务取舍阻断项'), value: String(trace.blocker_count || 0) },
        ],
      },
    ]
    if (trace.summary) {
      sections.push({
        type: 'info',
        title: t('留痕摘要'),
        items: [{ label: t('摘要'), value: trace.summary }],
      })
    }
    if (Array.isArray(trace.decision_items) && trace.decision_items.length) {
      sections.push({
        type: 'table',
        title: t('候选采纳与拒绝决策'),
        summary: t('{0} 条决策', [trace.decision_items.length]),
        rows: trace.decision_items.map((item, index) => ({
          name: `${item.candidate_type || '候选'} · ${item.candidate || '-'}`,
          alias: item.reason || '-',
          type: item.decision || '-',
          status: index + 1,
          description: [item.target ? t('目标：{0}', [item.target]) : '', item.evidence ? t('依据：{0}', [item.evidence]) : ''].filter(Boolean).join('；'),
        })),
        columns: [
          { key: 'name', label: t('候选'), width: '24%' },
          { key: 'type', label: t('决策'), width: '14%' },
          { key: 'alias', label: t('理由'), width: '31%' },
          { key: 'description', label: t('目标与依据'), width: '31%' },
        ],
      })
    }
    if (Array.isArray(trace.isolated_objects) && trace.isolated_objects.length) {
      sections.push({
        type: 'table',
        title: t('孤立对象闭环'),
        summary: t('{0} 个对象', [trace.isolated_objects.length]),
        rows: trace.isolated_objects.map(item => ({
          name: item.entity_key || '-',
          alias: item.reason || '-',
          type: item.closure_decision || '-',
          status: item.closure_target || '-',
          description: item.basis ? t('独立依据：{0}', [item.basis]) : '',
        })),
        columns: [
          { key: 'name', label: t('对象'), width: '22%' },
          { key: 'type', label: t('闭环决策'), width: '18%' },
          { key: 'status', label: t('目标'), width: '20%' },
          { key: 'alias', label: t('理由'), width: '40%' },
        ],
      })
    }
    if (Array.isArray(trace.enum_merge_decisions) && trace.enum_merge_decisions.length) {
      sections.push({
        type: 'table',
        title: t('枚举与码表归并'),
        summary: t('{0} 项归并决策', [trace.enum_merge_decisions.length]),
        rows: trace.enum_merge_decisions.map(item => ({
          name: item.source || '-',
          alias: item.reason || '-',
          type: item.decision || '-',
          status: item.target || '-',
        })),
        columns: [
          { key: 'name', label: t('来源字段'), width: '30%' },
          { key: 'type', label: t('决策'), width: '22%' },
          { key: 'status', label: t('归并目标'), width: '28%' },
          { key: 'alias', label: t('理由'), width: '20%' },
        ],
      })
    }
    if (Array.isArray(trace.commit_blockers) && trace.commit_blockers.length) {
      sections.push({
        type: 'table',
        title: t('业务取舍阻断项'),
        summary: t('{0} 项需要用户取舍', [trace.commit_blockers.length]),
        rows: trace.commit_blockers.map(item => ({
          name: item.blocker || '-',
          alias: item.reason || '-',
          type: '待取舍',
          status: item.options || '-',
        })),
        columns: [
          { key: 'name', label: t('事项'), width: '30%' },
          { key: 'alias', label: t('业务影响'), width: '40%' },
          { key: 'status', label: t('可选处理方式'), width: '30%' },
        ],
      })
    }
    return sections
  }

  return {
    buildDrawerSections,
    buildGenericDrawerSections,
    buildCoverageDrawerSections,
    buildQualityRiskRows,
    buildVersionDrawerSections,
    buildWorkingCopyDrawerSections,
    buildModelingDecisionTraceSections,
    findAttributeMappings,
  }
}
