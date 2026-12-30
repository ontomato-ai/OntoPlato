import { evidenceInventory, relationshipReadiness } from './modelingHealthFacts.js'
import { t } from '@/i18n'
function numericValue(...values) {
  for (const value of values) {
    if (value === null || value === undefined || value === '') continue
    const num = Number(value)
    if (Number.isFinite(num)) return num
  }
  return 0
}

function textValue(...values) {
  return values.find(value => value !== null && value !== undefined && String(value).trim()) || ''
}

function normalizeReportList(value) {
  if (!value) return []
  if (Array.isArray(value)) return value
  if (typeof value === 'string') return value.trim() ? [value.trim()] : []
  if (typeof value === 'object') return Object.values(value).flatMap(item => normalizeReportList(item))
  return []
}

function readableTokens(value) {
  if (value === null || value === undefined || value === '') return []
  if (Array.isArray(value)) return value.flatMap(readableTokens)
  if (typeof value === 'object') {
    return Object.entries(value).flatMap(([key, item]) => {
      if (item === null || item === undefined || item === '') return []
      if (typeof item === 'string' || typeof item === 'number' || typeof item === 'boolean') {
        return [`${key}: ${item}`]
      }
      return readableTokens(item)
    })
  }
  const raw = String(value).trim()
  if (!raw) return []
  if ((raw.startsWith('[') && raw.endsWith(']')) || (raw.startsWith('{') && raw.endsWith('}'))) {
    try {
      return readableTokens(JSON.parse(raw))
    } catch {
      // Fall through to lightweight cleanup below.
    }
  }
  return raw
    .replace(/^\[|\]$/g, '')
    .split(/"\s*,\s*"|'\s*,\s*'|,\s*(?=(?:[^"]*"[^"]*")*[^"]*$)/)
    .map(item => item.replace(/^["'\s]+|["'\s]+$/g, '').trim())
    .filter(Boolean)
}

function cleanupDecisionToken(token) {
  const text = String(token || '').trim()
  if (!text) return ''
  return text
    .replace(/^归属对象数[:：]\s*/, '')
    .replace(/^对象[:：]\s*/, '')
    .replace(/^业务对象[:：]\s*/, '')
    .trim()
}

function buildDecisionDetail(value, fallback = t('已记录业务域归属与建模边界。')) {
  const tokens = readableTokens(value).map(cleanupDecisionToken).filter(Boolean)
  if (!tokens.length) return fallback
  const countToken = tokens.find(item => /^\d+$/.test(item))
  const objectTokens = tokens.filter(item => !/^\d+$/.test(item) && !/[{}[\]]/.test(item)).slice(0, 8)
  if (objectTokens.length) {
    const prefix = countToken ? t('包含 {0} 个业务对象', [countToken]) : t('包含 {0} 个业务对象', [objectTokens.length])
    const suffix = tokens.length > objectTokens.length + (countToken ? 1 : 0) ? t('等') : ''
    return `${prefix}：${objectTokens.join('、')}${suffix}。`
  }
  return tokens.join('；')
}

function buildRiskParts(item) {
  const text = typeof item === 'string'
    ? item
    : textValue(item?.text, item?.message, item?.description, item?.detail, item?.issue)
  const cleanText = String(text || '').replace(/\s+/g, ' ').trim()
  if (!cleanText) return null
  const title = typeof item === 'object'
    ? textValue(item.title, item.name, item.issue)
    : ''
  const suggestion = typeof item === 'object'
    ? textValue(item.suggestion, item.action, item.recommendation)
    : ''
  const [head, ...rest] = cleanText.split(/[:：]/)
  const derivedTitle = title || (rest.length && head.length <= 24 ? head : cleanText.slice(0, 30))
  const detail = title || rest.length ? rest.join('：').trim() || cleanText : cleanText
  return {
    title: derivedTitle,
    detail,
    suggestion: suggestion || inferRiskSuggestion(cleanText),
  }
}

function inferRiskSuggestion(text) {
  if (/字段|映射|覆盖/.test(text)) return t('进入字段覆盖或属性详情，补齐关键字段映射并重新检查。')
  if (/业务问题|问数|可答/.test(text)) return t('补充业务问题样本，重新执行问题可回答性验证。')
  if (/关系|孤立|外键|关联/.test(text)) return t('复核对象之间的业务关系，必要时补充关系两端和身份规则。')
  if (/数据质量|时效|缺失|为空|null/i.test(text)) return t('回到数据来源或质量检查结果，确认是否需要标准化映射规则或字段说明。')
  return t('请结合当前模型和源数据依据复核，确认是否需要调整本体或映射规则。')
}

function normalizeRiskItem(item) {
  if (!item) return null
  const parts = buildRiskParts(item)
  if (!parts) return null
  return {
    key: typeof item === 'object' ? textValue(item.key, item.id) : '',
    level: typeof item === 'object' ? item.level || item.severity || item.tone || 'warn' : 'warn',
    category: typeof item === 'object' ? textValue(item.category, item.dimension, item.issue_category) : '',
    target: typeof item === 'object' ? textValue(item.target, item.resource, item.scope, item.target_key) : '',
    text: parts.detail,
    title: parts.title,
    detail: parts.detail,
    suggestion: parts.suggestion,
    context: typeof item === 'object'
      ? normalizeReportList(item.context || item.context_lines || item.evidence).map(value => String(value || '').trim()).filter(Boolean)
      : [],
    source: typeof item === 'object' ? item.source || '' : '',
    status: typeof item === 'object' ? item.status || '' : '',
  }
}

function normalizeWorkbenchQualityRisk(item) {
  if (!item) return null
  const title = textValue(item.title, item.name, item.issue, item.message, item.description)
  if (!title) return null
  const category = textValue(item.category, item.dimension, t('质量风险'))
  const target = textValue(item.target, item.source, item.resource)
  const suggestion = textValue(item.suggestion, item.action, item.recommendation)
  const detail = textValue(item.detail, item.description, item.message)
  return {
    key: textValue(item.key, item.id),
    level: item.severity || item.level || item.status || 'warn',
    category,
    title,
    target,
    detail,
    text: detail || title,
    context: normalizeReportList(item.context || item.context_lines || item.evidence)
      .map(value => String(value || '').trim())
      .filter(Boolean),
    suggestion,
    source: item.source || '',
    status: item.status || '',
  }
}

function normalizeIndustryKnowledgeTrace(trace = {}) {
  const packs = normalizeReportList(trace.packs || trace.pack_refs || trace.packRefs)
  const adoptedAssets = normalizeReportList(trace.adopted_assets || trace.adoptedAssets || trace.assets)
  const gateFindings = normalizeReportList(trace.gate_findings || trace.gateFindings || trace.industry_only_findings || trace.industryOnlyFindings)
  const packItems = packs.map((pack, index) => {
    if (typeof pack === 'string') {
      return { title: pack, detail: t('已作为本项目建模前的行业候选参考。') }
    }
    const title = textValue(pack.name, pack.pack_name, pack.title, t('行业知识素材包 {0}', [index + 1]))
    const version = textValue(pack.version, pack.pack_version)
    const industry = textValue(pack.industry_id, pack.industry, pack.domain)
    return {
      title,
      detail: [version ? t('版本 {0}', [version]) : '', industry ? t('行业 {0}', [industry]) : '', t('仅作为候选参考')].filter(Boolean).join('，'),
    }
  })
  const assetItems = adoptedAssets.map((asset, index) => {
    if (typeof asset === 'string') {
      return { title: asset, detail: t('已采纳为项目知识资产。') }
    }
    const title = textValue(asset.title, asset.name, asset.canonical_name, t('行业素材 {0}', [index + 1]))
    const type = textValue(asset.asset_type_label, asset.assetTypeLabel, asset.asset_type, asset.assetType, asset.project_knowledge_type)
    const packName = textValue(asset.pack_name, asset.packName)
    const knowledgeRef = textValue(asset.project_knowledge_id, asset.knowledge_id)
    return {
      title,
      detail: [type ? t('类型 {0}', [type]) : '', packName ? t('来源 {0}', [packName]) : '', knowledgeRef ? t('项目知识资产 {0}', [knowledgeRef]) : t('已采纳')].filter(Boolean).join('，'),
    }
  })
  const findings = gateFindings.map((finding, index) => {
    if (typeof finding === 'string') {
      return {
        level: 'warn',
        text: finding,
        title: t('行业素材依据门禁 {0}', [index + 1]),
        detail: finding,
        suggestion: t('请补充项目文档、业务问题、数据来源 Schema 或样本依据后再采纳。'),
      }
    }
    const target = textValue(finding.target, finding.name, finding.title, t('行业素材候选 {0}', [index + 1]))
    const issue = textValue(finding.issue, finding.detail, finding.reason, finding.description, t('仅来自行业知识素材包，缺少项目依据支撑。'))
    const suggestion = textValue(finding.suggestion, finding.action, finding.recommendation, t('补充项目依据后再写入正式本体，或暂不采纳该候选。'))
    return {
      level: finding.level || finding.severity || 'warn',
      text: `${target}：${issue}`,
      title: target,
      detail: issue,
      suggestion,
    }
  })
  return {
    packs: packItems,
    adoptedAssets: assetItems,
    gateFindings: findings,
    adoptedCount: assetItems.length,
  }
}

function normalizeDecisionItem(item, index) {
  if (!item) return null
  if (typeof item === 'string') return { title: t('业务分组 {0}', [index + 1]), detail: buildDecisionDetail(item, item) }
  const title = textValue(item.title, item.name, item.domain, item.domain_name, item.label, t('决策 {0}', [index + 1]))
  const detail = textValue(item.detail, item.reason, item.decision, item.description, item.summary, item.evidence)
  return { title, detail: buildDecisionDetail(detail, t('已记录业务域归属与建模边界。')) }
}

function isTechnicalCodeText(value) {
  const text = String(value || '').trim()
  if (!text) return false
  return /^[a-z][a-z0-9_:-]*$/i.test(text) && /[_:-]/.test(text)
}

function readableReportTitle({ actionLabel, modelingFocus, reportTitle, hasBackendReport }) {
  const title = textValue(actionLabel, reportTitle)
  if (title && !isTechnicalCodeText(title)) return String(title).trim()
  const focus = String(modelingFocus || '').trim()
  const focusLabels = {
    full_modeling: t('完整建模报告'),
    full_modeling_report: t('完整建模报告'),
    model_ontology: t('本体建模报告'),
    object_modeling: t('对象建模报告'),
    domain_modeling: t('业务域建模报告'),
    relationship_modeling: t('关系建模报告'),
    field_mapping: t('字段映射报告'),
    mapping_rule_generation: t('映射规则报告'),
    incremental_modeling: t('增量建模报告'),
  }
  if (focusLabels[focus]) return focusLabels[focus]
  if (focus && !isTechnicalCodeText(focus)) return focus
  return hasBackendReport ? t('本体模型健康档案') : t('本体模型实时概览')
}

function countSourceTables(sourceEvidence, sourceTables) {
  const selected = Array.isArray(sourceEvidence.selected_tables) ? sourceEvidence.selected_tables : []
  const reported = numericValue(sourceEvidence.source_count)
  if (reported > 0) return reported
  if (selected.length > 0) return selected.length
  return numericValue(sourceTables)
}

function formatTableList(tables, fallbackCount = 0) {
  const list = Array.isArray(tables) ? tables.filter(Boolean) : []
  if (!list.length) return fallbackCount ? t('{0} 张表', [fallbackCount]) : t('未记录')
  const shown = list.slice(0, 6).join('、')
  return list.length > 6 ? t('{0} 等 {1} 张表', [shown, list.length]) : shown
}

function normalizeName(item, ...keys) {
  if (typeof item === 'string') return item
  return textValue(...keys.map(key => item?.[key]), item?.name, item?.label, item?.title)
}

function buildIdentityHealthItems(identityAnalysis = {}) {
  const resolved = numericValue(identityAnalysis.resolved_count, identityAnalysis.resolved, identityAnalysis.confirmed_count)
  const composite = numericValue(identityAnalysis.composite_count, identityAnalysis.composite_identity_count)
  const unresolved = numericValue(identityAnalysis.unresolved_count, identityAnalysis.missing_count, identityAnalysis.pending_count)
  const items = []
  if (resolved || composite || unresolved) {
    items.push(t('{0} 个对象身份已解析。', [resolved]))
    if (composite) items.push(t('{0} 个对象使用联合字段或复合规则生成身份。', [composite]))
    if (unresolved) items.push(t('{0} 个对象身份规则仍需复核。', [unresolved]))
  }
  if (Array.isArray(identityAnalysis.unresolved_objects) && identityAnalysis.unresolved_objects.length) {
    items.push(t('待复核对象：{0}。', [identityAnalysis.unresolved_objects.slice(0, 6).map(item => normalizeName(item, 'object_name', 'class_name')).filter(Boolean).join('、')]))
  }
  if (!items.length) items.push(t('报告未记录逐对象身份解析结果；请以对象身份规则面板为准。'))
  return items
}

function buildObjectTransformItems(objectDecisions = [], ontologyClasses = []) {
  const items = []
  const decisions = Array.isArray(objectDecisions) ? objectDecisions : []
  const mergeItems = decisions.filter(item => Array.isArray(item?.source_tables) && item.source_tables.length > 1)
  const sourceToObjects = new Map()
  ontologyClasses.forEach(cls => {
    const source = textValue(cls.source_table, cls.table_name, cls.sourceTable)
    const objectName = normalizeName(cls, 'display_name', 'class_name')
    if (!source || !objectName) return
    if (!sourceToObjects.has(source)) sourceToObjects.set(source, [])
    sourceToObjects.get(source).push(objectName)
  })
  const splitItems = [...sourceToObjects.entries()].filter(([, names]) => new Set(names).size > 1)
  mergeItems.slice(0, 4).forEach((item, index) => {
    const objectName = normalizeName(item, 'object_name', 'class_name', 'target_object') || t('对象 {0}', [index + 1])
    const sourceText = item.source_tables.join('、')
    const reason = textValue(item.reason, item.detail, item.decision, item.description)
    const mergeReasonSuffix = reason ? `：${reason}` : '。'
    items.push(t('{0} 由 {1} 合并建模{2}', [objectName, sourceText, mergeReasonSuffix]))
  })
  splitItems.slice(0, 4).forEach(([source, names]) => {
    items.push(t('{0} 拆分为 {1} 等对象。', [source, Array.from(new Set(names)).join('、')]))
  })
  if (!items.length) items.push(t('本次建模未记录表合并或表拆分决策。'))
  return items
}

function buildEmbeddedAttributeSignal(ontologyAttributes = [], sourceSchemaTables = []) {
  const candidatePattern = /status|state|type|category|kind|enum|flag|状态|类型|类别|枚举|标志/i
  const attributeHits = ontologyAttributes.filter(attr => candidatePattern.test([
    attr.name,
    attr.display_name,
    attr.attribute_name,
    attr.property_name,
    attr.semantic_type,
    attr.data_type,
  ].filter(Boolean).join(' '))).length
  const sourceHits = sourceSchemaTables.flatMap(table => Array.isArray(table.fields) ? table.fields : [])
    .filter(field => candidatePattern.test([field.name, field.display_name, field.comment, field.type].filter(Boolean).join(' '))).length
  const count = Math.max(attributeHits, sourceHits)
  return count ? t('识别到 {0} 个状态、类型或枚举信号，优先作为对象属性承载。', [count]) : t('未识别到明确的状态、类型或枚举信号。')
}

function buildRelationshipHealthItems({
  relationshipAnalysis = {},
  relationshipCount,
  classCount,
  isolatedObjectCount,
  sourceAnalysis = {},
}) {
  const avg = textValue(
    relationshipAnalysis.average_relations_per_class,
    relationshipAnalysis.average_relationships_per_class,
    classCount ? (relationshipCount / classCount).toFixed(2) : '',
  )
  const density = textValue(relationshipAnalysis.graph_density, relationshipAnalysis.density)
  const isolatedNames = Array.isArray(relationshipAnalysis.isolated_objects)
    ? relationshipAnalysis.isolated_objects.map(item => normalizeName(item, 'object_name', 'class_name')).filter(Boolean)
    : []
  const explicitCount = numericValue(relationshipAnalysis.generated_by_explicit_fk_count, relationshipAnalysis.explicit_fk_count)
  const nameMatchCount = numericValue(relationshipAnalysis.generated_by_name_match_count, relationshipAnalysis.name_match_count)
  const items = []
  const densitySuffix = density ? t('，图谱密度 {0}', [density]) : ''
  items.push(t('识别 {0} 条对象关系，每个对象平均 {1} 条关系{2}。', [relationshipCount, avg || t('未记录'), densitySuffix]))
  if (isolatedObjectCount || isolatedNames.length) {
    items.push(t('{0} 个对象还没有完整的业务关系{1}。', [isolatedObjectCount || isolatedNames.length, isolatedNames.length ? `：${isolatedNames.slice(0, 6).join('、')}` : '']))
  } else {
    items.push(t('未发现明显孤立对象。'))
  }
  if (explicitCount || nameMatchCount) {
    items.push(t('关系来源：显式外键 {0} 条，名称或值匹配 {1} 条。', [explicitCount, nameMatchCount]))
  }
  if (sourceAnalysis.relationship_candidate_field_count) {
    items.push(t('源结构中发现 {0} 个疑似关联字段，跨表值匹配 {1} 个。', [sourceAnalysis.relationship_candidate_field_count, sourceAnalysis.cross_table_value_match_count || 0]))
  }
  return items
}

function normalizePrincipleRows(principleResults = []) {
  return principleResults.map((item, index) => ({
    title: item.principle || item.name || item.title || t('原则 {0}', [index + 1]),
    detail: item.detail || item.issue || item.description || t('报告未提供检查说明'),
    explanation: item.explanation || item.reason || '',
    suggestion: item.suggestion || item.recommendation || '',
    evidence: item.evidence || item.source || item.source_ref || '',
    scored: item.scored !== false,
    status: item.status,
    passed: typeof item.passed === 'boolean' ? item.passed : null,
  }))
}

function normalizeComplianceScore(value, fallbackPassed = 0, fallbackTotal = 0) {
  if (fallbackTotal > 0) return Math.round((fallbackPassed / fallbackTotal) * 100)
  const direct = numericValue(value)
  if (direct > 0) return direct > 1 ? Math.round(direct) : Math.round(direct * 100)
  return 0
}

function complianceTone(score, failedCount = 0, unknown = false) {
  if (unknown) return 'unknown'
  if (score >= 90 && failedCount === 0) return 'good'
  if (score >= 75) return 'warn'
  return 'risk'
}

function clampScore(value) {
  const num = Number(value)
  if (!Number.isFinite(num)) return 0
  return Math.max(0, Math.min(100, Math.round(num)))
}

function buildComplianceIssue({ title, detail, explanation, suggestion, level = 'warn' }) {
  return {
    title,
    detail,
    explanation,
    suggestion,
    level,
  }
}

function buildPrincipleComplianceGroups({
  principleResults = [],
  principlePassed = 0,
  principleTotal = 0,
  principleScore = 0,
  principleScoredTotal = 0,
  principleAdvisory = 0,
  domainDecisions = [],
  relationshipAnalysis = {},
  relationshipCount = 0,
  classCount = 0,
  isolatedObjectCount = 0,
  qualityDossier = {},
  industryTrace = {},
}) {
  const normalizedPrinciples = normalizePrincipleRows(principleResults)
  const failedPrinciples = normalizedPrinciples.filter(item => item?.passed === false)
  const ontologyScore = normalizeComplianceScore(principleScore, principlePassed, principleScoredTotal)
  const ontologyGroup = {
    key: 'ontology_principles',
    title: t('本体建模原则'),
    method: '以业务对象为中心，结合源结构、知识依据、身份规则和字段覆盖来决定对象与属性边界。',
    score: principleScoredTotal ? ontologyScore : null,
    statusText: principleScoredTotal
      ? t('{0}/{1} 项自动判定通过 · {2} 项建议复核', [principlePassed, principleScoredTotal, principleAdvisory])
      : t('未评估'),
    tone: complianceTone(ontologyScore, failedPrinciples.length, !principleScoredTotal),
    summary: principleTotal
      ? t('共检查 {0} 条原则，其中 {1} 项有自动阻断判据，{2} 项作为治理建议。', [principleTotal, principleScoredTotal, principleAdvisory])
      : t('当前报告未返回逐条本体原则校验结果。'),
    issues: [],
  }
  failedPrinciples.slice(0, 4).forEach((item, index) => {
    ontologyGroup.issues.push(buildComplianceIssue({
      title: item.title || t('本体原则 {0}', [index + 1]),
      detail: item.detail || t('该原则未通过。'),
      explanation: item.explanation || item.detail || t('说明当前对象、属性、身份或字段覆盖与建模原则存在偏差。'),
      suggestion: item.suggestion || t('请基于真实源字段和业务语义调整对象边界、属性归属或字段映射。'),
      level: 'warn',
      group: ontologyGroup,
    }))
  })
  if (!ontologyGroup.issues.length && principleScoredTotal && ontologyScore < 75) {
    ontologyGroup.issues.push(buildComplianceIssue({
      title: t('本体原则遵从度偏低'),
      detail: t('{0}/{1} 条原则通过，整体遵从度 {2}%。', [principlePassed, principleScoredTotal, ontologyScore]),
      explanation: t('报告返回了原则总分，但没有提供逐条失败明细。低分通常意味着对象边界、属性归属、身份规则、字段覆盖或业务问题支撑中至少一类存在缺口。'),
      suggestion: t('请重新运行模型健康检查并让 AI 基于真实源字段、业务知识和业务问题补齐对象边界、属性归属、身份规则和字段映射缺口。'),
      level: 'warn',
      group: ontologyGroup,
    }))
  }
  if (!ontologyGroup.issues.length && !principleTotal) {
    ontologyGroup.issues.push(buildComplianceIssue({
      title: t('原则校验未运行'),
      detail: t('缺少逐条本体建模原则检查结果。'),
      explanation: t('没有可追溯的原则校验结果时，用户无法判断对象划分、属性归并和身份规则是否稳定。'),
      suggestion: t('请重新生成建模报告或运行模型健康检查，补齐原则校验结果。'),
      level: 'info',
      group: ontologyGroup,
    }))
  }
  normalizeReportList(industryTrace.gateFindings).slice(0, 4).forEach((finding) => {
    ontologyGroup.issues.push(buildComplianceIssue({
      title: textValue(finding.title, t('行业素材依据不足')),
      detail: textValue(finding.detail, finding.text, t('仅来自行业知识素材包，缺少项目依据支撑。')),
      explanation: t('行业知识素材包是候选参考，不是本项目事实；正式对象、关系或规则不能只靠行业素材支撑。'),
      suggestion: textValue(finding.suggestion, t('请补充项目文档、业务问题、数据来源 Schema 或样本依据后再采纳。')),
      level: finding.level || 'warn',
      group: ontologyGroup,
    }))
  })

  const domainWithEvidence = domainDecisions.filter(item => item?.detail && !/暂无|未记录/.test(String(item.detail)))
  const domainScore = domainDecisions.length ? Math.round((domainWithEvidence.length / domainDecisions.length) * 100) : 0
  const domainGroup = {
    key: 'domain_principles',
    title: t('业务分域原则'),
    method: '业务域按稳定业务边界组织对象，不按数据库 schema、表名前缀或技术归属机械分组。',
    score: null,
    statusText: domainDecisions.length ? t('{0}/{1} 个分域有依据', [domainWithEvidence.length, domainDecisions.length]) : t('未评估'),
    tone: complianceTone(domainScore, domainDecisions.length - domainWithEvidence.length, !domainDecisions.length),
    summary: domainDecisions.length
      ? t('已检查业务域是否具备对象归属、业务边界说明和分域依据。')
      : t('当前报告未记录业务域划分决策。'),
    issues: [],
  }
  if (!domainDecisions.length) {
    domainGroup.issues.push(buildComplianceIssue({
      title: t('缺少业务分域决策'),
      detail: t('报告中没有可追溯的业务分域原则执行记录。'),
      explanation: t('缺少分域依据时，用户难以判断对象归属是否来自业务语义，还是只是技术表分组。'),
      suggestion: t('请让 AI 基于业务问题、知识依据和对象职责重新生成业务分域说明。'),
      level: 'info',
      group: domainGroup,
    }))
  } else if (domainScore < 100) {
    domainGroup.issues.push(buildComplianceIssue({
      title: t('部分业务域缺少依据'),
      detail: t('{0} 个业务域缺少清晰的对象边界或依据说明。', [domainDecisions.length - domainWithEvidence.length]),
      explanation: t('业务分域不仅是分组名称，还需要说明对象为何属于该域以及跨域关系如何处理。'),
      suggestion: t('请补齐业务域边界、对象归属理由和跨域关系说明。'),
      level: 'warn',
      group: domainGroup,
    }))
  }

  const density = numericValue(relationshipAnalysis.graph_density, relationshipAnalysis.density)
  const avg = numericValue(
    relationshipAnalysis.average_relations_per_class,
    relationshipAnalysis.average_relationships_per_class,
    classCount ? relationshipCount / classCount : 0,
  )
  const missingRuleCount = numericValue(
    relationshipAnalysis.relationship_rule_missing_count,
    qualityDossier.relationship_rule_missing_count,
  )
  const relationshipGroup = {
    key: 'relationship_principles',
    title: t('关系建模原则'),
    method: '关系必须表达强业务语义，两端来自独立业务对象，关系密度要克制，并尽量具备可执行的数据生成规则和数据依据。',
    score: null,
    statusText: relationshipCount ? t('{0} 条关系，平均 {1} 条/对象', [relationshipCount, avg ? avg.toFixed(2) : '-']) : t('未评估'),
    tone: isolatedObjectCount || missingRuleCount ? 'warn' : 'unknown',
    summary: density
      ? t('当前关系图谱密度 {0}，参考值建议低于 0.3；平均关系数建议保持在 3-5 条以内。', [density])
      : t('已检查关系数量、孤立对象、关系密度和可执行的数据生成规则。'),
    issues: [],
  }
  if (!relationshipCount) {
    relationshipGroup.issues.push(buildComplianceIssue({
      title: t('缺少对象关系'),
      detail: t('当前报告未识别到本体对象之间的业务关系。'),
      explanation: t('没有关系时，模型难以支撑跨对象问答、路径分析和关系数据同步。'),
      suggestion: t('请基于外键、同值字段、业务问题路径和知识依据补充强业务语义关系。'),
      level: 'warn',
      group: relationshipGroup,
    }))
  }
  if (isolatedObjectCount > 0) {
    relationshipGroup.issues.push(buildComplianceIssue({
      title: t('存在待解释的孤立对象'),
      detail: t('{0} 个对象还没有完整的业务关系。', [isolatedObjectCount]),
      explanation: t('孤立对象不一定错误，但需要说明它是天然独立，还是缺少关系依据。'),
      suggestion: t('请逐个判断孤立对象是否需要补关系、转属性、合并对象或保留为独立对象。'),
      level: 'warn',
      group: relationshipGroup,
    }))
  }
  if ((density && density > 0.3) || (avg && avg > 5)) {
    relationshipGroup.issues.push(buildComplianceIssue({
      title: t('关系复杂度偏高'),
      detail: t('当前关系密度 {0}，平均关系数 {1}。', [density || '-', avg ? avg.toFixed(2) : '-']),
      explanation: t('关系过密会降低图谱可读性，也会让同步关系产物和问答路径变得不稳定。'),
      suggestion: t('逐条核对关系是否重复、是否表达真实业务动作；不能仅因图较密或暂不可物化就删关系。'),
      level: 'risk',
      group: relationshipGroup,
    }))
  }
  if (missingRuleCount > 0) {
    relationshipGroup.issues.push(buildComplianceIssue({
      title: t('关系缺少可执行规则'),
      detail: t('{0} 条关系缺少 relationship_rule。', [missingRuleCount]),
      explanation: t('没有连接条件、from/to 唯一标识表达式和对端找不到时的处理策略时，下游同步无法稳定生成关系数据。'),
      suggestion: t('请补齐关系两端的字段、连接条件、唯一标识表达式和异常处理策略。'),
      level: 'warn',
      group: relationshipGroup,
    }))
  }

  return [ontologyGroup, domainGroup, relationshipGroup]
}

function buildHealthDimensions({
  currentModelingReport = null,
  principleScore = 0,
  principlePassed = 0,
  principleTotal = 0,
  principleScoredTotal = 0,
  principleAdvisory = 0,
  fieldCoverage = 0,
  mappedFieldCount = 0,
  totalFieldCount = 0,
  questionTotal = 0,
  questionAnswerable = 0,
  questionRate = 0,
  relationshipAnalysis = {},
  relationshipCount = 0,
  classCount = 0,
  isolatedObjectCount = 0,
  qualityDossier = {},
  sourceTables = 0,
  sourceEvidence = {},
  sourceAnalysis = {},
  knowledgeCount = 0,
}) {
  const assessment = currentModelingReport?.semantic_assessment
  const grades = assessment?.contract === 'semantic-health/v1' ? assessment.scores || {} : {}
  const evidence = evidenceInventory(currentModelingReport || {})
  return [
    {
      key: 'principle_compliance',
      label: t('原则遵从'),
      score: grades.principle_compliance ?? null,
      missingData: grades.principle_compliance == null,
      detail: principleScoredTotal ? t('{0}/{1} 项自动判定通过 · {2} 项建议复核', [principlePassed, principleScoredTotal, principleAdvisory]) : t('尚未执行逐条原则校验'),
      basis: grades.principle_compliance == null
        ? t('当前报告缺少逐条原则校验结果，可重新生成建模报告刷新；有结果后由系统校验器按 12 条建模原则逐条评估。')
        : t('共 {0} 条原则；只有具备确定性判据的 {1} 项参与自动通过/失败判定，其余 {2} 项仅作治理建议。', [principleTotal, principleScoredTotal, principleAdvisory]),
    },
    {
      key: 'field_coverage',
      inventoryOnly: true,
      label: t('字段覆盖'),
      score: totalFieldCount ? clampScore(fieldCoverage) : null,
      detail: totalFieldCount ? t('{0}/{1} 字段已建模', [mappedFieldCount, totalFieldCount]) : t('暂无源字段统计'),
      basis: t('这是已建模字段的比例，仅供盘点，不计入健康总分，也不代表同步就绪。'),
    },
    {
      key: 'question_support',
      label: t('问答支撑'),
      score: grades.question_support ?? null,
      notApplicable: questionTotal <= 0 && !assessment?.question_checked,
      missingData: grades.question_support == null && questionTotal > 0,
      detail: grades.question_support != null ? t('{0}/{1} 个已验证问题可直接回答', [assessment.question_answerable, assessment.question_checked]) : questionTotal ? t('尚无可计分的问题验证结果') : t('尚未配置业务问题'),
      basis: t('按本体下每个问题最近一次验证计算。未验证不等于不可答。'),
    },
    {
      key: 'relationship_structure',
      label: t('关系结构'),
      score: null, statusText: t('结构盘点'), inventoryOnly: true,
      detail: t('{0} 条关系，孤立对象 {1}', [relationshipCount, isolatedObjectCount]),
      basis: t('结构只说明业务关系是否建出，不代表物化或发布就绪。'),
    },
    {
      key: 'evidence_completeness',
      label: t('依据完整'),
      score: null, statusText: evidence.status, inventoryOnly: true,
      detail: evidence.detail,
      basis: t('只盘点当前本体引用的来源与可追溯记录。源行数、预览行数和经过核验的样本不是同一件事。'),
    },
  ]
}

function normalizeDecisionDetails(items, type, limit = 8) {
  return normalizeReportList(items).map((item, index) => {
    if (typeof item === 'string') {
      return { type, title: `${type} ${index + 1}`, detail: item }
    }
    const title = textValue(
      item.title,
      item.name,
      item.object_name,
      item.class_name,
      item.relationship_name,
      item.domain,
      item.domain_name,
      `${type} ${index + 1}`,
    )
    const endpoints = [item.source, item.source_class, item.from, item.target, item.target_class, item.to].filter(Boolean)
    const reason = textValue(item.reason, item.detail, item.decision, item.description, item.summary, item.evidence)
    return {
      type,
      title,
      detail: [endpoints.length >= 2 ? `${endpoints[0]} -> ${endpoints[endpoints.length - 1]}` : '', reason].filter(Boolean).join('：') || t('已记录建模决策。'),
    }
  }).filter(item => item.title || item.detail).slice(0, limit)
}

function buildModelingReportSummary({
  healthLabel,
  fieldCoverage,
  isolatedObjectCount,
  questionTotal,
  questionRate,
  relationshipCount,
}) {
  const points = [t('当前模型状态为“{0}”', [healthLabel])]
  if (fieldCoverage != null) points.push(t('字段覆盖 {0}%', [fieldCoverage]))
  points.push(t('{0} 条关系', [relationshipCount]))
  if (isolatedObjectCount > 0) points.push(t('{0} 个对象需要补充业务关系', [isolatedObjectCount]))
  if (questionRate != null) {
    points.push(t('业务问题可答率 {0}%', [questionRate]))
  } else {
    points.push(t('尚未完成业务问题验证'))
  }
  return `${points.join('，')}。`
}

function buildModelingReportNextActions({
  fieldCoverage,
  unmappedFieldCount,
  isolatedObjectCount,
  questionTotal,
  questionRate,
  risks = [],
  recommendations = [],
}) {
  const actions = []
  if (fieldCoverage < 100 && unmappedFieldCount > 0) {
    actions.push({
      level: 'info',
      title: t('复核本阶段字段范围'),
      detail: t('还有 {0} 个源字段未映射，优先处理会影响查询、统计和同步的字段。', [unmappedFieldCount]),
    })
  }
  if (isolatedObjectCount > 0) {
    actions.push({
      level: 'warn',
      title: t('复核孤立对象'),
      detail: t('{0} 个对象缺少业务关系，请确认是独立概念，还是需要补充关系两端。', [isolatedObjectCount]),
    })
  }
  if (questionRate == null) {
    actions.push({
      level: 'info',
      title: t('补充业务问题验证'),
      detail: t('尚无已验证的业务问题；如需评估问答支撑，请先执行业务问题验证。'),
    })
  } else if (questionRate < 80) {
    actions.push({
      level: 'warn',
      title: t('提升问题可答率'),
      detail: t('当前业务问题可答率 {0}%，需要反查缺失对象、关系或字段映射。', [questionRate]),
    })
  }
  if (!actions.length && risks.length) {
    actions.push(...risks.slice(0, 2).map(item => ({
      level: item.level || 'warn',
      title: t('复核模型风险'),
      detail: item.text,
    })))
  }
  if (!actions.length && recommendations.length) {
    actions.push(...recommendations.slice(0, 2).map(item => ({
      level: 'info',
      title: t('建议优化'),
      detail: String(item || ''),
    })).filter(item => item.detail))
  }
  if (!actions.length) {
    actions.push({
      level: 'good',
      title: t('可以进入发布前复核'),
      detail: t('当前没有明显阻断项，建议抽查关键对象、关系两端和同步规则后再发布。'),
    })
  }
  return actions.slice(0, 3)
}

function buildOverviewActionsFromTodos(governanceTodoItems = []) {
  // 「需要关注的维度」与本体待办中心同口径：直接镜像待办中心的条目，
  // 不再用字段覆盖/孤立对象/问题样本等旧的启发式口径，避免两处各报各的待办。
  const items = Array.isArray(governanceTodoItems) ? governanceTodoItems : []
  const actions = items
    .filter(item => item && !item.ignored)
    .map(item => {
      const blocking = Boolean(item.blocking)
      const severity = String(item.severity || '').toLowerCase()
      const detail = String(item.detail || item.suggestion || '').trim()
      const title = String(item.title || '').trim() || t('待处理问题')
      return {
        level: blocking || ['error', 'critical', 'fatal'].includes(severity)
          ? 'error'
          : ['warning', 'warn'].includes(severity)
            ? 'warn'
            : 'info',
        title,
        detail: detail || t('请到「发布检查」里查看详情并处理。'),
        suggestion: String(item.suggestion || '').trim(),
        issueKind: String(item.issue_kind || '').trim(),
        group: String(item.group || '').trim(),
        todoKey: String(item.todo_key || '').trim(),
        kind: String(item.kind || '').trim(),
        // 透传原始待办条目，供「AI 修复」按待办中心的精确动作路由（同口径）
        todoItem: item,
        dimensionKey: inferActionDimensionKey({ title, detail }),
      }
    })
  // 待办中心无条目时不伪造「可以发布」之类的维度项：由 reportVerdict 显示
  // 「没有需要关注的维度」，避免与待办中心「0 待办」的结论打架。
  return actions
}

function inferActionDimensionKey(action = {}) {
  const text = [action.title, action.detail, action.text, action.suggestion].filter(Boolean).join(' ')
  if (/原则|分域|业务域|建模方法/.test(text)) return 'principle_compliance'
  if (/字段|映射|属性|覆盖/.test(text)) return 'field_coverage'
  if (/问题|问答|问数|可答/.test(text)) return 'question_support'
  if (/关系|孤立|端点|密度|外键/.test(text)) return 'relationship_structure'
  if (/依据|样本|源表|结构分析|知识/.test(text)) return 'evidence_completeness'
  return 'overview'
}

function buildModelingReportDimensionSections({
  healthDimensions = [],
  principleCompliance = {},
  mappedFieldCount = 0,
  totalFieldCount = 0,
  unmappedFieldCount = 0,
  fieldCoverage = 0,
  questionTotal = 0,
  questionAnswerable = 0,
  questionPartial = 0,
  questionNotAnswerable = 0,
  questionChecked = 0,
  questionRate = null,
  relationshipCount = 0,
  classCount = 0,
  isolatedObjectCount = 0,
  relationshipAnalysis = {},
  sourceTables = 0,
  sourceEvidence = {},
  sourceAnalysis = {},
  knowledgeCount = 0,
  currentModelingReport = null,
  nextActions = [],
  risks = [],
}) {
  const byKey = new Map(healthDimensions.map(item => [item.key, item]))
  const relevantActions = key => nextActions
    .map(action => ({ ...action, dimensionKey: inferActionDimensionKey(action) }))
    .filter(action => action.dimensionKey === key)
  const relevantRisks = key => risks
    .map(risk => ({ ...risk, dimensionKey: inferActionDimensionKey(risk) }))
    .filter(risk => risk.dimensionKey === key)
    .map(risk => risk.detail || risk.text || risk.title)
    .filter(Boolean)

  const relationshipDensity = classCount > 0 ? Number((relationshipCount / classCount).toFixed(2)) : 0
  const analyzedTables = numericValue(sourceAnalysis.analyzed_table_count)
  const sampleRows = numericValue(sourceEvidence.sample_row_count)
  const missingRuleCount = numericValue(relationshipAnalysis.relationship_rule_missing_count)
  const principleGroups = Array.isArray(principleCompliance.groups) ? principleCompliance.groups : []
  const principleIssues = principleGroups.flatMap(group => (group.issues || []).map(issue => `${group.title}：${issue.title || issue.detail}`))

  const sections = [
    {
      key: 'principle_compliance',
      title: byKey.get('principle_compliance')?.label || t('原则遵从'),
      summary: byKey.get('principle_compliance')?.detail || t('检查本体建模、业务分域和关系原则是否被执行。'),
      facts: [
        byKey.get('principle_compliance')?.basis,
        ...principleGroups.map(group => `${group.title}：${group.method}（${group.statusText}）`),
      ].filter(Boolean),
      issues: principleIssues.length ? principleIssues : (byKey.get('principle_compliance')?.score >= 80 ? [] : [t('原则检查结果不完整，需要补齐对象边界、业务分域或关系原则依据。')]),
      actions: relevantActions('principle_compliance'),
    },
    {
      key: 'field_coverage',
      title: byKey.get('field_coverage')?.label || t('字段覆盖'),
      summary: byKey.get('field_coverage')?.detail || t('检查每个源字段是否已经形成可见映射或隐藏属性。'),
      facts: totalFieldCount ? [
        t('{0}/{1} 个源字段已建模，覆盖率 {2}%。', [mappedFieldCount, totalFieldCount, fieldCoverage]),
        unmappedFieldCount > 0 ? t('{0} 个源字段尚未形成可见映射或隐藏属性。', [unmappedFieldCount]) : t('源字段已全部建模。'),
      ] : [t('暂无纳入范围的源字段统计。')],
      issues: [
        ...relevantRisks('field_coverage'),
        ...(unmappedFieldCount > 0 ? [t('还有 {0} 个源字段未建模；只需核对本阶段查询、统计或同步需要的列。', [unmappedFieldCount])] : []),
      ],
      actions: relevantActions('field_coverage'),
    },
    {
      key: 'question_support',
      title: byKey.get('question_support')?.label || t('问答支撑'),
      summary: byKey.get('question_support')?.detail || t('检查业务问题是否可以被当前模型直接回答。'),
      facts: [
        questionChecked ? t('{0}/{1} 个已验证问题可直接回答，{2} 个部分可答，{3} 个不可答。', [questionAnswerable, questionChecked, questionPartial, questionNotAnswerable]) : t('尚无已验证的问题，不能据此判断不可答。'),
        questionRate != null ? t('完全可回答率 {0}%。', [questionRate]) : t('未验证不计分。'),
      ],
      issues: [
        ...relevantRisks('question_support'),
        ...(!questionTotal ? [t('还没有业务问题样本，无法验证模型对问数场景的支撑能力。')] : []),
        ...(questionRate != null && questionRate < 80 ? [t('业务问题完全可回答率 {0}%，需要反查缺失对象、关系或字段映射。', [questionRate])] : []),
      ],
      actions: relevantActions('question_support'),
    },
    {
      key: 'relationship_structure',
      title: byKey.get('relationship_structure')?.label || t('关系结构'),
      summary: byKey.get('relationship_structure')?.detail || t('检查对象之间的业务关系是否合理、可解释。'),
      facts: [
        t('{0} 条关系，{1} 个对象，关系密度 {2}。', [relationshipCount, classCount, relationshipDensity]),
        t('{0} 个对象当前没有任何业务关系。', [isolatedObjectCount]),
        t('关系定义和执行就绪分开检查，实际状态见总览。'),
      ],
      issues: [
        ...relevantRisks('relationship_structure'),
        ...(isolatedObjectCount > 0 ? [t('{0} 个对象缺少业务关系，需要确认是合理孤立还是关系遗漏。', [isolatedObjectCount])] : []),
        ...(missingRuleCount > 0 ? [t('{0} 条关系缺少可执行规则，会影响后续同步和问答验证。', [missingRuleCount])] : []),
      ],
      actions: relevantActions('relationship_structure'),
    },
    {
      key: 'evidence_completeness',
      title: byKey.get('evidence_completeness')?.label || t('依据完整'),
      summary: byKey.get('evidence_completeness')?.detail || t('检查本次建模是否有足够的源结构、样本和知识依据。'),
      facts: evidenceInventory(currentModelingReport || {}).facts,
      issues: relevantRisks('evidence_completeness'),
      actions: relevantActions('evidence_completeness'),
    },
  ]

  return sections.map(section => ({
    ...section,
    score: byKey.get(section.key)?.score ?? null,
    statusText: byKey.get(section.key)?.statusText,
    inventoryOnly: byKey.get(section.key)?.inventoryOnly,
    missingData: byKey.get(section.key)?.missingData,
    notApplicable: byKey.get(section.key)?.notApplicable,
    basis: byKey.get(section.key)?.basis || '',
    actions: section.actions.length ? section.actions : [],
  }))
}

function resolveFieldCoverageFacts(sourceSchemaTables = [], workbenchCoverageSummary = {}) {
  const sourceCoverage = workbenchCoverageSummary?.source_coverage || {}
  const sourceInventory = workbenchCoverageSummary?.source_inventory || {}
  /**
   * 用户 2026-09-30（口径归一）：**属性维度**取自后端同一份 coverage summary 的 `attribute_coverage`
   * （`build_workbench_coverage_summary` 计算，与发布门禁 `source_backed_attribute_without_field_mapping`
   * 同源），前端不再自算 —— 这是"AI 报源字段 100%、发布却被 2 个属性阻断"那类困惑的根治点。
   */
  const attributeCoverage = workbenchCoverageSummary?.attribute_coverage || {}
  const attributeTotalCount = numericValue(attributeCoverage.total_attribute_count)
  const attributeMappedCount = numericValue(attributeCoverage.mapped_attribute_count)
  const attributeUnmappedCount = numericValue(
    attributeCoverage.unmapped_attribute_count,
    Math.max(attributeTotalCount - attributeMappedCount, 0),
  )
  const attributeRequiredUnmappedCount = numericValue(attributeCoverage.required_unmapped_count)
  // 已按「依据不足」落定到属性的处置（2026-10-12）：不算未完成映射（门禁不阻断），但如实计入报告，
  // 避免报告里"123 个属性 / 121 已映射"与门禁口径对不上（121 + 2 已处置 = 123）。
  const attributeUnresolvedDisposedCount = numericValue(
    attributeCoverage.unresolved_attribute_count,
  )
  const attributeCoverageApplicable = attributeTotalCount > 0
  const attributeCoverageRate = attributeCoverageApplicable
    ? Math.round(
      numericValue(
        attributeCoverage.coverage_rate,
        attributeMappedCount / attributeTotalCount,
      ) * (numericValue(attributeCoverage.coverage_rate) > 0 ? 1 : 100),
    )
    : null
  const attributeFacts = {
    attributeTotalCount,
    attributeMappedCount,
    attributeUnmappedCount,
    attributeRequiredUnmappedCount,
    attributeUnresolvedDisposedCount,
    attributeCoverageApplicable,
    attributeCoverageRate,
  }
  const discoveredFieldCount = numericValue(sourceInventory.discovered_field_count)
  const inScopeFieldCount = numericValue(sourceInventory.in_scope_field_count, sourceCoverage.total_field_count)
  const excludedFieldCount = numericValue(sourceInventory.excluded_field_count)
  if (sourceCoverage.status === 'not_applicable') {
    return {
      mappedFieldCount: 0,
      totalFieldCount: 0,
      unmappedFieldCount: 0,
      fieldCoverage: 100,
      coverageApplicable: false,
      discoveredFieldCount,
      inScopeFieldCount: 0,
      excludedFieldCount,
      ...attributeFacts,
    }
  }
  const backendTotal = numericValue(sourceCoverage.total_field_count)
  const backendMapped = numericValue(
    sourceCoverage.modeled_field_count,
    sourceCoverage.mapped_field_count,
  )
  const hasBackendCoverage = backendTotal > 0
  if (hasBackendCoverage) {
    const backendRate = numericValue(sourceCoverage.coverage_rate, sourceCoverage.mapped_rate)
    const fieldCoverage = backendRate > 0
      ? Math.round(backendRate)
      : Math.round((backendMapped / backendTotal) * 100)
    return {
      mappedFieldCount: backendMapped,
      totalFieldCount: backendTotal,
      unmappedFieldCount: Math.max(backendTotal - backendMapped, 0),
      fieldCoverage,
      coverageApplicable: true,
      discoveredFieldCount: discoveredFieldCount || backendTotal + excludedFieldCount,
      inScopeFieldCount: inScopeFieldCount || backendTotal,
      excludedFieldCount,
      ...attributeFacts,
    }
  }
  const mappedFieldCount = sourceSchemaTables.reduce((sum, table) => sum + table.fields.filter(field => field.mappingCount > 0).length, 0)
  const totalFieldCount = sourceSchemaTables.reduce((sum, table) => sum + table.fields.length, 0)
  return {
    mappedFieldCount,
    totalFieldCount,
    unmappedFieldCount: Math.max(totalFieldCount - mappedFieldCount, 0),
    fieldCoverage: totalFieldCount > 0 ? Math.round((mappedFieldCount / totalFieldCount) * 100) : 0,
    coverageApplicable: totalFieldCount > 0,
    ...attributeFacts,
    discoveredFieldCount: discoveredFieldCount || totalFieldCount,
    inScopeFieldCount: inScopeFieldCount || totalFieldCount,
    excludedFieldCount,
  }
}

export function buildWorkbenchModelingReportPanelData({
  currentModelingReport = null,
  industryKnowledgeTrace = null,
  ontologyClasses = [],
  ontologyRelationships = [],
  ontologyAttributes = [],
  sourceSchemaTables = [],
  knowledgeAssets = {},
  workbenchQualitySummary = {},
  workbenchCoverageSummary = {},
  businessQuestionStats = { total: 0, verified: 0 },
  governanceTodoItems = [],
  governanceTodoLoaded = false,
  uniqueNonEmptyStrings = values => Array.from(new Set((values || []).filter(Boolean))),
} = {}) {
  const report = currentModelingReport || {}
  const summary = typeof report.summary === 'object' && report.summary ? report.summary : {}
  const runContext = report.run_context || {}
  const inputs = report.inputs || {}
  const harnessTrace = report.harness_trace || {}
  const sourceEvidence = harnessTrace.source_evidence_summary || {}
  const sourceAnalysis = harnessTrace.source_analysis_summary || {}
  const knowledgeEvidence = harnessTrace.knowledge_evidence_summary || {}
  const principleValidation = report.principle_validation || {}
  const identityAnalysis = report.identity_analysis || {}
  const relationshipAnalysis = report.relationship_analysis || {}
  const validationSummary = report.validation_summary || {}
  const questionSupport = report.question_support || {}
  const questionSummary = questionSupport.summary || validationSummary.question_summary || {}
  const qualityDossier = report.quality_dossier || {}
  const industryTrace = normalizeIndustryKnowledgeTrace(report.industry_knowledge_trace || report.industryKnowledgeTrace || qualityDossier.industry_knowledge_trace || industryKnowledgeTrace || {})
  const objectDecisionsRaw = report.object_decisions || report.objectDecisions || []
  const relationshipDecisionsRaw = report.relationship_decisions || report.relationshipDecisions || []
  const classCount = numericValue(summary.class_count, ontologyClasses.length)
  const relationshipCount = numericValue(summary.relationship_count, ontologyRelationships.length)
  const attributeCount = numericValue(summary.attribute_count, ontologyAttributes.length)
  // 源表数量优先取报告依据事实（source_count / selected_tables），
  // 前端源表列表未加载时也不至于把依据完整维度打成 0 张源表。
  const sourceTables = report.source_inventory?.schema_count ?? countSourceTables(sourceEvidence, 0)
  const {
    mappedFieldCount,
    totalFieldCount,
    unmappedFieldCount,
    fieldCoverage,
    coverageApplicable,
    discoveredFieldCount,
    inScopeFieldCount,
    excludedFieldCount,
    // 属性维度（与发布门禁同源，见 resolveFieldCoverageFacts 注释）
    attributeTotalCount,
    attributeMappedCount,
    attributeUnmappedCount,
    attributeRequiredUnmappedCount,
    attributeUnresolvedDisposedCount,
    attributeCoverageApplicable,
    attributeCoverageRate,
  } = resolveFieldCoverageFacts(sourceSchemaTables, workbenchCoverageSummary)
  const connected = new Set(ontologyRelationships.flatMap(r => [r.from_class || r.source_class || r.source_entity_key, r.to_class || r.target_class || r.target_entity_key]).filter(Boolean))
  const isolatedObjectCount = numericValue(summary.isolated_object_count, qualityDossier.isolated_object_count, ontologyClasses.filter(c => !connected.has(c.class_name || c.entity_key || c.name)).length)
  const principleScore = numericValue(summary.principle_score, principleValidation.score, validationSummary.principle_score)
  const principleResults = Array.isArray(principleValidation.results) ? principleValidation.results : []
  const principleFailed = principleResults.filter(item => item?.passed === false)
  const principlePassed = numericValue(principleValidation.passed, validationSummary.principles_passed, principleResults.filter(item => item?.passed === true).length)
  const principleTotal = numericValue(principleValidation.total_principles, validationSummary.principles_total, principleResults.length)
  const principleScoredTotal = numericValue(principleValidation.scored_principles, principleResults.filter(item => item?.scored !== false).length)
  const principleAdvisory = numericValue(principleValidation.advisory, principleResults.filter(item => item?.scored === false || item?.passed === null).length, Math.max(principleTotal - principleScoredTotal, 0))
  // A project question count is not a validation result. Use it only to describe applicability.
  const assessment = report.semantic_assessment?.contract === 'semantic-health/v1' ? report.semantic_assessment : null
  const checked = assessment ? numericValue(assessment.question_checked) : numericValue(questionSummary.total)
  const questionTotal = Math.max(checked, numericValue(businessQuestionStats.total))
  const statuses = assessment ? (assessment.question_status_counts || {}) : questionSummary
  const questionAnswerable = numericValue(assessment?.question_answerable, statuses.answerable)
  const questionPartial = numericValue(statuses.partially_answerable, statuses.partial)
  const questionNotAnswerable = numericValue(statuses.not_answerable)
  const questionAmbiguous = numericValue(statuses.ambiguous)
  const questionRate = checked > 0 ? Math.round((questionAnswerable / checked) * 100) : null
  const knowledgeCount = numericValue(
    knowledgeEvidence.knowledge_item_count,
    inputs.knowledge_items?.length,
    (knowledgeAssets.objects || []).length + (knowledgeAssets.terms || []).length + (knowledgeAssets.rules || []).length + (knowledgeAssets.relations || []).length + (knowledgeAssets.flows || []).length,
  )
  const healthDimensions = buildHealthDimensions({
    currentModelingReport,
    principleScore,
    principlePassed,
    principleTotal,
    principleScoredTotal,
    principleAdvisory,
    fieldCoverage,
    mappedFieldCount,
    totalFieldCount,
    questionTotal,
    questionAnswerable,
    questionRate,
    relationshipAnalysis,
    relationshipCount,
    classCount,
    isolatedObjectCount,
    qualityDossier,
    sourceTables,
    sourceEvidence,
    sourceAnalysis,
    knowledgeCount,
  })
  const healthScore = assessment?.scores?.principle_compliance != null && assessment?.scores?.question_support != null
    ? assessment.score ?? null : null
  const healthTone = healthScore == null ? 'neutral' : healthScore < 75 ? 'warn' : healthScore >= 90 ? 'good' : 'ok'
  const healthLabel = healthScore == null ? t('评估不足') : healthTone === 'good' ? t('良好') : healthTone === 'ok' ? t('可用') : t('需关注')
  const execution = relationshipReadiness(report, ontologyRelationships, relationshipCount)
  const domainDecisions = normalizeReportList(report.domain_decisions || report.domainDecisions)
    .map(normalizeDecisionItem)
    .filter(Boolean)
    .slice(0, 6)
  const fallbackDomains = uniqueNonEmptyStrings(ontologyClasses.map(cls => cls.domain_name || cls.domain || cls.domain_key))
    .slice(0, 6)
    .map((domain) => ({ title: domain, detail: t('{0} 个对象归属该业务域。', [ontologyClasses.filter(cls => [cls.domain_name, cls.domain, cls.domain_key].includes(domain)).length || '-']) }))
  const risks = normalizeReportList(qualityDossier.risk_items || report.risk_items || report.risks)
    .map(normalizeRiskItem)
    .filter(Boolean)
  const workbenchQualityRisks = normalizeReportList(workbenchQualitySummary.quality_issues)
    .map(normalizeWorkbenchQualityRisk)
    .filter(Boolean)
  risks.push(...workbenchQualityRisks)
  risks.push(...industryTrace.gateFindings)
  if (coverageApplicable && fieldCoverage < 100) risks.push({ level: 'info', text: t('源字段建模覆盖 {0}%，仍有 {1} 个字段未建模。', [fieldCoverage, unmappedFieldCount]) })
  if (isolatedObjectCount > 0) risks.push({ level: 'warn', text: t('{0} 个对象缺少业务关系，需要补充关系两端或确认是否为孤立对象。', [isolatedObjectCount]) })
  if (!questionTotal) risks.push({ level: 'info', text: t('尚未配置业务问题样本，无法验证模型是否支撑问数。') })
  if (checked > 0) {
    const staleQuestionRiskPattern = /尚未.*业务问题|业务问题.*未验证|无法验证模型是否支撑问数/
    for (let index = risks.length - 1; index >= 0; index -= 1) {
      if (staleQuestionRiskPattern.test(String(risks[index]?.text || ''))) risks.splice(index, 1)
    }
  }
  const recommendations = normalizeReportList(qualityDossier.recommendations || report.recommendations || report.suggestions).slice(0, 5)
  // 「需要关注的维度」与本体待办中心同口径：待办中心已加载（含 0 待办）时直接镜像其条目，
  // 未加载时才退回旧的字段覆盖/孤立对象/问题样本启发式，避免待办中心 0 待办却各报各的待办。
  const overviewActions = governanceTodoLoaded
    ? buildOverviewActionsFromTodos(governanceTodoItems)
    : buildModelingReportNextActions({
        fieldCoverage,
        unmappedFieldCount,
        isolatedObjectCount,
        questionTotal,
        questionRate,
        risks,
        recommendations,
      }).map(action => ({
        ...action,
        dimensionKey: inferActionDimensionKey(action),
      }))
  const sourceScopeText = formatTableList(sourceEvidence.selected_tables, sourceTables)
  const fullPrincipleRows = normalizePrincipleRows(principleResults)
  const failedPrinciples = fullPrincipleRows.filter(item => item.passed === false)
  const passedPrinciples = fullPrincipleRows.filter(item => item.passed)
  const displayDomainDecisions = domainDecisions.length ? domainDecisions : fallbackDomains
  const principleCompliance = {
    title: t('建模原则与方法遵从度'),
    summary: t('这些检查来自真实建模报告、质量摘要和当前本体结构，用于解释系统如何按业务对象、业务分域和强语义关系原则工作。'),
    groups: buildPrincipleComplianceGroups({
      principleResults,
      principlePassed,
      principleTotal,
      principleScoredTotal,
      principleAdvisory,
      principleScore,
      domainDecisions,
      relationshipAnalysis,
      relationshipCount,
      classCount,
      isolatedObjectCount,
      qualityDossier,
      industryTrace,
    }),
  }
  const objectTransformItems = buildObjectTransformItems(objectDecisionsRaw, ontologyClasses)
  const keyDecisionItems = [
    ...normalizeDecisionDetails(objectDecisionsRaw, t('对象决策')),
    ...normalizeDecisionDetails(relationshipDecisionsRaw, t('关系决策')),
    ...domainDecisions.map(item => ({ type: '业务分组', title: item.title, detail: item.detail })),
  ].slice(0, 12)
  if (!keyDecisionItems.length) {
    keyDecisionItems.push({ type: '建模决策', title: t('暂无详细决策记录'), detail: t('当前报告未返回对象、关系或业务分组的逐条决策。') })
  }
  const fullReport = {
    toc: [
      { key: 'objects', label: t('对象建模') },
      { key: 'attributes', label: t('属性建模') },
      { key: 'relationships', label: t('关系建模') },
      { key: 'decisions', label: t('关键建模决策') },
    ],
    objectModeling: {
      lead: report.source_inventory ? t('当前有 {0} 个业务对象，已定位 {1} 张引用表。', [classCount, sourceTables]) : t('当前有 {0} 个业务对象；本体引用的源表范围未取数。', [classCount]),
      identityItems: buildIdentityHealthItems(identityAnalysis),
      transformItems: objectTransformItems,
    },
    attributeModeling: {
      lead: coverageApplicable
        ? t('共 {0} 个属性；发现 {1} 个源字段，纳入 {2} 个，排除 {3} 个；源字段建模覆盖率 {4}%（{5}/{6}）。', [attributeCount, discoveredFieldCount, inScopeFieldCount, excludedFieldCount, fieldCoverage, mappedFieldCount, totalFieldCount])
        : t('共 {0} 个属性；发现 {1} 个源字段，全部 {2} 个字段均不参与本体建模，字段覆盖维度不适用。', [attributeCount, discoveredFieldCount, excludedFieldCount]),
      rows: [
        { label: t('属性总数'), value: String(attributeCount) },
        { label: t('已建模字段'), value: `${mappedFieldCount} / ${totalFieldCount}` },
        { label: t('未建模字段'), value: `${unmappedFieldCount} 个` },
        { label: t('属性内嵌'), value: buildEmbeddedAttributeSignal(ontologyAttributes, sourceSchemaTables) },
      ],
    },
    relationshipModeling: {
      lead: t('识别 {0} 条关系。', [relationshipCount]),
      items: buildRelationshipHealthItems({
        relationshipAnalysis,
        relationshipCount,
        classCount,
        isolatedObjectCount,
        sourceAnalysis,
      }),
    },
    keyDecisions: {
      items: keyDecisionItems,
    },
  }
  fullReport.sections = fullReport.toc
  const dimensionSections = buildModelingReportDimensionSections({
    healthDimensions,
    principleCompliance,
    mappedFieldCount,
    totalFieldCount,
    unmappedFieldCount,
    fieldCoverage,
    questionTotal,
    questionAnswerable,
    questionPartial,
    questionNotAnswerable,
    questionChecked: checked,
    questionRate,
    relationshipCount,
    classCount,
    isolatedObjectCount,
    relationshipAnalysis,
    sourceTables,
    sourceEvidence,
    sourceAnalysis,
    knowledgeCount,
    currentModelingReport,
    nextActions: overviewActions,
    risks,
  })
  return {
    hasBackendReport: Boolean(currentModelingReport),
    gapItems: Array.isArray(report.gap_items) ? report.gap_items : [],
    blockedActions: Array.isArray(report.blocked_actions) ? report.blocked_actions : [],
    objectDecisions: objectDecisionsRaw,
    relationshipDecisions: relationshipDecisionsRaw,
    title: readableReportTitle({
      actionLabel: runContext.action_label,
      modelingFocus: runContext.modeling_focus,
      reportTitle: report.report_title,
      hasBackendReport: Boolean(currentModelingReport),
    }),
    summary: buildModelingReportSummary({
      healthLabel,
      fieldCoverage: totalFieldCount ? fieldCoverage : null,
      isolatedObjectCount,
      questionTotal,
      questionRate,
      relationshipCount,
    }),
    healthScore,
    execution,
    healthLabel,
    healthTone,
    fieldCoverage,
    mappedFieldCount,
    totalFieldCount,
    unmappedFieldCount,
    // 用户 2026-09-30：属性维度（与发布门禁同源）一并暴露给上层，供画布主指标使用。
    attributeTotalCount,
    attributeMappedCount,
    attributeUnmappedCount,
    attributeRequiredUnmappedCount,
    attributeUnresolvedDisposedCount,
    attributeCoverageApplicable,
    attributeCoverageRate,
    healthDimensions,
    dimensionSections,
    nextActions: overviewActions,
    overviewActions,
    metrics: [
      { label: t('对象'), value: String(classCount), hint: report.source_inventory ? t('已定位 {0} 张引用表', [sourceTables]) : t('范围未取数') },
      { label: t('属性'), value: String(attributeCount), hint: t('{0}/{1} 字段映射', [mappedFieldCount, totalFieldCount]) },
      { label: t('关系'), value: String(relationshipCount), hint: t('孤立对象 {0}', [isolatedObjectCount]) },
      { label: t('原则遵守'), value: principleScoredTotal ? `${principlePassed}/${principleScoredTotal}` : '—', hint: principleScoredTotal ? t('自动检查通过数 / 已检查数') : t('未执行') },
      { label: t('业务问题'), value: checked ? `${questionRate}%` : '—', hint: checked ? t('{0}/{1} 可答', [questionAnswerable, checked]) : t('未验证') },
      { label: t('字段覆盖'), value: coverageApplicable ? `${fieldCoverage}%` : t('不适用'), hint: coverageApplicable ? `${mappedFieldCount}/${totalFieldCount}` : t('排除 {0}', [excludedFieldCount]) },
    ],
    evidence: {
      status: currentModelingReport ? t('已生成报告') : t('实时概览'),
      items: [...evidenceInventory(report).items, { label: t('行业素材'), value: t('{0} 条', [industryTrace.adoptedCount]) }],
      industryTrace: [
        ...industryTrace.packs.map(item => ({ ...item, type: t('行业包') })),
        ...industryTrace.adoptedAssets.map(item => ({ ...item, type: t('已采纳素材') })),
      ],
    },
    principles: {
      passText: principleScoredTotal ? `${principlePassed}/${principleScoredTotal}` : t('未执行'),
      // 逐条原则结果：保留解释与建议，供报告面板渲染带 tooltip 的完整清单
      items: fullPrincipleRows,
    },
    questions: {
      answerable: questionAnswerable,
      partial: questionPartial,
      notAnswerable: questionNotAnswerable,
      checked,
      ambiguous: questionAmbiguous,
      rateText: checked ? t('{0}% 可答', [questionRate]) : t('未验证'),
    },
    domainDecisions: displayDomainDecisions,
    principleCompliance,
    risks: risks.slice(0, 6),
    recommendations,
    fullReport,
  }
}

