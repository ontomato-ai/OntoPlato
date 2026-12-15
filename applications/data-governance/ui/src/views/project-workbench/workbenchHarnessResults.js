import { t } from '@/i18n'
function collectWorkbenchItems(value, result) {
  if (Array.isArray(value)) {
    value.forEach(item => collectWorkbenchItems(item, result))
    return result
  }
  if (!value || typeof value !== 'object') return result
  if (Array.isArray(value.sections)) {
    collectWorkbenchItems(value.sections, result)
    return result
  }
  if (Array.isArray(value.items)) {
    collectWorkbenchItems(value.items, result)
    return result
  }
  if (value.trace || value.raw?.trace) result.push(value)
  return result
}

export function workbenchSectionItemCount(sections = []) {
  return collectWorkbenchItems(sections, []).length
}

export function extractHarnessToolResult(sections = [], toolKey = '', startIndex = 0) {
  const expectedToolKey = String(toolKey || '').trim()
  if (!expectedToolKey) return null
  const items = collectWorkbenchItems(sections, []).slice(Math.max(0, Number(startIndex) || 0))
  for (let index = items.length - 1; index >= 0; index -= 1) {
    const item = items[index]
    const trace = item.trace || item.raw?.trace || {}
    if (String(trace.tool_key || '').trim() !== expectedToolKey) continue
    const payload = trace.result_payload ?? item.raw?.result_payload ?? null
    if (!payload || typeof payload !== 'object') continue
    return payload.data && typeof payload.data === 'object' ? payload.data : payload
  }
  return null
}

function sourceMessageId(item = {}) {
  const trace = item.trace || item.raw?.trace || {}
  return String(
    item.sourceMessageId
    || item.source_message_id
    || item.raw?.sourceMessageId
    || item.raw?.source_message_id
    || trace.source_message_id
    || trace.sourceMessageId
    || '',
  ).trim()
}

/**
 * Read a tool result from one exact user execution.  Item-count offsets are
 * unstable because the timeline projection can compact built-in tool events;
 * the persisted source message id is the durable execution boundary.
 */
export function extractHarnessToolResultForMessage(sections = [], toolKey = '', messageId = '') {
  const expectedToolKey = String(toolKey || '').trim()
  const expectedMessageId = String(messageId || '').trim()
  if (!expectedToolKey || !expectedMessageId) return null
  const items = collectWorkbenchItems(sections, [])
  for (let index = items.length - 1; index >= 0; index -= 1) {
    const item = items[index]
    if (sourceMessageId(item) !== expectedMessageId) continue
    const trace = item.trace || item.raw?.trace || {}
    if (String(trace.tool_key || '').trim() !== expectedToolKey) continue
    const payload = trace.result_payload ?? item.raw?.result_payload ?? null
    if (!payload || typeof payload !== 'object') continue
    return payload.data && typeof payload.data === 'object' ? payload.data : payload
  }
  return null
}

export async function waitForHarnessToolResult(
  getSections,
  toolKey,
  messageId,
  { timeoutMs = 8000, intervalMs = 120 } = {},
) {
  const startedAt = Date.now()
  while (Date.now() - startedAt <= timeoutMs) {
    const result = extractHarnessToolResultForMessage(
      typeof getSections === 'function' ? getSections() : getSections,
      toolKey,
      messageId,
    )
    if (result) return result
    await new Promise(resolve => setTimeout(resolve, intervalMs))
  }
  return null
}

function canonicalDataType(value) {
  const type = String(value || '').trim().toLowerCase()
  const aliases = {
    string: 'varchar',
    integer: 'int',
    float: 'double',
    number: 'double',
    datetime: 'timestamp',
    bool: 'boolean',
  }
  return aliases[type] || type
}

function sameIdentity(actual, expected) {
  return String(actual || '').trim().toLocaleLowerCase() === String(expected || '').trim().toLocaleLowerCase()
}

function evidenceLabel(value) {
  if (typeof value === 'string') {
    const text = value.trim()
    if (!text) return ''
    if ((text.startsWith('{') && text.endsWith('}')) || (text.startsWith('[') && text.endsWith(']'))) {
      try {
        const parsed = JSON.parse(text)
        return evidenceLabel(parsed)
      } catch {
        // Keep a human-readable string when an evidence note only resembles JSON.
      }
    }
    if (/^sample:/i.test(text)) return t('来源字段样例：{0}', [text.slice(text.indexOf(':') + 1).trim()])
    if (/^(source[_ -]?field|field):/i.test(text)) return t('来源字段：{0}', [text.slice(text.indexOf(':') + 1).trim()])
    if (/^mapping:/i.test(text)) return t('映射依据：{0}', [text.slice(text.indexOf(':') + 1).trim()])
    return text
  }
  if (!value || typeof value !== 'object') return ''
  const table = String(value.table_name || value.table || value.source_table || '').trim()
  const field = String(value.field_name || value.field || value.source_field || '').trim()
  if (table || field) {
    const path = [table, field].filter(Boolean).join('.')
    const count = Number(value.sample_count ?? value.samples ?? value.row_count)
    return Number.isFinite(count) && count > 0
      ? t('来源字段：{0}（{1} 条样例）', [path, count])
      : t('来源字段：{0}', [path])
  }
  const note = String(value.note || value.description || value.reason || '').trim()
  if (note) return t('依据：{0}', [note])
  const label = String(value.label || value.summary || value.reference || value.reference_id || '').trim()
  return label ? t('依据：{0}', [evidenceLabel(label)]) : t('依据：已记录的属性资料')
}

export function normalizeAttributeContractSuggestionResult(result = {}, context = {}) {
  if (String(result.kind || '') !== 'attribute_contract_suggestion') {
    throw new Error(t('AI 未返回可用的属性设置建议'))
  }
  if (Number(result.ontology_id || 0) !== Number(context.ontologyId || 0)) {
    throw new Error(t('AI 建议所属本体不一致'))
  }
  if (!sameIdentity(result.entity_key, context.entityKey)) {
    throw new Error(t('AI 建议所属对象不一致'))
  }
  if (!sameIdentity(result.attribute_key, context.attributeKey)) {
    throw new Error(t('AI 建议所属属性不一致'))
  }
  if (canonicalDataType(result.data_type) !== canonicalDataType(context.dataType)) {
    throw new Error(t('AI 建议的数据类型与当前属性不一致'))
  }
  if (result.valid !== true) {
    const issues = Array.isArray(result.issues) ? result.issues : []
    throw new Error(issues.map(item => item?.message).filter(Boolean).join('；') || t('AI 建议未通过属性设置检查'))
  }
  if (!result.proposed || typeof result.proposed !== 'object') {
    throw new Error(t('AI 建议缺少经过校验的候选值'))
  }
  return {
    proposed: JSON.parse(JSON.stringify(result.proposed)),
    evidence: (Array.isArray(result.evidence) ? result.evidence : []).map(evidenceLabel).filter(Boolean),
    reason: String(result.reason || t('该建议已通过属性设置检查，仍需用户确认。')),
    confidence: result.confidence == null ? null : Number(result.confidence),
    pending_confirmation: true,
  }
}
