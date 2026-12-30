import { t } from '@/i18n'
const CHECK_LABELS = Object.freeze({
  release_content_integrity: t('发布内容完整性'),
  release_hash_integrity: t('发布内容一致性'),
  version_compatibility: t('版本兼容性'),
  ontology_core: t('对象、关系和属性设置'),
  mapping_coverage: t('来源字段处理情况'),
  mapping_ir: t('映射规则是否可用'),
  mapping_dry_run: t('样例试跑'),
  llm_structuring: t('智能识别结果'),
  aggregated_preview: t('数据预览'),
  source_readiness: t('数据来源准备情况'),
  source_reference: t('数据来源引用情况'),
  target_compatibility: t('同步目标适配情况'),
  publication_plan: t('同步计划'),
})

const CHECK_DESCRIPTIONS = Object.freeze({
  release_content_integrity: t('本体版本、映射规则及其关联信息完整有效。'),
  release_hash_integrity: t('已保存的内容与关联信息保持一致。'),
  version_compatibility: t('版本号与本次本体或映射规则变化相匹配。'),
  ontology_core: t('对象、关系和属性设置完整可用。'),
  mapping_coverage: t('需要发布的属性已找到对应的来源字段。'),
  mapping_ir: t('映射规则能按设置处理来源数据。'),
  mapping_dry_run: t('重要映射规则已用样例试跑。'),
  llm_structuring: t('智能识别结果有明确规则和依据。'),
  aggregated_preview: t('预览可说明样例数据处理情况。'),
  source_readiness: t('数据来源结构和读取权限可用。'),
  source_reference: t('映射引用的数据来源存在且可唯一确定。'),
  target_compatibility: t('同步目标的配置和能力可用。'),
  publication_plan: t('同步计划已关联发布版本并可执行。'),
})

const PROBLEM_TITLES = Object.freeze({
  release_content_integrity: t('发布内容不完整'),
  release_hash_integrity: t('保存内容已发生变化'),
  version_compatibility: t('版本号与内容变化不匹配'),
  ontology_core: t('对象、关系或属性设置不完整'),
  mapping_coverage: t('还有需要处理的来源字段'),
  mapping_ir: t('映射规则还不能处理来源数据'),
  mapping_dry_run: t('映射规则还没有通过样例试跑'),
  llm_structuring: t('智能识别结果还需要补充依据'),
  aggregated_preview: t('数据预览存在待处理项'),
  source_readiness: t('数据来源尚未准备好'),
  source_reference: t('数据来源引用有误'),
  target_compatibility: t('同步目标尚未准备好'),
  publication_plan: t('同步计划尚未就绪'),
})

const PROBLEM_RECOMMENDATIONS = Object.freeze({
  release_content_integrity: t('补齐缺失的本体内容或映射规则后重新检查。'),
  release_hash_integrity: t('重新保存待提交版本，确保内容与当前关联信息一致。'),
  version_compatibility: t('根据本次内容变化调整版本号后重新创建待提交版本。'),
  ontology_core: t('补齐对象、属性或关系定义后重新检查。'),
  mapping_coverage: t('为必要属性补充来源字段映射后重新检查。'),
  mapping_ir: t('打开对应映射规则，按提示补齐或修正规则后重新检查。'),
  mapping_dry_run: t('用样例试跑对应映射规则，按失败原因修正规则或数据后再检查。'),
  llm_structuring: t('补充明确的识别规则或事实依据后重新检查。'),
  aggregated_preview: t('检查预览中的失败数据，修正规则后重新生成预览。'),
  source_readiness: t('恢复数据来源连接或读取权限后重新检查。'),
  source_reference: t('修正映射引用的数据来源或表名后重新检查。'),
  target_compatibility: t('补齐同步目标配置并确认目标能力后重新检查。'),
  publication_plan: t('补齐同步范围和目标配置后重新生成同步计划。'),
})

const ROOT_CAUSE_PRESENTATIONS = Object.freeze({
  bound_preview_missing: Object.freeze({
    title: t('该版本尚无匹配的输出预览'),
    fact: t('目标格式尚待核验。映射规则的试跑记录单独展示。'),
    recommendation: t('需要检查目标字段格式时，可按此版本生成数据预览。'),
  }),
  mapping_ir_missing: Object.freeze({
    title: t('映射规则还缺少必要的转换步骤'),
    fact: t('这条映射还不能按当前设置处理来源数据。'),
    recommendation: t('打开对应映射规则，补上缺少的转换步骤并保存，然后重新检查。'),
  }),
  mapping_rule_dry_run_required: Object.freeze({
    title: t('映射规则还没有用样例试跑'),
    fact: t('目前还不能确认这条映射处理真实数据时是否正确。'),
    recommendation: t('打开对应映射规则，用样例试跑转换结果，通过后重新检查发布条件。'),
  }),
  relationship_materialization_not_validated: Object.freeze({
    title: t('还没有确认这条关系能否连接'),
    fact: t('目前没有通过来源数据确认两端对象能否按当前设置连起来。'),
    recommendation: t('运行来源关系校验，查看样本中的端点和连接结果。修改定义后可重新校验。'),
  }),
  relationship_materialization_driver_missing: Object.freeze({
    // 用户无需指定关系数据来自哪张表；系统根据补齐的连接字段判断。
    title: t('关系连接字段还没填全'),
    fact: t('连接信息不完整，系统还不能判断从哪张来源表读取关系数据。'),
    recommendation: t('打开这条关系，补齐连接字段（源表.源字段 = 目标表.目标字段），然后重新检查。'),
  }),
})

const SEVERITY_LABELS = Object.freeze({
  fatal: t('必须处理'),
  error: t('需处理'),
  warning: t('提醒'),
  info: t('提示'),
})

const STATUS_LABELS = Object.freeze({
  passed: t('通过'),
  failed: t('未通过'),
  skipped: t('未完成'),
})

const QUALITY_LABELS = Object.freeze({
  passed: t('检查通过'),
  waiver_required: t('需要风险豁免'),
  released_with_waiver: t('已带风险发布'),
  blocked: t('暂无法发布'),
  failed: t('检查未通过'),
  pending: t('等待检查'),
  validating: t('检查中'),
  not_evaluated: t('等待检查'),
})

function normalized(value) {
  return String(value || '').trim().toLowerCase()
}

export function releaseCheckKey(finding = {}) {
  return normalized(finding?.check_key) || normalized(finding?.category) || 'other'
}

export function releaseCheckLabel(finding = {}) {
  const key = releaseCheckKey(finding)
  if (CHECK_LABELS[key]) return CHECK_LABELS[key]
  return String(finding?.category || '').trim() || t('检查项')
}

export function releaseCheckDescription(finding = {}) {
  const key = releaseCheckKey(finding)
  if (CHECK_DESCRIPTIONS[key]) return CHECK_DESCRIPTIONS[key]
  return String(finding?.principle?.description || finding?.principle_description || '').trim() || t('请查看检查结果。')
}

export function releaseSeverityLabel(value) {
  return SEVERITY_LABELS[normalized(value)] || t('提示')
}

export function releaseStatusLabel(value) {
  return STATUS_LABELS[normalized(value)] || t('待处理')
}

export function releaseQualityLabel(value) {
  return QUALITY_LABELS[normalized(value)] || t('等待检查')
}

export function isReleaseProblemFinding(finding = {}) {
  return ['failed', 'skipped'].includes(normalized(finding?.status))
}

const RESULT_FIELD_LABELS = Object.freeze({
  status: t('状态'),
  issue_count: t('发现问题数'),
  issueCount: t('发现问题数'),
  matched_count: t('匹配数量'),
  matchedCount: t('匹配数量'),
  row_count: t('数据行数'),
  rowCount: t('数据行数'),
})

const RESULT_TEXT_FIELDS = Object.freeze([
  'message',
  'summary',
  'reason',
  'description',
  'detail',
])

function formatResultValue(value, key = '') {
  if (value === null || value === undefined || value === '') return ''
  if (typeof value === 'boolean') return value ? t('是') : t('否')
  if (typeof value === 'number') return Number.isFinite(value) ? String(value) : ''
  if (Array.isArray(value)) return value.map(item => formatResultValue(item, key)).filter(Boolean).join('、')
  if (typeof value === 'object') return ''
  if (key === 'status') return releaseStatusLabel(value)
  return String(value).trim()
}

export function releaseEvidenceSummary(value) {
  if (value === null || value === undefined || value === '') return ''
  if (typeof value === 'string') return value.trim()
  if (typeof value === 'number' || typeof value === 'boolean') return String(value)
  if (Array.isArray(value)) return value.map(releaseEvidenceSummary).filter(Boolean).join('；')
  if (typeof value !== 'object') return ''
  for (const key of ['label', 'title', 'name', 'summary', 'description', 'path', 'ref', 'reference', 'source_field']) {
    const text = formatResultValue(value[key], key)
    if (text) return text
  }
  return t('已关联依据')
}

export function releaseResultSummary(value) {
  if (value === null || value === undefined || value === '') return '-'
  if (typeof value === 'string') return value.trim() || '-'
  if (typeof value === 'number' || typeof value === 'boolean') return formatResultValue(value)
  if (Array.isArray(value)) return value.map(releaseResultSummary).filter(Boolean).join('；') || '-'
  if (typeof value !== 'object') return '-'

  for (const key of RESULT_TEXT_FIELDS) {
    const text = formatResultValue(value[key], key)
    if (text) return text
  }
  const entries = Object.entries(value)
    .filter(([key]) => Object.prototype.hasOwnProperty.call(RESULT_FIELD_LABELS, key))
    .map(([key, item]) => {
      const text = formatResultValue(item, key)
      return text ? `${RESULT_FIELD_LABELS[key]}：${text}` : ''
    })
    .filter(Boolean)
  return entries.join('；') || t('已记录检查结果')
}

function usefulSummary(value) {
  const summary = releaseResultSummary(value)
  return ['-', t('已记录检查结果')].includes(summary) ? '' : summary
}

function releaseRootCauseCode(finding = {}) {
  return normalized(
    finding?.actual_result?.code
    || finding?.result?.actual?.code
    || finding?.skip_reason_code,
  )
}

function cleanBusinessText(value) {
  return String(value || '')
    .replace(/可执行映射规则/gi, '转换步骤')
    .replace(/ready\/?published/gi, '可执行')
    .replace(/ready/gi, '可执行')
    .replace(/预检/g, '检查')
    .trim()
}

function humanizeMappingId(value) {
  const raw = String(value || '').trim().replace(/^(map|llm|identity)_/i, '')
  if (!raw) return ''
  const parts = raw.split('_').filter(Boolean)
  const classIndexes = parts
    .map((part, index) => (/^[A-Z][A-Za-z0-9]*$/.test(part) ? index : -1))
    .filter(index => index > 0)
  const targetIndex = classIndexes.length > 1
    ? classIndexes[classIndexes.length - 2]
    : classIndexes[0]
  if (Number.isInteger(targetIndex) && targetIndex > 0) {
    const source = parts.slice(0, targetIndex).join('_')
    const destination = [parts[targetIndex], parts.slice(targetIndex + 1).join('_')]
      .filter(Boolean)
      .join('.')
    return `${source} → ${destination}`
  }
  return parts.join(' / ')
}

function aggregatedPreviewFact(finding = {}) {
  const result = finding?.actual_result && typeof finding.actual_result === 'object'
    ? finding.actual_result
    : {}
  const missing = Number(result.missing_rule_count || 0)
  const failed = Number(result.failed_cell_count || 0)
  const ignored = Number(result.ignored_field_count || 0)
  const tables = Number(result.table_count || 0)
  const rows = Number(result.row_count || 0)
  const issues = [
    missing ? t('{0} 条映射规则尚未完成', [missing]) : '',
    failed ? t('{0} 个样例值处理失败', [failed]) : '',
  ].filter(Boolean)
  const notes = [
    ignored ? t('{0} 个技术字段已明确忽略，不参与映射', [ignored]) : '',
  ].filter(Boolean)
  const scope = [tables ? t('{0} 张表', [tables]) : '', rows ? t('{0} 行样例数据', [rows]) : ''].filter(Boolean).join('、')
  if (!issues.length) return ''
  return t('{0}{1}{2}。', [issues.join('；'), scope ? t('；本次预览包含 {0}', [scope]) : '', notes.length ? `；${notes.join('；')}` : ''])
}

/**
 * 映射覆盖问题的表/字段明细（来自候选收集 blocker 的 details）：
 * 列出未处置表与字段示例，供用户直接定位处理。
 */
function mappingCoverageEvidenceLines(finding = {}) {
  const details = finding?.actual_result && typeof finding.actual_result === 'object'
    ? finding.actual_result.details
    : {}
  if (!details || typeof details !== 'object') return []
  const lines = []
  const tables = Array.isArray(details.unhandled_tables) ? details.unhandled_tables : []
  for (const item of tables.slice(0, 5)) {
    const name = String(item?.table_name || '').trim()
    const count = Number(item?.unhandled_field_count || 0)
    if (name && count > 0) lines.push(t('{0}：{1} 个字段未处置', [name, count]))
  }
  const examples = (Array.isArray(details.missing_field_examples) ? details.missing_field_examples : [])
    .slice(0, 8)
    .map(item => [item?.table_name, item?.field_name].filter(value => String(value || '').trim()).join('.'))
    .filter(Boolean)
  if (examples.length) lines.push(t('示例：{0}', [examples.join('、')]))
  return lines
}

/**
 * 判断发布检查问题是否有可用的页面定位入口。
 * 与 ProjectWorkbench.handleValidationFindingLocate 的分发条件保持一致：
 * 没有目标类型、对象定位或动作入口的问题不再渲染“定位”按钮。
 */
export function hasLocatableValidationFindingTarget(finding = {}) {
  const target = {
    ...(finding?.target_ref && typeof finding.target_ref === 'object' ? finding.target_ref : {}),
    ...(finding?.action_payload && typeof finding.action_payload === 'object' ? finding.action_payload : {}),
  }
  const actionKey = String(finding?.action_key || '').toLowerCase()
  const targetType = String(target.target_type || target.targetType || '').toLowerCase()
  if (actionKey.includes('target') || actionKey.includes('sync') || actionKey.includes('publication') || targetType === 'target') return true
  if (actionKey.includes('preview') || actionKey.includes('sample') || targetType === 'preview' || targetType === 'sample') return true
  if (actionKey.includes('mapping') || actionKey.includes('rule') || targetType === 'mapping' || targetType === 'mapping_rule') return true
  if (['object', 'attribute', 'relation', 'relationship'].includes(targetType)) return true
  return Boolean(target.class_name || target.className || target.entity_key || target.entityKey)
}

export function releaseTargetSummary(finding = {}) {
  const target = finding?.target_ref && typeof finding.target_ref === 'object'
    ? finding.target_ref
    : {}
  const sourceTable = String(target.table_name || target.table || '').trim()
  const sourceField = String(target.field_name || target.source_field || '').trim()
  const targetObject = String(target.target_object || target.class_alias || target.class_name || '').trim()
  const targetField = String(target.target_field || target.attribute_alias || target.attribute_name || '').trim()
  const source = [sourceTable, sourceField].filter(Boolean).join('.')
  const destination = [targetObject, targetField].filter(Boolean).join('.')
  if (source && destination) return `${source} → ${destination}`
  if (source || destination) return source || destination
  for (const key of ['label', 'title', 'name']) {
    const label = String(target[key] || '').trim()
    if (label) return label
  }
  const mappingId = String(target.mapping_definition_id || '').trim()
  if (!mappingId) return ''
  const readable = humanizeMappingId(mappingId)
  return readable ? t('映射规则：{0}', [readable]) : ''
}

/**
 * 检查发现对应的具体对象标识（关系 / 对象 / 属性的键名）。
 *
 * 为什么需要：后端把「是哪一条」写在 `actual_result.message` 里
 * （如「关系 service_order_references_order_snapshot 的 source_backed 物化状态为 blocked…」），
 * 而通用根因文案会把它盖掉 —— 同一个根因的多条发现因此长得**一模一样**：
 * 实测 4 张卡片标题、正文、建议全同，用户根本分不清各自对应谁（2026-10-09 截图）。
 * 这里只抽**技术标识**（英文/数字/下划线等），类型由卡片标题表达，
 * 不会把中文前缀带进其它语言界面；抽不到就返回空，不臆造。
 */
const FINDING_SUBJECT_PATTERN = /(?:关系|对象|属性|字段|表|映射规则|接口|视图)\s*[「“"']?([A-Za-z][A-Za-z0-9_$.-]{2,79})/

export function releaseFindingSubject(finding = {}) {
  const actual = finding?.actual_result
  const message = actual && typeof actual === 'object' ? String(actual.message || '') : ''
  const haystack = message || String(finding?.skip_reason || '') || String(finding?.recommendation || '')
  const matched = FINDING_SUBJECT_PATTERN.exec(haystack)
  return matched ? matched[1] : ''
}

/**
 * 明细开头若重复了「对象标识」那一段，就去掉它。
 * 卡片标题行已经把标识以 chip 形式给出，明细再复述一遍只是啰嗦（用户不喜欢重复文案）；
 * 只有标识**确实出现在标题行**（即没有结构化映射目标）时才做这个裁剪。
 */
function stripRepeatedSubject(detail, subject) {
  if (!detail || !subject) return detail
  const escaped = subject.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
  const pattern = new RegExp(`^(?:关系|对象|属性|字段|表|映射规则|接口|视图)\\s*[「“"']?${escaped}[」”"']?\\s*的?\\s*`)
  return pattern.test(detail) ? detail.replace(pattern, '').trim() : detail
}

export function releaseProblemPresentation(finding = {}) {
  const key = releaseCheckKey(finding)
  const status = normalized(finding.status)
  const rootCause = ROOT_CAUSE_PRESENTATIONS[releaseRootCauseCode(finding)]
  // 明细（后端原话）与通用根因文案分开取：根因文案是「这一类问题」的说法，
  // 具体是哪一条（关系/对象/字段名）只在明细里，不能丢（见 releaseFindingSubject 注释）。
  const actualDetail = cleanBusinessText(usefulSummary(finding.actual_result || finding.result?.actual))
  const evidence = (Array.isArray(finding.evidence_refs) ? finding.evidence_refs : [])
    .map(releaseEvidenceSummary)
    .filter(item => item && item !== '已关联依据')
    .filter((item, index, items) => items.indexOf(item) === index)
    .slice(0, 3)
  const coverageLines = key === 'mapping_coverage' ? mappingCoverageEvidenceLines(finding) : []
  const blockers = []
  if (finding.blocks_version_publish) blockers.push(t('阻止发布'))
  if (finding.blocks_data_sync) blockers.push(t('阻止数据同步'))

  const fact = rootCause?.fact || (key === 'aggregated_preview' ? aggregatedPreviewFact(finding) : '')
    || actualDetail
    || cleanBusinessText(String(finding.skip_reason || '').trim())
    || (status === 'skipped' ? t('这项检查还没有完成。') : t('这项检查还没有通过。'))

  const target = releaseTargetSummary(finding)
  const subject = releaseFindingSubject(finding)

  return {
    title: rootCause?.title || PROBLEM_TITLES[key] || t('{0}{1}', [releaseCheckLabel(finding), status === 'skipped' ? t('尚未完成') : t('未通过')]),
    target,
    fact,
    // 只有和通用文案不同才重复展示，避免同一句话出现两次
    detail: actualDetail && actualDetail !== fact
      ? (target ? actualDetail : stripRepeatedSubject(actualDetail, subject))
      : '',
    recommendation: rootCause?.recommendation || cleanBusinessText(finding.recommendation)
      || PROBLEM_RECOMMENDATIONS[key]
      || t('按上方说明处理后，再重新检查。'),
    evidence: [...evidence, ...coverageLines].slice(0, 8),
    blockers,
  }
}

function severityRank(value) {
  return { fatal: 4, error: 3, warning: 2, info: 1 }[normalized(value)] || 0
}

export function compactReleaseProblemFindings(findings = []) {
  const groups = new Map()
  for (const finding of Array.isArray(findings) ? findings : []) {
    if (!isReleaseProblemFinding(finding)) continue
    const target = finding?.target_ref && typeof finding.target_ref === 'object' ? finding.target_ref : {}
    const targetKey = String(
      target.mapping_definition_id
      || releaseTargetSummary(finding)
      || target.finding_index
      || finding.id
      || finding.finding_hash
      || '',
    )
    const causeKey = releaseRootCauseCode(finding) || releaseCheckKey(finding)
    const groupKey = `${targetKey}::${causeKey}`
    const current = groups.get(groupKey)
    if (!current) {
      groups.set(groupKey, {
        ...finding,
        merged_finding_ids: finding.id ? [Number(finding.id)] : [],
      })
      continue
    }
    const mergedIds = finding.id
      ? [...current.merged_finding_ids, Number(finding.id)]
      : current.merged_finding_ids
    groups.set(groupKey, {
      ...current,
      severity: severityRank(finding.severity) > severityRank(current.severity)
        ? finding.severity
        : current.severity,
      waivable: Boolean(current.waivable && finding.waivable),
      blocks_version_publish: Boolean(current.blocks_version_publish || finding.blocks_version_publish),
      blocks_data_sync: Boolean(current.blocks_data_sync || finding.blocks_data_sync),
      action_key: current.action_key || finding.action_key,
      action_payload: current.action_payload || finding.action_payload,
      merged_finding_ids: mergedIds,
    })
  }
  return Array.from(groups.values())
}
