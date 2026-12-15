import { projectThreadTurns } from '../stores/ai-workbench/projection.ts'
import { runtimeEventToTimelineItem } from './runtimeEvents.js'
import { formatExecutionReadableText } from './executionChainContent.js'
import { t } from '@/i18n'


const INPUT_EVENT_KINDS = new Set(['review_request', 'task_assignment', 'agent_request'])
const FAILURE_STATES = new Set(['error', 'failed', 'grader_error', 'max_iterations_reached'])

export function projectAgentTranscriptTurns(transcript: any = {}, agent: any = {}) {
  const items = normalizeAgentTranscriptItems(transcript)
  if (!items.length) return []

  const runId = String(
    transcript?.agent_run_id || agent?.agent_run_id || agent?.key || 'dynamic-agent',
  )
  const messages = items
    .filter((item: any) => INPUT_EVENT_KINDS.has(item.eventKind) && item.content)
    .map((item: any) => ({
      message_id: transcriptTurnId(runId, item.iteration),
      role: 'user',
      content: item.content,
      created_at: item.timestamp,
    }))
  const timelineItems = items
    .filter((item: any) => !INPUT_EVENT_KINDS.has(item.eventKind))
    .map((item: any, index: number) => runtimeEventToTimelineItem(
      transcriptItemToRuntimeEvent(item, runId),
      {
        messageId: transcriptTurnId(runId, item.iteration),
        sourceMessageId: transcriptTurnId(runId, item.iteration),
        index,
      },
    ))
    .filter(Boolean)

  return projectThreadTurns(
    { messages } as any,
    {
      items: timelineItems,
      nextSequence: items.reduce((maximum: number, item: any) => Math.max(maximum, item.sequence), 0),
      sourceMessageId: transcriptTurnId(runId, items[0]?.iteration || 0),
    } as any,
  )
}

export function normalizeAgentTranscriptItems(transcript: any = {}) {
  const source = Array.isArray(transcript?.items) ? transcript.items : []
  return source
    .map((item: any, sourceIndex: number) => normalizeTranscriptItem(item, sourceIndex))
    .filter((item: any) => item.eventKind === 'tool' || item.content)
    .sort((left: any, right: any) => (
      left.iteration - right.iteration
      || left.sequence - right.sequence
      || left.sourceIndex - right.sourceIndex
    ))
}

function normalizeTranscriptItem(item: any = {}, sourceIndex = 0) {
  const eventKind = String(item.event_kind || 'assistant_message').trim().toLowerCase()
  const result = String(item.result || item.output?.result || '').trim().toLowerCase()
  const status = String(item.status || 'completed').trim().toLowerCase()
  const content = formatExecutionReadableText(
    item.display_content || item.content || legacyContent(item, eventKind),
  )
  return {
    ...item,
    id: String(item.id || item.span_id || `agent-transcript-${sourceIndex}`),
    sourceIndex,
    eventKind,
    result,
    status,
    content: eventKind === 'review_response'
      ? reviewResponseContent(content, item.display_criteria || item.criteria)
      : content,
    sequence: finiteNumber(item.sequence, sourceIndex),
    iteration: finiteNumber(item.iteration, 0),
    timestamp: item.created_at || item.timestamp || undefined,
  }
}

function transcriptItemToRuntimeEvent(item: any, runId: string) {
  const sourceMessageId = transcriptTurnId(runId, item.iteration)
  if (item.eventKind === 'tool') {
    const title = String(
      item.tool_display_name || item.display_name || item.name || item.tool_key || t('工具调用'),
    ).trim()
    return {
      event_id: item.id,
      event_type: 'display_tool_step',
      source_message_id: sourceMessageId,
      sequence: item.sequence,
      created_at: item.timestamp,
      status: runtimeStatus(item.status),
      tool_key: item.tool_key || '',
      duration_ms: item.duration_ms,
      args: item.input_summary ?? item.input ?? null,
      result_payload: item.output_summary ?? item.output ?? null,
      error: item.error || null,
      display: {
        block_kind: 'tool',
        presentation_kind: 'external',
        title,
        summary: toolSummary(item),
      },
    }
  }
  // 子代理的推理过程与主 Agent 归一化：还原成同一个运行时事件类型，交由同一套
  // 推理块渲染（主 Agent 的推理事件就是这么发的，见 runtimeEvents.js）。
  if (item.eventKind === 'reasoning') {
    return {
      event_id: item.id,
      event_type: 'assistant_reasoning_delta',
      source_message_id: sourceMessageId,
      sequence: item.sequence,
      created_at: item.timestamp,
      status: runtimeStatus(item.status),
      delta: item.content,
      content: item.content,
      source_kind: item.source_kind || '',
      truncated: Boolean(item.truncated),
    }
  }
  return {
    event_id: item.id,
    event_type: 'assistant_message_delta',
    source_message_id: sourceMessageId,
    sequence: item.sequence,
    created_at: item.timestamp,
    status: runtimeStatus(item.status),
    delta: item.content,
    content: item.content,
    is_streaming: runtimeStatus(item.status) === 'running',
  }
}

function transcriptTurnId(runId: string, iteration: number) {
  return `agent-transcript:${runId}:${finiteNumber(iteration, 0)}`
}

function toolSummary(item: any) {
  if (typeof item.output_summary === 'string') return item.output_summary
  if (item.output_summary?.summary) return String(item.output_summary.summary)
  if (item.error) return t('工具调用失败')
  if (runtimeStatus(item.status) === 'running') return t('工具调用进行中')
  return ''
}

function reviewResponseContent(content: string, rawCriteria: any) {
  const criteria = Array.isArray(rawCriteria) ? rawCriteria : []
  if (!criteria.length) return content
  const lines = criteria.map((raw: any, index: number) => {
    const item = raw && typeof raw === 'object' ? raw : { label: raw }
    const label = String(
      item.label || item.name || item.criterion || item.description || t('标准 {0}', [index + 1]),
    )
    const state = item.passed === true ? t('通过') : item.passed === false ? t('未通过') : t('待确认')
    const detail = formatExecutionReadableText(item.detail || item.explanation || item.reason || '')
    return `- **${state}** ${escapeMarkdown(label)}${detail ? `：${detail}` : ''}`
  })
  return [content, t('### 评审标准'), ...lines].filter(Boolean).join('\n\n')
}

function legacyContent(item: any, eventKind: string) {
  if (INPUT_EVENT_KINDS.has(eventKind)) return item.input?.request_summary || ''
  if (eventKind === 'assistant_message') return item.output?.content || item.output || ''
  if (eventKind === 'review_response') return item.output?.explanation || ''
  return ''
}

function runtimeStatus(status: string) {
  const normalized = String(status || '').trim().toLowerCase()
  if (['running', 'queued', 'pending', 'waiting_first_token', 'model_streaming', 'tool_running'].includes(normalized)) {
    return 'running'
  }
  if (FAILURE_STATES.has(normalized)) return 'failed'
  return 'completed'
}

function escapeMarkdown(value: string) {
  return String(value || '').replace(/([\\`*_{}[\]()#+.!|>-])/g, '\\$1')
}

function finiteNumber(value: any, fallback: number) {
  const number = Number(value)
  return Number.isFinite(number) ? number : fallback
}
