import { t } from '@/i18n'
const STATUS_LABELS = {
  running: t('进行中'),
  ended: t('已结束'),
}

const TOOL_LABELS = {
  inspect_uploaded_file: t('解析附件'),
  generate_mapping_rule_canvas: t('生成映射规则画布'),
  save_mapping_rule_canvas: t('保存映射规则画布'),
  save_ontology_knowledge_references: t('保存知识引用'),
  ontology_modeling: t('本体建模'),
  knowledge_extraction: t('知识提取'),
}

export function buildAiContextPanelModel(agentState = {}) {
  const state = isPlainObject(agentState) ? agentState : {}
  const checkpoint = isPlainObject(state.checkpoint) ? state.checkpoint : {}
  const statusValue = normalizeConversationStatus(state.runtime_status || checkpoint.execution_status)
  return {
    status: {
      value: statusValue,
      label: formatAgentStatus(statusValue),
      tone: statusTone(statusValue),
    },
    execution: {
      checkpointItems: buildCheckpointItems(checkpoint),
      todos: normalizeTodos(state.todos),
      toolCalls: normalizeToolCalls(state.tool_calls),
      hasContent: Boolean(
        buildCheckpointItems(checkpoint).length
        || normalizeTodos(state.todos).length
        || normalizeToolCalls(state.tool_calls).length
      ),
    },
    files: {
      attachments: normalizeFiles(state.files),
      artifacts: normalizeArtifacts(state.artifacts),
    },
    waiting: normalizeInterrupt(state.interrupt),
  }
}

export function formatAgentStatus(status) {
  return STATUS_LABELS[normalizeConversationStatus(status)]
}

function statusTone(status) {
  return normalizeConversationStatus(status) === 'running' ? 'running' : 'muted'
}

function normalizeConversationStatus(status) {
  const value = String(status || '').trim().toLowerCase()
  return ['running', 'streaming', 'in_progress', 'processing', 'executing', 'queued', 'pending'].includes(value)
    ? 'running'
    : 'ended'
}

function buildCheckpointItems(checkpoint) {
  const items = []
  const latestSequence = Number(checkpoint.latest_sequence || 0)
  if (latestSequence > 0) items.push({ label: t('执行步数'), value: String(latestSequence) })
  if (checkpoint.has_checkpoint) items.push({ label: t('运行状态'), value: formatAgentStatus(checkpoint.execution_status) })
  return items
}

function normalizeTodos(todos) {
  return asArray(todos)
    .map((item, index) => ({
      id: stringValue(item.id) || `todo-${index}`,
      text: stringValue(item.text || item.title || item.step) || t('未命名任务'),
      status: stringValue(item.status) || 'pending',
      statusLabel: todoStatusLabel(item.status),
    }))
    .filter(item => item.text)
}

function normalizeToolCalls(toolCalls) {
  return asArray(toolCalls)
    .map((item, index) => ({
      id: stringValue(item.id || item.tool_call_id) || `tool-${index}`,
      title: stringValue(item.title || item.summary) || toolLabel(item.tool_key || item.tool_name || item.display_tool_key),
      summary: stringValue(item.summary || item.description || item.detail),
      errorMessage: stringValue(item.error_message || item.error?.message || item.error || item.failure_reason),
      status: stringValue(item.status) || 'running',
      statusLabel: toolStatusLabel(item.status),
      sequence: Number(item.sequence || 0) || null,
      time: formatContextTime(item.timestamp || item.created_at || item.updated_at),
    }))
    .filter(item => item.title)
    .sort((a, b) => (a.sequence || 0) - (b.sequence || 0))
}

function normalizeFiles(files) {
  return asArray(files)
    .map((item, index) => ({
      id: stringValue(item.id || item.attachment_id || item.file_id) || `file-${index}`,
      name: stringValue(item.name || item.file_name || item.title) || t('未命名文件'),
      type: stringValue(item.file_type || item.type || item.mime_type).replace(/^\./, ''),
      status: stringValue(item.status) || 'available',
      createdAt: stringValue(item.created_at),
      actionUrl: stringValue(item.preview_url || item.download_url),
    }))
}

function normalizeArtifacts(artifacts) {
  return asArray(artifacts)
    .map((item, index) => ({
      id: stringValue(item.id || item.artifact_id || item.artifact_item_id) || `artifact-${index}`,
      name: stringValue(item.name || item.title || item.file_name) || t('未命名产物'),
      type: stringValue(item.artifact_type || item.type || item.file_type),
      status: stringValue(item.status) || 'available',
      actionUrl: stringValue(item.preview_url || item.download_url),
    }))
}

function normalizeInterrupt(interrupt) {
  if (!isPlainObject(interrupt)) {
    return { active: false, question: '', options: [], sourceMessageId: '' }
  }
  const question = stringValue(interrupt.question || interrupt.summary) || t('需要你的确认')
  return {
    active: true,
    question,
    options: asArray(interrupt.options).map(option => stringValue(option.label || option.value || option)).filter(Boolean),
    sourceMessageId: stringValue(interrupt.source_message_id || interrupt.message_id),
  }
}

function toolLabel(key) {
  const value = stringValue(key)
  if (!value) return t('调用工具')
  return TOOL_LABELS[value] || value.replace(/_/g, ' ')
}

function todoStatusLabel(status) {
  const value = String(status || '').toLowerCase()
  if (['done', 'completed', 'success'].includes(value)) return t('已完成')
  if (['running', 'in_progress'].includes(value)) return t('执行中')
  if (['failed', 'error'].includes(value)) return t('失败')
  return t('待处理')
}

function toolStatusLabel(status) {
  const value = String(status || '').toLowerCase()
  if (['done', 'completed', 'success'].includes(value)) return t('完成')
  if (['failed', 'error'].includes(value)) return t('失败')
  if (['cancelled', 'canceled'].includes(value)) return t('停止')
  return t('执行中')
}

function formatContextTime(value) {
  const raw = stringValue(value)
  if (!raw) return ''
  const date = new Date(raw)
  if (Number.isNaN(date.getTime())) return raw
  const pad = (number) => String(number).padStart(2, '0')
  return [
    date.getFullYear(),
    pad(date.getMonth() + 1),
    pad(date.getDate()),
  ].join('-') + ' ' + [pad(date.getHours()), pad(date.getMinutes())].join(':')
}

function asArray(value) {
  return Array.isArray(value) ? value : []
}

function isPlainObject(value) {
  return value && typeof value === 'object' && !Array.isArray(value)
}

function stringValue(value) {
  return value === undefined || value === null ? '' : String(value).trim()
}
