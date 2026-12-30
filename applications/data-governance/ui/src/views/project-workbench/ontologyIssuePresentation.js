import { t } from '@/i18n'
function firstText(...values) {
  return values.find(value => value !== null && value !== undefined && String(value).trim()) || ''
}

function compactText(value) {
  return String(value || '').replace(/\s+/g, ' ').trim()
}

function normalizeContext(value) {
  if (!value) return []
  if (Array.isArray(value)) return value.map(compactText).filter(Boolean)
  return [compactText(value)].filter(Boolean)
}

function normalizedStatus(...values) {
  return compactText(firstText(...values)).toLowerCase()
}

function isPositiveOrEmptyState(issue = {}, rawText = '') {
  const state = normalizedStatus(issue.status, issue.level, issue.severity, issue.tone)
  if (['ok', 'passed', 'pass', 'resolved', 'closed', 'ready', 'normal', 'success', '通过', '已通过', '无问题'].includes(state)) return true
  const text = compactText(rawText)
  return [
    /未发现(?:结构化)?(?:阻断项|问题|风险)/,
    /当前没有(?:需要处理|待处理|优先处理)的问题/,
    /没有(?:需要处理|待处理)?问题(?:。|！|!|$)/,
    /质量检查(?:已)?通过(?:。|！|!|$)/,
    /^(?:本体|模型|质量检查)?(?:中)?(?:仍有|存在)?待处理(?:事项|问题)[。！!]?$/,
  ].some(pattern => pattern.test(text))
}

function issueTone(value = '') {
  const level = String(value || '').toLowerCase()
  if (['critical', 'danger', 'error', 'high', '严重', '高风险'].includes(level)) return 'error'
  if (['info', 'low', '提示'].includes(level)) return 'info'
  return 'warn'
}

function issueLevelLabel(tone) {
  if (tone === 'error') return t('高风险')
  if (tone === 'info') return t('提示')
  return t('需处理')
}

// 问题类型只有这套白名单会被当成独立 TAB；其余归类一律落入启发式
// 或“本体质量”，避免出现“其他问题”这类没有内容的空类别。
const KNOWN_CATEGORY_LABELS = [
  t('属性映射'),
  t('本体关系'),
  t('字段覆盖'),
  t('问题验证'),
  t('依据完整性'),
  t('数据质量'),
  t('本体质量'),
  t('建模就绪度'),
]

function normalizeCategory(value = '', rawText = '') {
  const supplied = compactText(value)
  const normalized = supplied.toLowerCase()
  if (['属性映射', 'mapping', 'mapping_quality', 'attribute_mapping'].includes(normalized)) return t('属性映射')
  if (['本体关系', '关系定义', 'relationship', 'relationship_quality'].includes(normalized)) return t('本体关系')
  if (['字段覆盖', 'field_coverage', 'coverage'].includes(normalized)) return t('字段覆盖')
  if (['问题验证', 'question_support', 'question_validation'].includes(normalized)) return t('问题验证')
  if (['依据完整性', 'evidence', 'evidence_quality'].includes(normalized)) return t('依据完整性')
  if (['数据质量', 'data_quality', 'quality', 'uniqueness', 'completeness', 'validity', 'consistency', 'identifiability'].includes(normalized)) return t('数据质量')
  if (['质量发现', 'ontology_quality', 'modeling_quality'].includes(normalized)) return t('本体质量')
  if (['手动建模就绪度', 'manual_readiness'].includes(normalized)) return t('建模就绪度')
  if (KNOWN_CATEGORY_LABELS.includes(supplied)) return supplied
  if (/字段|映射|覆盖|属性/.test(rawText)) return /覆盖/.test(rawText) ? t('字段覆盖') : t('属性映射')
  if (/关系|端点|孤立对象/.test(rawText)) return t('本体关系')
  if (/业务问题|问数|可答/.test(rawText)) return t('问题验证')
  if (/依据|样本|依据/.test(rawText)) return t('依据完整性')
  if (/数据质量|缺失|重复|空值|候选键|业务粒度|业务记录/.test(rawText)) return t('数据质量')
  return t('本体质量')
}

function issueMetadata(issue = {}) {
  return {
    ontologyObjectName: compactText(firstText(issue.ontology_object_name, issue.ontologyObjectName, issue.entity_name, issue.entityName, issue.class_name, issue.className)),
    ontologyObjectKey: compactText(firstText(issue.ontology_object_key, issue.ontologyObjectKey, issue.entity_key, issue.entityKey)),
    attributeName: compactText(firstText(issue.attribute_name, issue.attributeName, issue.attribute_label, issue.attributeLabel)),
    attributeKey: compactText(firstText(issue.attribute_key, issue.attributeKey, issue.attr_key, issue.attrKey)),
    relationshipName: compactText(firstText(issue.relationship_name, issue.relationshipName, issue.predicate_zh, issue.predicateZh)),
    relationshipKey: compactText(firstText(issue.relationship_key, issue.relationshipKey)),
    datasourceName: compactText(firstText(issue.datasource_name, issue.datasourceName, issue.source_name, issue.sourceName)),
    datasourceId: compactText(firstText(issue.datasource_id, issue.datasourceId)),
    tableName: compactText(firstText(issue.table_name, issue.tableName, issue.table, issue.source_table, issue.sourceTable)),
    fieldName: compactText(firstText(issue.field_name, issue.fieldName, issue.column_name, issue.columnName, issue.column, issue.field, issue.source_field, issue.sourceField)),
    issueKind: compactText(firstText(issue.issue_kind, issue.issueKind, issue.code)),
  }
}

function missingMappingAttributeName(issue = {}, title = '') {
  return compactText(firstText(issue.attribute_name, issue.attributeName, issue.attribute_label, issue.attributeLabel, title.replace(/\s*(暂无来源字段映射|缺少数据来源).*$/, '')))
}

function isMissingAttributeMapping(category, text) {
  return category === '属性映射' && /暂无来源字段映射|缺少数据来源/.test(text)
}

function isMissingRelationshipEndpoint(category, text) {
  return category === '本体关系' && /缺少关系端点/.test(text)
}

function isDuplicateBusinessGrain(metadata = {}, text = '') {
  return metadata.issueKind === 'duplicate_business_grain' || /重复候选粒度|重复业务粒度|重复业务记录|业务粒度存在重复/.test(text)
}

function isDuplicateCandidateKey(metadata = {}, text = '') {
  return metadata.issueKind === 'duplicate_candidate_key' || /候选键存在重复/.test(text)
}

function isEmptyCandidateKey(metadata = {}, text = '') {
  return metadata.issueKind === 'empty_candidate_key' || /候选键存在空值|无法形成完整候选键/.test(text)
}

function isActionableGenericText(text = '') {
  const normalized = compactText(text)
  if (!normalized) return false
  return ![
    /当前没有(?:需要处理|待处理|优先处理)的问题/,
    /未发现(?:结构化)?(?:阻断项|问题|风险)/,
    /质量检查(?:已)?通过/,
    /^(?:本体|模型|质量检查)?(?:中)?(?:仍有|存在)?待处理(?:事项|问题)[。！!]?$/,
  ].some(pattern => pattern.test(normalized))
}

function cleanIssueTitle(rawTitle, category, metadata = {}, rawText = '') {
  let title = compactText(rawTitle)
    .replace(new RegExp(`^${category}[：:]\\s*`), '')
    .replace(/\s*暂无来源字段映射.*$/, '缺少数据来源')
    .replace(/\s*缺少关系端点.*$/, '缺少关系两端')
  if (isMissingAttributeMapping(category, rawText)) {
    const objectLabel = metadata.ontologyObjectName || metadata.ontologyObjectKey
    const attributeName = missingMappingAttributeName(metadata, title) || t('本体属性')
    // 标题里带上对象名，用户一眼就能看出是哪个本体的哪个属性。
    return objectLabel && objectLabel !== attributeName
      ? t('「{0}」的{1}缺少数据来源', [objectLabel, attributeName])
      : t('{0}缺少数据来源', [attributeName])
  }
  if (isDuplicateBusinessGrain(metadata, rawText)) return t('发现重复业务记录组合')
  if (isDuplicateCandidateKey(metadata, rawText)) return t('候选键存在重复')
  if (isEmptyCandidateKey(metadata, rawText)) return t('候选键存在空值')
  if (/部分源字段.*依据不足/.test(title)) return t('部分源字段依据仍不足')
  if (/源字段建模覆盖/.test(title)) return t('源字段尚未全部完成建模')
  if (/\d+\s*个对象缺少业务关系/.test(title)) return t('部分对象缺少业务关系')
  if (/尚未配置业务问题/.test(title)) return t('尚未配置业务问题')
  if (title.length > 54) title = title.split(/[；。]/)[0]
  return title || t('待处理问题')
}

function sourceTargetText(metadata = {}) {
  if (!metadata.tableName) return t('当前数据')
  return metadata.fieldName ? t('表「{0}」的字段「{1}」', [metadata.tableName, metadata.fieldName]) : t('表「{0}」', [metadata.tableName])
}

function issueProblem(issue, category, rawText, title, metadata) {
  if (isMissingAttributeMapping(category, rawText)) {
    const objectLabel = metadata.ontologyObjectName || metadata.ontologyObjectKey
    const objectPart = objectLabel ? t('本体对象「{0}」的', [objectLabel]) : ''
    const attributeName = metadata.attributeName || missingMappingAttributeName(issue, title) || t('该属性')
    const sourcePart = metadata.tableName
      ? t('该对象的数据来自{0}表「{1}」{2}，可从中选择对应字段建立映射。', [
        metadata.datasourceName ? t('数据来源「{0}」的', [metadata.datasourceName]) : '',
        metadata.tableName,
        metadata.fieldName ? t('（字段「{0}」）', [metadata.fieldName]) : '',
      ])
      : ''
    return t('{0}属性「{1}」还没有关联来源字段。{2}', [objectPart, attributeName, sourcePart]).trim()
  }
  if (isMissingRelationshipEndpoint(category, rawText)) return t('当前关系没有完整的起点或终点对象。')
  if (isDuplicateBusinessGrain(metadata, rawText)) {
    const groups = rawText.match(/(\d+)\s*组(?:重复候选粒度|重复业务粒度|重复业务记录|候选值重复|重复)/)?.[1]
    const rows = rawText.match(/涉及\s*(\d+)\s*行/)?.[1]
    return t('{0}发现{1}重复的业务记录组合{2}。', [sourceTargetText(metadata), groups ? t(' {0} 组', [groups]) : '', rows ? t('，涉及 {0} 行', [rows]) : ''])
  }
  if (isDuplicateCandidateKey(metadata, rawText)) {
    const groups = rawText.match(/(\d+)\s*组(?:候选值重复|重复)/)?.[1]
    const rows = rawText.match(/涉及\s*(\d+)\s*行/)?.[1]
    return t('{0}的候选键存在重复{1}{2}。', [sourceTargetText(metadata), groups ? t('，共 {0} 组', [groups]) : '', rows ? t('，涉及 {0} 行', [rows]) : ''])
  }
  if (isEmptyCandidateKey(metadata, rawText)) {
    const rows = rawText.match(/(\d+)\s*行/)?.[1]
    return t('{0}{1}无法形成完整候选键。', [sourceTargetText(metadata), rows ? t('有 {0} 行', [rows]) : ''])
  }
  const detail = cleanExecutionWording(compactText(firstText(issue.detail, issue.description, issue.message, issue.text)))
  if (detail && detail !== title) return detail
  const fallback = cleanExecutionWording(rawText)
  return fallback && fallback !== title ? fallback : t('该问题需要结合当前本体与源数据进一步确认。')
}

// 老质量报告里残留的执行期话术，统一转成业务可读的表述。
function cleanExecutionWording(text = '') {
  return String(text || '')
    .replace(/源端固化行全量聚合发现/g, '数据全量检查发现')
    .replace(/源端固化行全量聚合表明/g, '数据全量检查表明')
    .replace(/源端全量聚合发现/g, '数据全量检查发现')
    .replace(/源端全量聚合表明/g, '数据全量检查表明')
    .replace(/重复候选粒度|候选粒度/g, '业务记录组合')
}

function issueImpact(issue, category, rawText) {
  const supplied = compactText(firstText(issue.impact, issue.effect))
  if (supplied) return supplied
  if (isMissingAttributeMapping(category, rawText)) return t('该属性暂时不能从源数据稳定生成，也无法参与可靠的查询、验证和同步。')
  if (isMissingRelationshipEndpoint(category, rawText)) return t('关系实例无法生成，依赖该关系的查询和同步结果可能不完整。')
  if (/重复|候选键|业务粒度/.test(rawText)) return t('可能导致对象重复、数据统计失真或下游同步重复。')
  const impacts = {
    字段覆盖: t('未覆盖字段所承载的业务信息可能不会进入本体和下游系统。'),
    问题验证: t('相关业务问题可能无法稳定回答，问数结果也缺少完整支撑路径。'),
    依据完整性: t('当前建模结论缺少可追溯依据，发布后难以验证其可靠性。'),
    数据质量: t('相关数据的可信度会下降，并可能影响后续建模、查询和同步。'),
    本体质量: t('该问题可能影响本体发布或后续应用结果的可信度。'),
  }
  return impacts[category] || t('该问题可能影响本体的完整性、可验证性或后续使用。')
}

function issueAction(issue, category, rawText) {
  if (isMissingAttributeMapping(category, rawText)) return t('为该属性补充计算规则或对应源字段；如果不再使用，请停用或删除。')
  const supplied = compactText(firstText(issue.suggestion, issue.action, issue.recommendation))
  if (supplied) return cleanExecutionWording(supplied).replace(/^建议[：:]\s*/, '')
  const actions = {
    字段覆盖: t('进入字段覆盖或映射规则，补齐缺失字段并重新检查。'),
    本体关系: t('打开关系图谱，补齐关系两端和生成规则后重新验证。'),
    问题验证: t('打开问答验证，检查缺失的对象、属性、关系或映射。'),
    依据完整性: t('补充数据样本、Schema、知识材料或业务问题依据后重新建模。'),
    数据质量: t('回到数据来源质量报告，确认修复规则和处理范围。'),
  }
  return actions[category] || t('结合当前本体和源数据依据确认处理方式，并在修改后重新检查。')
}

function buildLocationParts(category, issue, metadata, rawText, title) {
  const parts = []
  const target = compactText(firstText(issue.target, issue.resource, issue.scope, issue.target_key))
  const ontologyObject = metadata.ontologyObjectName || metadata.ontologyObjectKey
  // Keep legacy target-only payloads readable; use the title as an inferred
  // attribute only when the producer did not provide a stable target key.
  const attribute = metadata.attributeName || metadata.attributeKey || (!target && isMissingAttributeMapping(category, rawText) ? missingMappingAttributeName(issue, title) : '')
  const relationship = metadata.relationshipName || metadata.relationshipKey
  if (ontologyObject) parts.push({ label: t('本体对象'), value: ontologyObject })
  if (attribute && attribute !== ontologyObject) parts.push({ label: t('属性'), value: attribute })
  if (relationship) parts.push({ label: t('关系'), value: relationship })
  if (metadata.datasourceName) parts.push({ label: t('数据来源'), value: metadata.datasourceName })
  if (metadata.tableName) parts.push({ label: t('来源表'), value: `${metadata.tableName}${metadata.fieldName ? `.${metadata.fieldName}` : ''}` })
  else if (!target && isMissingAttributeMapping(category, rawText)) parts.push({ label: t('来源字段'), value: '未绑定' })
  return { parts, target }
}

function buildLocation(category, issue, metadata, rawText, title) {
  const { parts, target } = buildLocationParts(category, issue, metadata, rawText, title)
  if (!parts.length && target) return target
  return parts.map(part => `${part.label}：${part.value}`).join(' · ')
}

function normalizeIssue(issue = {}, index = 0) {
  if (!issue || (typeof issue !== 'object' && typeof issue !== 'string')) return null
  const input = typeof issue === 'string' ? { text: issue } : issue
  const rawTitle = compactText(firstText(input.title, input.name, input.issue, input.text, input.description, input.message))
  const rawText = compactText([rawTitle, input.detail, input.text, input.description, input.message].filter(Boolean).join(' '))
  if (!rawText || isPositiveOrEmptyState(input, rawText)) return null
  if (!isActionableGenericText(rawText)) return null
  const category = normalizeCategory(firstText(input.category, input.dimension, input.issue_category), rawText)
  const metadata = issueMetadata(input)
  const title = cleanIssueTitle(rawTitle || rawText, category, metadata, rawText)
  const tone = issueTone(firstText(input.level, input.severity, input.status))
  const location = buildLocation(category, input, metadata, rawText, title)
  const { parts } = buildLocationParts(category, input, metadata, rawText, title)
  return {
    key: compactText(input.key) || `${category}-${location || title}-${index}`,
    category,
    title,
    tone,
    levelLabel: issueLevelLabel(tone),
    problem: issueProblem(input, category, rawText, title, metadata),
    impact: issueImpact(input, category, rawText),
    action: issueAction(input, category, rawText),
    location,
    locationParts: parts,
    locationLabel: category === '属性映射'
      ? t('属性标识')
      : category === '本体关系'
        ? t('本体关系')
        : category === '数据质量'
          ? t('数据范围')
          : t('定位信息'),
    context: normalizeContext(firstText(input.context, input.context_lines, input.evidence)),
    // 行动闭环定位信息：定位、AI 处理与忽略/重新打开都依赖这些稳定字段
    issueKey: compactText(firstText(input.issue_key, input.issueKey)),
    ontologyObjectName: metadata.ontologyObjectName,
    ontologyObjectKey: metadata.ontologyObjectKey,
    attributeName: metadata.attributeName,
    attributeKey: metadata.attributeKey,
    relationshipName: metadata.relationshipName,
    relationshipKey: metadata.relationshipKey,
    datasourceId: metadata.datasourceId,
    tableName: metadata.tableName,
    fieldName: metadata.fieldName,
    status: compactText(firstText(input.status)) || t('待处理'),
    disposition: input.disposition && typeof input.disposition === 'object' ? input.disposition : null,
  }
}

export function buildOntologyIssueItems(issues = []) {
  const seen = new Set()
  return (Array.isArray(issues) ? issues : [])
    .map(normalizeIssue)
    .filter(Boolean)
    .filter((issue) => {
      const key = [issue.category, issue.title, issue.location].map(value => compactText(value).toLowerCase()).join('|')
      if (seen.has(key)) return false
      seen.add(key)
      return true
    })
}

export function buildOntologyIssueGroups(issues = []) {
  const groups = new Map()
  buildOntologyIssueItems(issues).forEach((issue) => {
    if (!groups.has(issue.category)) groups.set(issue.category, { key: issue.category, label: issue.category, description: '', items: [] })
    groups.get(issue.category).items.push(issue)
  })
  return Array.from(groups.values()).map(group => ({ ...group, count: group.items.length }))
}
