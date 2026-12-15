/**
 * 源字段「映射处置」的唯一口径（2026-09-17）。
 *
 * 三种状态：
 * - `mapped`：已映射到本体属性；
 * - `ignored`：被明确忽略（字段级处置，不参与建模）——**不是**"未映射"；
 * - `unmapped`：尚未处置。
 *
 * 为什么要单独一份：同一条映射在前端有**两套匹配**（左侧树按"表名+字段名"宽松匹配，
 * 来源结构图画布按"datasourceId+表名+字段名"严格键匹配），而且
 * `normalizeMappingDefinitions` 会把"没有目标属性"的记录整条丢掉——忽略记录正是没有
 * 目标属性的。结果同一字段在树上显示"已映射"、在画布上显示"未映射"，用户看到两个面
 * 互相矛盾。这里把判定收拢成一份实现，两个面都消费它。
 *
 * 真实数据形状（`/v1/ontology/{id}/mapping-definitions` 的 `mapping_definitions[]`）：
 * ```
 * {
 *   status: 'ignored' | null,
 *   source: { datasource_id, table_name, field_name },
 *   source_fields: [ { datasource_id, table_name, field_name } ] | [],
 *   target: { entity_key, attribute_name, ... } | { entity_key: null, attribute_name: '' }
 * }
 * ```
 */
import { t } from '@/i18n'


export const FIELD_DISPOSITION = Object.freeze({
  mapped: 'mapped',
  ignored: 'ignored',
  unmapped: 'unmapped',
})

export const FIELD_DISPOSITION_LABELS = Object.freeze({
  [FIELD_DISPOSITION.mapped]: t('已映射'),
  [FIELD_DISPOSITION.ignored]: t('已忽略'),
  [FIELD_DISPOSITION.unmapped]: t('未映射'),
})

const DISPOSITION_LABELS = FIELD_DISPOSITION_LABELS

function normalizeFieldToken(value) {
  return String(value ?? '').trim().toLowerCase()
}

function normalizeDatasourceToken(value) {
  return String(value ?? '').trim()
}

/** 字段的两种键：带 datasourceId 的严格键 + 只有表名/字段名的宽松键。 */
export function sourceFieldDispositionKeys(tableName = '', fieldName = '', datasourceId = '') {
  const table = normalizeFieldToken(tableName)
  const field = normalizeFieldToken(fieldName)
  if (!table || !field) return []
  const datasource = normalizeDatasourceToken(datasourceId)
  const keys = [`${table}::${field}`]
  if (datasource) keys.unshift(`${datasource}::${table}::${field}`)
  return keys
}

function definitionSourceFields(definition = {}) {
  const fields = []
  const nested = Array.isArray(definition.source_fields)
    ? definition.source_fields
    : (Array.isArray(definition.sourceFields) ? definition.sourceFields : [])
  for (const item of nested) {
    if (!item || typeof item !== 'object') continue
    fields.push({
      datasourceId: item.datasource_id ?? item.datasourceId ?? definition.source?.datasource_id ?? '',
      tableName: item.table_name || item.tableName || item.table || '',
      fieldName: item.field_name || item.fieldName || item.field || item.name || '',
    })
  }
  if (fields.length) return fields
  const source = definition.source && typeof definition.source === 'object' ? definition.source : {}
  const tableName = source.table_name || definition.sourceTable || definition.source_table || ''
  const fieldName = source.field_name || definition.sourceField || definition.source_field || ''
  if (!tableName || !fieldName) return []
  return [{
    datasourceId: source.datasource_id ?? definition.datasourceId ?? definition.datasource_id ?? '',
    tableName,
    fieldName,
  }]
}

function definitionIsIgnored(definition = {}) {
  const status = String(definition.status ?? definition.disposition ?? '').trim().toLowerCase()
  if (status === 'ignored' || status === 'ignore' || status === '已忽略') return true
  const mappingType = String(definition.mapping_type || definition.mappingType || '').trim().toLowerCase()
  return mappingType === 'field_ignore'
}

/**
 * 「已忽略」的**明细**（理由 + 是否已被他处承载）——按同一套字段键索引。
 *
 * 为什么单独一份：`buildIgnoredSourceFieldIndex` 只回答"是否已忽略"，而用户（和复核者）
 * 需要知道**为什么忽略、有没有归宿**。后端 `mapping-definitions` 早就带
 * `semantic_mapping.reasoning_summary`（忽略理由）与 `coverage_evidence`（内容已被他处承载的
 * **数据证据**，见 `services/cross_source_equivalence.py`），前端只是没展示。
 *
 * 口径：理由文本**不参与任何判定**（只展示）；"重复来源"这一类的判定只看
 * `coverage_evidence` 是否存在——证据来自数据比对，不是理由里的措辞。
 */
export function buildIgnoredSourceFieldDetailIndex(definitions = []) {
  const index = new Map()
  for (const definition of Array.isArray(definitions) ? definitions : []) {
    if (!definitionIsIgnored(definition)) continue
    const semantic = definition.semantic_mapping && typeof definition.semantic_mapping === 'object'
      ? definition.semantic_mapping
      : {}
    const reason = String(
      semantic.reasoning_summary || definition.reason || semantic.transform_description || '',
    ).trim()
    const coverage = definition.coverage_evidence && typeof definition.coverage_evidence === 'object'
      ? definition.coverage_evidence
      : null
    const coverageSummary = String(
      definition.coverage_evidence_summary || (coverage ? coverageEvidenceText(coverage) : ''),
    ).trim()
    for (const field of definitionSourceFields(definition)) {
      const detail = { reason, coverage, coverageSummary, coveredElsewhere: Boolean(coverage) }
      for (const key of sourceFieldDispositionKeys(field.tableName, field.fieldName, field.datasourceId)) {
        if (!index.has(key)) index.set(key, detail)
      }
    }
  }
  return index
}

/** 把后端证据渲染成一句业务语言（后端已有同口径实现；这里只做兜底，避免多写一套说法）。 */
export function coverageEvidenceText(evidence = {}) {
  const covering = evidence && typeof evidence.covering === 'object' ? evidence.covering : {}
  const samples = evidence && typeof evidence.sample_rows === 'object' ? evidence.sample_rows : {}
  const target = [covering.datasource_id, covering.table_name, covering.field_name]
    .filter(value => value !== undefined && value !== null && String(value).trim() !== '')
    .join('.')
  if (!target) return ''
  if (evidence.sample_sets_identical) {
    return t('内容已由 {0} 承载（样本 {1} 行取值完全一致）', [target, samples.source || 0])
  }
  const ratio = Number(evidence.overlap_ratio || 0) * 100
  return t('内容与 {0} 高度重合（样本重合 {1}%：{2}/{3} 行）', [target, Math.round(ratio * 10) / 10, samples.matched || 0, samples.source || 0])
}

/** 按字段键取忽略明细（严格键优先，再退回宽松键，与 isIgnoredSourceField 同口径）。 */
export function resolveIgnoredFieldDetail(detailIndex, { datasourceId = '', tableName = '', fieldName = '', field = {} } = {}) {
  if (!detailIndex || typeof detailIndex.get !== 'function') return null
  const resolvedTable = tableName || field.tableName || field.table_name || ''
  const resolvedField = fieldName || field.fieldName || field.name || field.field_name || field.column_name || ''
  const resolvedDatasource = datasourceId || field.datasourceId || field.datasource_id || ''
  for (const key of sourceFieldDispositionKeys(resolvedTable, resolvedField, resolvedDatasource)) {
    if (detailIndex.has(key)) return detailIndex.get(key)
  }
  return null
}

/**
 * 从 mapping-definitions 原始数据里挑出「被忽略的源字段」键集合（含严格键与宽松键）。
 * **必须在过滤之前调用**：正常化流程会丢掉无目标属性的记录，忽略记录正好属于这一类。
 */
export function buildIgnoredSourceFieldIndex(definitions = []) {
  const index = new Set()
  for (const definition of Array.isArray(definitions) ? definitions : []) {
    if (!definitionIsIgnored(definition)) continue
    for (const field of definitionSourceFields(definition)) {
      for (const key of sourceFieldDispositionKeys(field.tableName, field.fieldName, field.datasourceId)) {
        index.add(key)
      }
    }
  }
  return index
}

/** 字段是否被明确忽略：先按严格键，再退回宽松键（与树的宽松匹配同口径）。 */
export function isIgnoredSourceField(ignoredIndex, { datasourceId = '', tableName = '', fieldName = '', field = {} } = {}) {
  if (!ignoredIndex || typeof ignoredIndex.has !== 'function') return false
  if (field && field.ignored === true) return true
  const resolvedTable = tableName || field.tableName || field.table_name || ''
  const resolvedField = fieldName || field.fieldName || field.name || field.field_name || field.column_name || ''
  const resolvedDatasource = datasourceId || field.datasourceId || field.datasource_id || ''
  return sourceFieldDispositionKeys(resolvedTable, resolvedField, resolvedDatasource)
    .some(key => ignoredIndex.has(key))
}

/** 由字段自带的映射信息推出处置状态（忽略优先于已映射）。 */
export function resolveFieldDisposition({ ignored = false, mappingCount = 0, ontology = '', mappingTargets = '', mappings = [] } = {}) {
  if (ignored) return FIELD_DISPOSITION.ignored
  const mappedByList = Array.isArray(mappings) && mappings.length > 0
  const hasLabel = value => Boolean(value) && value !== DISPOSITION_LABELS[FIELD_DISPOSITION.unmapped]
  if (Number(mappingCount || 0) > 0 || mappedByList || hasLabel(ontology) || hasLabel(mappingTargets)) {
    return FIELD_DISPOSITION.mapped
  }
  return FIELD_DISPOSITION.unmapped
}

export function fieldDispositionLabel(disposition = '') {
  return DISPOSITION_LABELS[String(disposition || '').trim().toLowerCase()] || DISPOSITION_LABELS[FIELD_DISPOSITION.unmapped]
}

export function fieldDispositionTooltip(disposition = '', summary = '', detail = {}) {
  const normalized = String(disposition || '').trim().toLowerCase()
  if (normalized === FIELD_DISPOSITION.ignored) {
    const reason = String((detail && detail.reason) || '').trim()
    const coverage = String((detail && detail.coverageSummary) || '').trim()
    const parts = []
    if (reason) parts.push(t('已忽略：{0}', [reason]))
    else parts.push(t('已忽略：该字段被明确标记为不参与建模'))
    if (coverage) parts.push(t('（重复来源）{0}', [coverage]))
    return t('{0}。点击查看详情。', [parts.join('')])
  }
  if (normalized === FIELD_DISPOSITION.mapped) {
    return summary ? t('已映射：{0}。点击查看映射详情。', [summary]) : t('已映射到本体属性。点击查看映射详情。')
  }
  return t('未映射到本体属性。点击查看待处理问题。')
}

/** 已处置 = 已映射 **或** 已忽略（忽略是字段级处置，不是缺口）。 */
export function isHandledDisposition(disposition = '') {
  const normalized = String(disposition || '').trim().toLowerCase()
  return normalized === FIELD_DISPOSITION.mapped || normalized === FIELD_DISPOSITION.ignored
}

/**
 * 覆盖率口径的唯一实现：**已忽略算已处置，不计入未映射**。
 *
 * 与后端一致（`app/schemas/field_mapping.py` 四态口径、`ontology_mapping_service`
 * 的 `unmapped_fields = max(total - handled, 0)`、`publishing` 的 unhandled 统计）：
 * `coverage_rate = (mapped + ignored + unresolved) / total`。
 * 2026-09-17 用户要求：本体校验工具、覆盖率统计、建模报告必须同一口径。
 */
export function summarizeFieldDispositions(fields = []) {
  const rows = Array.isArray(fields) ? fields : []
  let mapped = 0
  let ignored = 0
  let unmapped = 0
  // 「重复来源」是**已忽略的一个子类**（有数据证据表明内容已被他处承载），
  // 不是第四种处置：它仍计入 handled/ignored，只是让用户看到"这些忽略是有归宿的"。
  let coveredElsewhere = 0
  for (const field of rows) {
    const disposition = String(field?.disposition || '').trim().toLowerCase()
    const isIgnored = disposition === FIELD_DISPOSITION.ignored || field?.ignored === true
    if (isIgnored) {
      ignored += 1
      if (field?.coveredElsewhere === true || field?.coverageEvidence) coveredElsewhere += 1
    }
    else if (disposition === FIELD_DISPOSITION.mapped) mapped += 1
    else if (field?.ontology && field.ontology !== '未映射') mapped += 1
    else if (Number(field?.mappingCount || 0) > 0) mapped += 1
    else unmapped += 1
  }
  const total = rows.length
  const handled = mapped + ignored
  return {
    total,
    mapped,
    ignored,
    coveredElsewhere,
    handled,
    unmapped: Math.max(total - handled, 0),
    rate: total > 0 ? `${Math.round((handled / total) * 100)}%` : '0%',
  }
}
