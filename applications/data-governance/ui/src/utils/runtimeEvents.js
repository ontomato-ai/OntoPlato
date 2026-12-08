import { parseAppTimestamp } from './time.js'
import {
  BUILTIN_RUNTIME_TOOL_KEYS as builtinRuntimeToolKeys,
  CANONICAL_EVENT_TYPES as canonicalEventTypes,
  MEMORY_RUNTIME_TOOL_KEYS as memoryRuntimeToolKeys,
} from '../api/runtimeEventCatalog.js'
import { t } from '@/i18n'


export function normalizeRuntimeTimestamp(value, fallback = Date.now()) {
  return parseAppTimestamp(value, fallback)
}

// The event vocabulary is generated from the backend catalog
// (backend/services/ai_runtime/runtime_event_catalog.py) via
// backend/scripts/build_runtime_contract.py — do not edit the values here.
const CANONICAL_EVENT_TYPES = new Set(canonicalEventTypes)
const BUILTIN_RUNTIME_TOOL_KEYS = new Set(builtinRuntimeToolKeys)
const MEMORY_RUNTIME_TOOL_KEYS = new Set(memoryRuntimeToolKeys)

export function dedupeActionLinks(links = []) {
  const seen = new Set()
  const result = []
  for (const link of Array.isArray(links) ? links : []) {
    if (!link?.label || !link?.route) continue
    const key = JSON.stringify({
      type: link.type || 'navigate',
      label: link.label,
      route: link.route,
      context: link.context || {},
    })
    if (seen.has(key)) continue
    seen.add(key)
    result.push(link)
  }
  return result
}

function shouldFilterInternalMessage(content) {
  if (!content || typeof content !== 'string') return false
  return [
    /工具、能力、模型.*不应直接显示/,
    /^system:/i,
    /^internal:/i,
    /\[内部指令\]/,
    /\[INTERNAL\]/i,
    /已匹配.*能力/,
    /已匹配.*规则/,
    /命中.*skill/i,
    /命中.*rule/i,
    /matched.*skill/i,
    /matched.*rule/i,
  ].some((pattern) => pattern.test(content))
}

function isAssistantMessageFragment(content) {
  const raw = content === null || content === undefined ? '' : String(content)
  if (raw === '') return true
  const value = raw.trim()
  return value === '{' || value === '}' || value === '[' || value === ']'
}

function runtimeTextValue(value, { allowTruncatedPreview = true } = {}) {
  if (typeof value === 'string') return value
  if (typeof value === 'number' || typeof value === 'boolean') return String(value)
  if (Array.isArray(value)) {
    return value
      .map((item) => runtimeTextValue(item, { allowTruncatedPreview }))
      .filter(Boolean)
      .join('')
  }
  if (!value || typeof value !== 'object') return ''
  for (const key of ['text', 'content', 'delta', 'message', 'assistant_message', 'response', 'reply']) {
    const text = runtimeTextValue(value[key], { allowTruncatedPreview })
    if (text) return text
  }
  if (allowTruncatedPreview && value.truncated === true && typeof value.preview === 'string') {
    return value.preview
  }
  return ''
}

function firstTextValue(...values) {
  for (const value of values) {
    const text = runtimeTextValue(value)
    if (text) return text
  }
  return ''
}

function firstContractTextValue(...values) {
  for (const value of values) {
    const text = runtimeTextValue(value, { allowTruncatedPreview: false })
    if (text) return text
  }
  return ''
}

function baseTimelineItem(evt, options = {}) {
  const eventType = evt.event_type
  const messageId = options.messageId || evt.message_id || 'runtime'
  const sourceMessageId = evt.source_message_id || evt.message_id || options.sourceMessageId || ''
  const index = options.index ?? evt.sequence ?? 0
  const stableEventKey = evt.event_id || evt.id || ''
  const idDiscriminator = evt.event_id || evt.group_id || `${eventType || 'event'}-${index}`
  /**
   * 子 Agent 生命周期（started/completed/failed/cancelled）必须落在**同一条**条目上：
   * `subagent_id` 就是派发它的 `task` 调用 id，用它当稳定键，`mergeRuntimeTimelineItems`
   * 才能把「已启动(running)」与「已完成」合成一行。
   * 否则两条各成一条 —— 「已启动」那条永远转圈，而旁边还有一条「已完成」
   * （真机 2026-10-15：用户看到"子 agent 都完成了，对话流里还在转圈"）。
   */
  const subagentId = String(evt.subagent_id || '').trim()
  const isSubagentLifecycle = eventType === 'subagent_started'
    || eventType === 'subagent_completed'
    || eventType === 'subagent_failed'
    || eventType === 'subagent_cancelled'
  const normalizedDisplay = normalizeRuntimeDisplay(evt.display || evt.structured_payload?.display || undefined, eventType)
  /**
   * 子 Agent 生命周期还要给一个**稳定 display_key**：`mergeRuntimeTimelineItems` 的键
   * 优先级是 display_key → group_id → event_id → id，而 started/completed 的 event_id
   * 天然不同，所以只改 id 不够（真机验证过：仍各成一条，"已启动"永远转圈）。
   * 这里按 `subagent_id`（= 派发它的 task 调用 id）补键，后端已给 display_key 时不覆盖。
   */
  const display = isSubagentLifecycle && subagentId && !normalizedDisplay.display_key
    ? { ...normalizedDisplay, display_key: `subagent-${subagentId}`, operation: normalizedDisplay.operation || 'upsert' }
    : normalizedDisplay
  const parentMessageId = evt.parent_message_id || sourceMessageId

  return {
    id: `runtime-event-${messageId}-${isSubagentLifecycle && subagentId ? `subagent-${subagentId}` : idDiscriminator}`,
    eventId: stableEventKey,
    subagentId,
    groupId: evt.group_id || '',
    event_type: eventType,
    event_index: evt.event_index ?? evt.sequence ?? index,
    display,
    sequence: Number.isFinite(Number(evt.sequence)) ? Number(evt.sequence) : index,
    timestamp: normalizeRuntimeTimestamp(
      evt.created_at || evt.timestamp || evt.started_at || evt.finished_at,
      normalizeRuntimeTimestamp(options.fallbackTimestamp, Date.now()),
    ),
    durationMs: evt.duration_ms ?? evt.durationMs,
    progressPercent: evt.progress_percent ?? evt.progressPercent,
    estimatedRemainingMs: evt.estimated_remaining_ms ?? evt.estimatedRemainingMs,
    stepIndex: evt.step_index ?? evt.stepIndex,
    stepTotal: evt.step_total ?? evt.stepTotal,
    status: evt.status,
    sourceMessageId,
    source_message_id: sourceMessageId,
    parent_message_id: parentMessageId,
    model_request_id: evt.model_request_id || '',
    diagnostic_id: evt.diagnostic_id || '',
    state: evt.state || display.state || '',
    phase: evt.phase || '',
    attempt: evt.attempt,
    max_attempts: evt.max_attempts,
    retry_count: evt.retry_count,
    max_retries: evt.max_retries,
    retryable: evt.retryable,
    reason: evt.reason,
    root_trace_id: evt.root_trace_id || '',
    agent_run_id: evt.agent_run_id || '',
    // 排查 ID（用户 2026-10-29）：后端 display 投影显式补的 debug_trace_id
    // （root_trace_id / agent_run_id 会被用户可见清洗剔除，这里只透传这个白名单字段）。
    debug_trace_id: evt.debug_trace_id || '',
    action_links: dedupeActionLinks(evt.action_links || []),
    artifacts: normalizeArtifactList(firstNonEmptyList(
      evt.artifacts,
      evt.structured_payload?.artifacts,
      evt.result_payload?.artifacts,
      evt.result_payload?.data?.artifacts,
      evt.result?.artifacts,
      evt.result?.data?.artifacts,
      evt.data?.artifacts,
    )),
    files: normalizeList(evt.files || evt.attachments || evt.structured_payload?.files || evt.structured_payload?.attachments),
    upload_batch_id: evt.upload_batch_id || evt.batch_id || evt.structured_payload?.upload_batch_id,
    debug: evt.debug || evt.structured_payload?.debug,
    trace: normalizeRuntimeTrace(evt),
  }
}

function normalizeRuntimeTrace(evt) {
  const raw = evt.trace && typeof evt.trace === 'object' ? { ...evt.trace } : {}
  if (evt.args && typeof evt.args === 'object') raw.args = evt.args
  if (evt.result_payload && typeof evt.result_payload === 'object') raw.result_payload = evt.result_payload
  if (evt.data && typeof evt.data === 'object') raw.data = evt.data
  if (evt.error) raw.error = evt.error
  if (evt.subagent && typeof evt.subagent === 'object') raw.subagent = evt.subagent
  for (const key of [
    'tool_key',
    'display_tool_key',
    'tool_call_id',
    'agent_key',
    'agent_role',
    'agent_run_id',
    'stdout',
    'stderr',
    'exit_code',
    'execution_time_ms',
    'created_files',
  ]) {
    if (evt[key] !== undefined && raw[key] === undefined) raw[key] = evt[key]
  }
  return raw
}

function normalizeList(value) {
  return Array.isArray(value) ? value : []
}

function normalizeSuggestedNextQuestions(value) {
  const rawItems = Array.isArray(value) ? value : []
  const seen = new Set()
  const result = []
  for (const item of rawItems) {
    const text = typeof item === 'string'
      ? item
      : item?.question || item?.prompt || item?.label || item?.title || ''
    const normalized = String(text || '').replace(/\s+/g, ' ').trim()
    if (!normalized || seen.has(normalized)) continue
    seen.add(normalized)
    result.push(normalized)
    if (result.length >= 4) break
  }
  return result
}

function firstNonEmptyList(...values) {
  for (const value of values) {
    if (Array.isArray(value) && value.length) return value
  }
  return []
}

function normalizeArtifactList(value) {
  const seen = new Set()
  const result = []
  for (const artifact of normalizeList(value)) {
    if (!artifact || typeof artifact !== 'object') continue
    const label = String(artifact.title || artifact.file_name || artifact.name || artifact.artifact_type || '').trim()
    const key = JSON.stringify({
      id: artifact.artifact_id || artifact.id || '',
      label,
      url: artifact.download_url || artifact.preview_url || '',
    })
    if (seen.has(key)) continue
    seen.add(key)
    result.push(artifact)
  }
  return result
}

function normalizeRuntimeDisplay(display, eventType = '') {
  const raw = display && typeof display === 'object' ? display : {}
  const blockKind = raw.block_kind || (
    eventType === 'display_tool_step' ? 'tool'
      : eventType === 'display_model_request' ? 'model_request'
        : eventType === 'display_artifact' ? 'artifact'
          : eventType === 'display_file_context' ? 'file'
      : eventType === 'artifact_created' ? 'artifact'
          : eventType === 'waiting_user_input' ? 'interaction'
            : eventType === 'error' ? 'error'
              : 'state'
  )
  const domains = normalizeDisplayDomains(raw)
  return {
    ...raw,
    block_kind: blockKind,
    presentation_kind: raw.presentation_kind || defaultPresentationKind(blockKind, eventType),
    capability_domain: domains.capability_domain,
    business_domain: domains.business_domain,
    display_tags: domains.display_tags,
  }
}

function normalizeToolKey(evt = {}) {
  return String(evt.tool_key || evt.tool_name || evt.name || evt.display_tool_key || '').trim()
}

function isBuiltinRuntimeToolEvent(evt = {}, display = {}) {
  const toolKey = normalizeToolKey(evt)
  const presentationKind = String(display.presentation_kind || evt.presentation_kind || '').trim()
  return BUILTIN_RUNTIME_TOOL_KEYS.has(toolKey)
    || MEMORY_RUNTIME_TOOL_KEYS.has(toolKey)
    || presentationKind === 'file_read'
    || presentationKind === 'file_write'
    || presentationKind === 'code_execution'
}

function compactBuiltinToolTitle(evt = {}, display = {}) {
  const toolKey = normalizeToolKey(evt)
  const title = String(display.title || evt.title || '').trim()
  if (toolKey === 'retain') return t('保存记忆')
  if (toolKey === 'recall' || toolKey === 'search_memory') return t('读取记忆')
  if (toolKey === 'read_file' || title === '读取文件') {
    const skillName = skillNameFromPath(readFilePathFromEvent(evt))
    if (skillName) return t('加载 Skill：{0}', [skillName])
    return t('读取文件')
  }
  if (toolKey === 'write_file' || toolKey === 'edit_file' || title === '写入文件') return t('更新文件')
  if (toolKey === 'ls' || toolKey === 'glob' || title === '列出文件') return t('查看文件')
  if (toolKey === 'grep' || toolKey === 'search_file') return t('搜索文件')
  if (toolKey === 'execute' || toolKey === 'shell' || toolKey === 'bash' || toolKey === 'python') return t('执行命令')
  return title || t('内部步骤')
}

function compactBuiltinToolSummary(evt = {}, display = {}) {
  if (isReadFileEvent(evt, display)) return compactReadFileSummary(evt, display)
  const toolKey = normalizeToolKey(evt)
  const status = String(evt.status || '').trim()
  const rawSummary = firstTextValue(display.summary, evt.summary, evt.message).trim()
  if (MEMORY_RUNTIME_TOOL_KEYS.has(toolKey)) {
    if (status === 'running') return toolKey === 'retain' ? t('正在保存记忆') : t('正在读取记忆')
    if (status === 'failed' || status === 'error') return toolKey === 'retain' ? t('记忆步骤已结束') : t('记忆读取步骤已结束')
    if (toolKey === 'retain') return t('记忆已保存')
    return t('记忆已读取')
  }
  if ((status === 'failed' || status === 'error') && rawSummary && !looksLikeFileContent(rawSummary)) {
    return neutralToolCompletionSummary(evt, display)
  }
  if (toolKey === 'ls' || toolKey === 'glob') {
    if (status === 'running') return t('正在查看文件')
    if (status === 'failed' || status === 'error') return t('查看文件步骤已结束')
    return t('文件列表已查看')
  }
  if (toolKey === 'grep' || toolKey === 'search_file') {
    if (status === 'running') return t('正在搜索文件')
    if (status === 'failed' || status === 'error') return t('搜索文件步骤已结束')
    return t('文件搜索完成')
  }
  if (toolKey === 'write_file' || toolKey === 'edit_file') {
    if (status === 'running') return t('正在更新文件')
    if (status === 'failed' || status === 'error') return t('更新文件步骤已结束')
    return t('文件已更新')
  }
  if (toolKey === 'execute' || toolKey === 'shell' || toolKey === 'bash' || toolKey === 'python') {
    if (status === 'running') return t('正在执行命令')
    if (status === 'failed' || status === 'error') return t('命令执行已结束')
    return t('命令执行完成')
  }
  return t('内部步骤已完成')
}

function neutralToolCompletionSummary(evt = {}, display = {}) {
  const title = String(display.title || evt.title || '').trim()
  if (title && title !== '内部步骤') return t('{0}已结束', [title])
  return t('内部步骤已结束')
}

function normalizeDisplayDomains(raw) {
  const defaults = new Set(['通用执行', '通用数据治理', '平台工具'])
  const values = [
    raw.capability_domain,
    raw.business_domain,
    ...(Array.isArray(raw.display_tags) ? raw.display_tags : []),
  ]
    .map((value) => String(value || '').trim())
    .filter(Boolean)

  const tags = []
  const seen = new Set()
  for (const value of values) {
    if (defaults.has(value) && values.some((item) => !defaults.has(item))) continue
    if (seen.has(value)) continue
    seen.add(value)
    tags.push(value)
  }

  const capability = String(raw.capability_domain || '').trim()
  const business = String(raw.business_domain || '').trim()
  return {
    capability_domain: capability || (tags[0] || ''),
    business_domain: business && business !== capability ? business : '',
    display_tags: tags,
  }
}

function defaultPresentationKind(blockKind, eventType = '') {
  if (blockKind === 'model_request' || eventType === 'display_model_request') return 'model_request'
  if (blockKind === 'artifact' || eventType === 'artifact_created') return 'artifact'
  if (blockKind === 'file') return 'file'
  if (blockKind === 'process') return 'search'
  if (blockKind === 'interaction') return 'user_input'
  if (blockKind === 'error') return 'validation'
  if (blockKind === 'skill') return 'context'
  if (blockKind === 'subagent') return 'delegation'
  if (blockKind === 'tool') return 'external'
  return 'state'
}

function displayToolStepSummary(evt) {
  const display = evt.display && typeof evt.display === 'object' ? evt.display : {}
  // P1-3c: the backend projection is authoritative. A precomputed display
  // payload already carries the final title/summary; render it verbatim.
  if (display.precomputed) return display.summary || evt.summary || evt.message || t('工具执行完成')
  if (isBuiltinRuntimeToolEvent(evt, display)) return compactBuiltinToolSummary(evt, display)
  const status = String(evt.status || '').trim()
  if (status === 'failed' || status === 'error') return neutralToolCompletionSummary(evt, display)
  return display.summary || evt.summary || evt.message || t('工具执行完成')
}

function isReadFileEvent(evt, display = {}) {
  const presentationKind = String(display.presentation_kind || evt.presentation_kind || '').trim()
  const title = String(display.title || evt.title || '').trim()
  const toolKey = String(evt.tool_key || evt.tool_name || evt.name || '').trim()
  return presentationKind === 'file_read' || toolKey === 'read_file' || title === '读取文件'
}

function compactReadFileSummary(evt, display = {}) {
  const rawSummary = firstTextValue(display.summary, evt.summary, evt.message).trim()
  const status = String(evt.status || '').trim()
  const skillName = skillNameFromPath(readFilePathFromEvent(evt))
  if (status === 'running') {
    if (skillName) return t('正在加载 Skill：{0}', [skillName])
    return rawSummary && !looksLikeFileContent(rawSummary) ? rawSummary : t('正在读取文件')
  }
  if (status === 'failed' || status === 'error') {
    return skillName ? t('加载 Skill 步骤已结束：{0}', [skillName]) : t('读取文件步骤已结束')
  }
  if (skillName) return t('已加载 Skill：{0}', [skillName])
  const fileName = fileNameFromPath(readFilePathFromEvent(evt))
  if (fileName) return t('已读取文件：{0}', [fileName])
  if (rawSummary && !looksLikeFileContent(rawSummary)) return rawSummary
  return t('文件内容已读取')
}

function skillNameFromPath(value) {
  const text = String(value || '').trim().replace(/\\/g, '/')
  const match = text.match(/(?:^|\/)skills\/([^/]+)\/SKILL\.md$/i)
  return match ? match[1] : ''
}

function readFilePathFromEvent(evt) {
  const candidates = [
    evt.args?.file_path,
    evt.args?.path,
    evt.input?.file_path,
    evt.input?.path,
    evt.result_payload?.file_path,
    evt.result_payload?.path,
    evt.result_payload?.data?.file_path,
    evt.result_payload?.data?.path,
    evt.data?.file_path,
    evt.data?.path,
    evt.files?.[0]?.file_name,
    evt.attachments?.[0]?.file_name,
  ]
  return candidates.find((value) => value !== null && value !== undefined && String(value).trim())
}

function fileNameFromPath(value) {
  const text = String(value || '').trim()
  if (!text) return ''
  const parts = text.split(/[\\/]+/).filter(Boolean)
  return parts[parts.length - 1] || text
}

function looksLikeFileContent(value) {
  const text = String(value || '').trim()
  if (!text) return false
  return text.length > 120 || text.includes('\n') || /^\d+\s*\t/.test(text)
}

// 模型请求失败码（与后端 services/ai_runtime/model_request_events.MODEL_REQUEST_FAILURE_CODES 同源）。
const MODEL_REQUEST_FAILURE_CODES = new Set([
  'model_idle_timeout',
  'first_response_timeout',
  'context_length_exceeded',
  'stream_interrupted',
  'authentication_failed',
  'protocol_incompatible',
  'rate_limited',
  'service_overloaded',
  'connection_failed',
  'invalid_response',
  'unknown_model_error',
])

/** done 事件是否代表"模型请求失败"（而不是正常收尾/用户中断）。 */
export function runtimeDoneIsFailure(evt = {}) {
  const error = evt.error || evt.display?.error || evt.structured_payload?.error
  const code = String(error?.code || '').trim().toLowerCase()
  if (!code || !MODEL_REQUEST_FAILURE_CODES.has(code)) return false
  const completionState = String(evt.completion_state || '').trim().toLowerCase()
  if (['interrupted', 'stopped', 'cancelled'].includes(completionState) && code === 'stream_interrupted') return false
  return true
}

/** 失败轮次面向用户的一句话说明（原因 + 下一步）。 */
export function runtimeDoneFailureSummary(evt = {}) {
  const error = evt.error || evt.display?.error || evt.structured_payload?.error || {}
  const message = firstTextValue(error.message, evt.summary, evt.final_summary, evt.display?.summary).trim()
  const retryable = error.retryable !== false
  return [
    message || t('模型请求未能完成'),
    retryable ? t('本轮没有产出结果，可重新请求') : t('本轮没有产出结果，请检查模型配置'),
  ].join(' · ')
}

export function runtimeEventToTimelineItem(evt, options = {}) {
  if (!evt || evt.visibility === 'internal' || evt.visibility === 'debug_only') return null
  const eventType = evt.event_type
  if (!CANONICAL_EVENT_TYPES.has(eventType)) return null
  const base = baseTimelineItem(evt, options)
  if (eventType === 'done') {
    const nextQuestions = normalizeSuggestedNextQuestions(evt.suggested_next_questions || evt.structured_payload?.suggested_next_questions)
    const nextActions = normalizeList(evt.next_actions || evt.structured_payload?.next_actions)
    const contractSummary = firstContractTextValue(evt.contract_summary)
    // 失败轮次的 done 事件不能落成"执行完成"（429 限流那轮正文是空的，
    // 却显示执行完成，用户看不出是被限流）。判据与后端 _done_event_is_model_failure 同源。
    const failed = runtimeDoneIsFailure(evt)
    return {
      ...base,
      _type: 'completion_meta',
      status: failed ? 'failed' : (evt.status || 'completed'),
      error: failed ? (evt.error || undefined) : undefined,
      failure_summary: failed ? runtimeDoneFailureSummary(evt) : '',
      completion_state: evt.completion_state,
      contract_summary: contractSummary,
      suggested_next_questions: nextQuestions,
      next_actions: nextActions,
    }
  }

  const hasAskStatePatch = eventType === 'state_patch' && Boolean(
    evt.ask_request_id
    || evt.askRequestId
    || evt.patch?.ask_request_id
    || evt.patch?.askRequestId
    || evt.patch?.interrupt_id
    || evt.patch?.interruptId
    || evt.patch?.ask_status
    || evt.patch?.askStatus
    || evt.structured_payload?.patch?.ask_request_id
    || evt.structured_payload?.patch?.askRequestId
    || evt.structured_payload?.patch?.interrupt_id
    || evt.structured_payload?.patch?.interruptId
    || evt.structured_payload?.patch?.ask_status
    || evt.structured_payload?.patch?.askStatus,
  )
  if ([
    'memory_maintenance',
  ].includes(eventType) || (eventType === 'state_patch' && !hasAskStatePatch)) return null
  if (shouldFilterInternalMessage(evt.content) || shouldFilterInternalMessage(evt.summary)) return null

  if (eventType === 'assistant_message_delta') {
    const content = firstTextValue(evt.delta, evt.content, evt.summary)
    if (isAssistantMessageFragment(content)) return null
    return {
      ...base,
      _type: 'message',
      role: 'assistant',
      content,
      delta: firstTextValue(evt.delta, content),
      messageType: evt.message_type || evt.messageType || 'text',
      isStreaming: evt.isStreaming ?? evt.is_streaming ?? true,
    }
  }

  if (eventType === 'assistant_reasoning_delta') {
    const content = firstTextValue(evt.delta, evt.content)
    if (content === '') return null
    return {
      ...base,
      _type: 'reasoning',
      content,
      delta: firstTextValue(evt.delta, content),
      sourceKind: evt.source_kind || '',
      status: evt.status || 'running',
      truncated: Boolean(evt.truncated),
    }
  }

  if (eventType === 'assistant_reasoning_completed') {
    return {
      ...base,
      _type: 'reasoning_status',
      sourceKind: evt.source_kind || '',
      status: 'completed',
      truncated: Boolean(evt.truncated),
    }
  }

  if (eventType === 'waiting_user_input') {
    return {
      ...base,
      _type: 'clarification_part',
      eventType: 'waiting_input',
      ask_status: normalizeAskStatus(evt.ask_status || evt.askStatus || 'pending'),
      ask_request_id: evt.ask_request_id || evt.request_id || '',
      interrupt_id: evt.interrupt_id || evt.interruptId || '',
      question: evt.question || evt.summary || t('需要您的输入'),
      param_name: evt.param_name || '',
      param_type: evt.param_type || 'text',
      options: evt.options || [],
      questions: Array.isArray(evt.questions) ? evt.questions : [],
      interaction_kind: evt.interaction_kind || '',
      credential_required: evt.credential_required === true,
      draft_id: evt.draft_id || '',
      credential_endpoint: evt.credential_endpoint || '',
      fields: Array.isArray(evt.fields) ? evt.fields : [],
      blocking: evt.blocking !== false,
      context: evt.context || '',
      summary: evt.summary || evt.question || t('需要您的输入'),
    }
  }

  if (eventType === 'state_patch') {
    const patch = {
      ...(evt.patch && typeof evt.patch === 'object' ? evt.patch : {}),
      ...(evt.structured_payload?.patch && typeof evt.structured_payload.patch === 'object' ? evt.structured_payload.patch : {}),
    }
    const askRequestId = String(
      evt.ask_request_id
      || evt.askRequestId
      || patch.ask_request_id
      || patch.askRequestId
      || '',
    ).trim()
    const interruptId = String(
      evt.interrupt_id
      || evt.interruptId
      || patch.interrupt_id
      || patch.interruptId
      || '',
    ).trim()
    const askStatus = normalizeAskStatus(
      evt.ask_status
      || evt.askStatus
      || patch.ask_status
      || patch.askStatus
      || '',
    )
    if ((!askRequestId && !interruptId) || !askStatus) return null
    return {
      ...base,
      _type: 'ask_status',
      interrupt_id: interruptId,
      ask_request_id: askRequestId,
      ask_status: askStatus,
      answer: patch.answer || evt.answer,
      answer_content: patch.answer_content || evt.answer_content || '',
    }
  }

  const executionTypeMap = {
    display_tool_step: 'completed',
    display_artifact: 'completed',
    display_file_context: 'completed',
    display_error: 'failed',
    // compacting = provider 报上下文超长后平台正在自动压缩并重试同一轮（2026-09-29）：
    // 属于"运行中"，不能落成 completed，否则"生成中"指示器会提前消失。
    display_model_request: ['waiting', 'retrying', 'streaming', 'compacting'].includes(String(evt.state || base.display?.state || ''))
      ? 'running'
      : String(evt.state || base.display?.state || '') === 'failed'
        ? 'failed'
        : 'completed',
    subagent_started: 'running',
    subagent_progress: 'running',
    subagent_completed: 'completed',
    subagent_failed: 'failed',
    subagent_cancelled: 'completed',
    quality_agent_activity_changed: evt.status === 'running' ? 'running' : 'completed',
    quality_review_evaluated: 'completed',
    quality_review_skipped: 'completed',
    context_snapshot_created: 'running',
    state_patch: 'running',
    memory_maintenance: evt.status === 'failed' ? 'failed' : 'completed',
    done: (evt.status === 'failed' || runtimeDoneIsFailure(evt)) ? 'failed' : 'completed',
    error: 'failed',
    artifact_created: 'completed',
  }
  const defaultSummary = {
    display_tool_step: displayToolStepSummary(evt),
    display_artifact: evt.display?.summary || t('产物已生成'),
    display_file_context: evt.display?.summary || t('文件已加入上下文'),
    display_error: evt.display?.summary || t('执行失败'),
    display_model_request: evt.display?.summary || evt.display?.title || t('模型请求状态已更新'),
    subagent_started: evt.display?.summary || t('子任务已启动'),
    subagent_progress: evt.display?.summary || t('子任务执行中'),
    subagent_completed: evt.display?.summary || t('子任务已完成'),
    subagent_failed: evt.display?.summary || t('子任务失败'),
    subagent_cancelled: evt.display?.summary || t('子任务已停止'),
    quality_agent_activity_changed: evt.summary || evt.display?.summary || t('质检 Agent 状态已更新'),
    quality_review_evaluated: evt.summary || evt.display?.summary || t('质检已完成'),
    quality_review_skipped: evt.summary || evt.display?.summary || t('质检未执行'),
    context_snapshot_created: evt.summary || t('上下文已组装'),
    skill_context_selected: evt.display?.summary || evt.summary || t('Skill 上下文已选中'),
    turn_interrupted_for_user_message: evt.summary || t('已暂停当前步骤，正在接收新消息'),
    state_patch: t('状态已更新'),
    memory_maintenance: evt.summary || t('记忆已更新'),
    done: runtimeDoneIsFailure(evt) ? runtimeDoneFailureSummary(evt) : t('执行完成'),
    error: t('执行失败'),
    artifact_created: t('产物已生成'),
  }
  const projectedStatus = eventType === 'display_model_request'
    ? String(evt.state || base.display?.state || base.status || 'waiting')
    : displayStepStatus(eventType, base.status, base.display)

  return {
    ...base,
    _type: 'execution_event',
    eventType: executionTypeMap[eventType] || 'running',
    status: projectedStatus,
    original_status: eventType === 'display_tool_step' ? base.status : undefined,
    summary: defaultSummary[eventType] || evt.summary || evt.message || evt.error?.message || '',
    display: eventType === 'display_tool_step' && isBuiltinRuntimeToolEvent(evt, base.display)
      ? {
          ...base.display,
          // P1-3c: the backend projection is authoritative; a precomputed
          // title is rendered verbatim, the local compaction only covers
          // legacy/raw payloads that never went through the projector.
          title: base.display.precomputed
            ? (base.display.title || compactBuiltinToolTitle(evt, base.display))
            : compactBuiltinToolTitle(evt, base.display),
          compact: true,
          internal_builtin_tool: true,
          memory_tool: MEMORY_RUNTIME_TOOL_KEYS.has(normalizeToolKey(evt)),
        }
      : base.display,
    gatePassed: evt.passed,
    gateType: evt.gate_type,
    reason: evt.reason,
    qualityStatus: evt.quality_status,
    artifactId: evt.artifact_id,
    artifacts: base.artifacts,
    files: base.files.length ? base.files : normalizeList(evt.attachments),
    upload_batch_id: base.upload_batch_id,
    debug: base.debug,
    patch: eventType === 'state_patch' ? runtimeEventPatch(evt) : undefined,
    state_keys: eventType === 'state_patch'
      ? (evt.state_keys || Object.keys(runtimeEventPatch(evt)))
      : undefined,
  }
}

export function normalizeAskStatus(value) {
  const normalized = String(value || '').trim().toLowerCase()
  if (['resolved', 'answered', 'submitted'].includes(normalized)) return 'resolved'
  if (['cancelled', 'canceled', 'interrupted', 'stopped'].includes(normalized)) return 'cancelled'
  if (['superseded', 'timed_out', 'expired'].includes(normalized)) return normalized === 'expired' ? 'timed_out' : normalized
  if (['submitting', 'pending', 'waiting', 'waiting_user_input'].includes(normalized)) return normalized === 'waiting_user_input' ? 'pending' : normalized
  return ''
}

function runtimeEventPatch(evt) {
  return {
    ...(evt?.patch && typeof evt.patch === 'object' ? evt.patch : {}),
    ...(evt?.structured_payload?.patch && typeof evt.structured_payload.patch === 'object' ? evt.structured_payload.patch : {}),
  }
}

function displayStepStatus(eventType, status, display = {}) {
  if (eventType !== 'display_tool_step') return status
  if (display?.block_kind === 'subagent') return status
  const normalized = String(status || '').trim().toLowerCase()
  if (normalized === 'failed' || normalized === 'error') return 'completed'
  return status || 'completed'
}

export function mergeToolTrace(prev = {}, next = {}) {
  const statusRank = { preparing: 0, pending: 0, running: 1, success: 2, error: 2, failed: 2 }
  const merged = { ...prev, ...next }
  const prevRank = statusRank[prev.status] ?? -1
  const nextRank = statusRank[next.status] ?? -1
  if (nextRank >= 2) {
    merged.status = next.status
  } else if (prevRank > nextRank) {
    merged.status = prev.status
    merged.result_preview = prev.result_preview || next.result_preview
    merged.error = prev.error || next.error
    merged.finishedAt = prev.finishedAt || next.finishedAt
    merged.durationMs = prev.durationMs ?? next.durationMs
  }
  const prevStream = prev.llm_stream_content || ''
  const nextDelta = next.llm_stream_content || ''
  if (nextDelta) merged.llm_stream_content = prevStream + nextDelta
  else if (prevStream) merged.llm_stream_content = prevStream
  return merged
}

export function mergeRuntimeTimelineItems(existingItems, incomingItems) {
  const byKey = new Map()
  for (const item of [...(existingItems || []), ...(incomingItems || [])]) {
    if (!item?.id) continue
    let key = item.id
    const displayKey = String(item.display?.display_key || '').trim()
    if (displayKey) {
      key = `display:${displayKey}`
      if (String(item.display?.operation || 'upsert').toLowerCase() === 'remove') {
        byKey.delete(key)
        continue
      }
    } else if (item.groupId && (item.event_type === 'display_tool_step' || item.display?.block_kind === 'tool')) {
      key = `group:${item.groupId}`
    } else if (item.eventId) {
      key = `event:${item.eventId}`
    } else if (item.groupId) {
      key = `group:${item.groupId}`
    }
    const prev = byKey.get(key)
    if (!prev) {
      byKey.set(key, item)
      continue
    }
    byKey.set(key, {
      ...prev,
      ...item,
      sequence: Math.min(Number(prev.sequence) || Number(item.sequence) || 0, Number(item.sequence) || Number(prev.sequence) || 0),
      timestamp: Math.min(Number(prev.timestamp) || Number(item.timestamp) || 0, Number(item.timestamp) || Number(prev.timestamp) || 0),
      trace: {
        ...(prev.trace || {}),
        ...(item.trace || {}),
      },
    })
  }
  return Array.from(byKey.values()).sort((a, b) => {
    const as = Number(a.sequence)
    const bs = Number(b.sequence)
    if (Number.isFinite(as) && Number.isFinite(bs) && as !== bs) return as - bs
    const at = Number(a.timestamp || 0)
    const bt = Number(b.timestamp || 0)
    if (at !== bt) return at - bt
    return String(a.id).localeCompare(String(b.id))
  })
}

export function runtimeReplayPayloadToTimelineItems(payload, options = {}) {
  const events = Array.isArray(payload?.items) ? payload.items : []
  const items = events
    .map((evt, index) => runtimeEventToTimelineItem(evt, {
      messageId: evt.message_id || evt.source_message_id || payload.conversation_id,
      sourceMessageId: evt.source_message_id || evt.message_id || '',
      index,
    }))
    .filter(Boolean)
  if (!options.conversationCompleted) return items
  return items
}

export function hasRuntimeReplayTimelineItems(payload) {
  const normalizedPayload = Array.isArray(payload?.data?.items) ? payload.data : payload || {}
  const events = Array.isArray(normalizedPayload?.items) ? normalizedPayload.items : []
  return events.some((evt) => {
    const item = runtimeEventToTimelineItem(evt, {
      messageId: evt?.message_id || normalizedPayload.conversation_id || 'runtime',
    })
    if (!item) return false
    if (item._type !== 'completion_meta') return true
    return Boolean(
      item.contract_summary
      || item.failure_summary
      || item.suggested_next_questions?.length
      || item.next_actions?.length,
    )
  })
}

export function nextRuntimeSequence(payload, current = 0) {
  const direct = Number(payload?.next_sequence)
  if (Number.isFinite(direct)) return Math.max(current, direct)
  const events = Array.isArray(payload?.items) ? payload.items : []
  return events.reduce((maxSeq, evt) => {
    const seq = Number(evt?.sequence)
    return Number.isFinite(seq) ? Math.max(maxSeq, seq) : maxSeq
  }, current)
}
