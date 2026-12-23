import { runtimeEventToTimelineItem, mergeRuntimeTimelineItems } from '../../utils/runtimeEvents.js'

// 长会话分页（2026-09-30）：往上翻页要把更早的一窗并进现有视图，store 侧直接用同一个合并函数。
export { mergeRuntimeTimelineItems } from '../../utils/runtimeEvents.js'
import type {
  ConversationMessage,
  ConversationSession,
  PageContextPayload,
  RuntimeView,
  ThreadDetail,
  WorkbenchLayoutPreference,
  WorkbenchTimelineItem,
  WorkbenchTurn,
  WorkbenchTurnItem,
  WorkbenchTurnSection,
} from './types'
import { normalizeConversationRuntimeStatus } from './runtimeLifecycle.js'
import { t } from '@/i18n'


export function unwrapApiPayload(payload: any) {
  return payload?.data?.data ?? payload?.data ?? payload
}

export function normalizeConversationList(payload: any): ConversationSession[] {
  const body = unwrapApiPayload(payload)
  const items = Array.isArray(body?.items) ? body.items : Array.isArray(body) ? body : []
  return sortConversations(items)
}

export function mergeConversationListSnapshot(
  serverItems: ConversationSession[],
  currentItems: ConversationSession[] = [],
  options: { requestedAt?: number; projectId?: number | null } = {},
): ConversationSession[] {
  const requestedAt = Number(options.requestedAt || 0)
  const projectId = options.projectId == null ? null : Number(options.projectId)
  const byId = new Map<string, ConversationSession>()

  for (const serverItem of serverItems || []) {
    if (!serverItem?.conversation_id) continue
    if (!conversationBelongsToProject(serverItem, projectId)) continue
    const localItem = currentItems.find((item) => item.conversation_id === serverItem.conversation_id)
    byId.set(serverItem.conversation_id, mergeConversationSnapshotItem(serverItem, localItem))
  }

  for (const localItem of currentItems || []) {
    if (!localItem?.conversation_id || byId.has(localItem.conversation_id)) continue
    if (!conversationBelongsToProject(localItem, projectId)) continue
    if (shouldKeepLocalConversation(localItem, requestedAt)) {
      byId.set(localItem.conversation_id, localItem)
    }
  }

  return sortConversations([...byId.values()])
}

export function normalizeConversationDetail(payload: any): ThreadDetail {
  const body = unwrapApiPayload(payload)
  return {
    conversation: body?.conversation || null,
    messages: Array.isArray(body?.messages) ? body.messages : [],
    attachments: Array.isArray(body?.attachments) ? body.attachments : [],
    contextItems: Array.isArray(body?.context_items) ? body.context_items : [],
    latestExecution: body?.latest_execution || null,
  }
}

export function normalizeRuntimeReplay(payload: any, existing?: RuntimeView): RuntimeView {
  const body = unwrapApiPayload(payload) || {}
  const sourceMessageId = body.message_id || body.source_message_id || existing?.sourceMessageId || ''
  const incoming = (Array.isArray(body.items) ? body.items : [])
    .map((event: any, index: number) => runtimeEventToTimelineItem(event, {
      messageId: event?.message_id || event?.source_message_id || sourceMessageId || body.conversation_id || 'runtime',
      sourceMessageId: event?.source_message_id || event?.message_id || sourceMessageId,
      index,
    }))
    .filter(Boolean)
  // P1-3: every server page is stamped with the display-projection version.
  // A stored projection derived under a different version is stale: discard
  // it and treat the fresh page as the new base instead of merging items
  // that were projected under different rules.
  const bodyVersion = String(body.projection_version || '').trim()
  const storedVersion = String(existing?.projectionVersion || '').trim()
  const staleVersion = Boolean(
    bodyVersion
    && storedVersion
    && bodyVersion !== storedVersion
    && (existing?.items?.length || 0) > 0,
  )
  // 长会话分页（2026-09-30）：服务端只回放一窗，页码信息要跟着视图走，
  // 否则"加载更早"按钮会丢状态。合并（往上翻页）时 earliestSequence 取更小值。
  const incomingEarliest = Number(body.first_sequence) > 0 ? Number(body.first_sequence) : undefined
  const existingEarliest = Number(existing?.earliestSequence) > 0 ? Number(existing?.earliestSequence) : undefined
  const earliestSequence = staleVersion || !existingEarliest
    ? incomingEarliest
    : incomingEarliest
      ? Math.min(existingEarliest, incomingEarliest)
      : existingEarliest
  const hasEarlier = typeof body.has_earlier === 'boolean'
    ? Boolean(body.has_earlier)
    : Boolean(existing?.hasEarlier)
  return {
    items: staleVersion
      ? incoming
      : mergeRuntimeTimelineItems(existing?.items || [], incoming),
    nextSequence: staleVersion
      ? nextRuntimeSequence(body, 0)
      : nextRuntimeSequence(body, existing?.nextSequence || 0),
    sourceMessageId,
    projectionVersion: bodyVersion || storedVersion || undefined,
    hasEarlier,
    earliestSequence,
  }
}

export async function replayRuntimeEventsFully(options: {
  fetchPage: (params: { afterSequence: number; limit: number }) => Promise<any>
  existing?: RuntimeView
  afterSequence?: number
  replaceExisting?: boolean
  limit?: number
  maxPages?: number
}): Promise<{ view: RuntimeView; pages: any[]; replay: any }> {
  const limit = Math.max(1, Math.min(Number(options.limit || 500), 500))
  const maxPages = Math.max(1, Number(options.maxPages || 50))
  let afterSequence = Number(options.afterSequence ?? options.existing?.nextSequence ?? 0)
  let view = options.replaceExisting
    ? { items: [], nextSequence: 0, sourceMessageId: '' }
    : options.existing || { items: [], nextSequence: afterSequence, sourceMessageId: '' }
  let lastPageNextSequence = afterSequence
  const pages: any[] = []
  let restarted = false

  for (let pageIndex = 0; pageIndex < maxPages; pageIndex += 1) {
    const payload = await options.fetchPage({ afterSequence, limit })
    const body = unwrapApiPayload(payload) || {}
    // P1-3: "possibly stale but never wrong" — when the server stamps a
    // projection version that differs from the cached view, discard the
    // cache and re-derive everything from sequence zero exactly once.
    const bodyVersion = String(body.projection_version || '').trim()
    const storedVersion = String(view.projectionVersion || '').trim()
    if (
      !restarted
      && pageIndex === 0
      && bodyVersion
      && storedVersion
      && bodyVersion !== storedVersion
      && (view.items?.length || 0) > 0
    ) {
      restarted = true
      view = {
        items: [],
        nextSequence: 0,
        sourceMessageId: view.sourceMessageId,
        projectionVersion: bodyVersion,
      }
      afterSequence = 0
      pages.length = 0
      pageIndex = -1
      continue
    }
    pages.push(payload)
    const next = normalizeRuntimeReplay(payload, view)
    // Pagination must advance from the fetched page, not from the merged view.
    // The existing view may already have a later SSE event while an earlier
    // page is being replayed specifically to fill a gap.
    const nextSequence = nextRuntimeSequence(body, afterSequence)
    lastPageNextSequence = nextSequence
    view = next

    if (!body.has_more) break
    if (nextSequence <= afterSequence) break
    afterSequence = nextSequence
  }

  const firstBody = unwrapApiPayload(pages[0]) || {}
  const lastBody = unwrapApiPayload(pages[pages.length - 1]) || {}
  const replay = {
    ...firstBody,
    ...lastBody,
    conversation_id: lastBody.conversation_id || firstBody.conversation_id,
    message_id: lastBody.message_id || firstBody.message_id,
    items: pages.flatMap((page) => {
      const body = unwrapApiPayload(page) || {}
      return Array.isArray(body.items) ? body.items : []
    }),
    next_sequence: lastPageNextSequence,
    has_more: Boolean(lastBody.has_more),
  }

  return { view, pages, replay }
}

export function applyRuntimeEvent(view: RuntimeView | undefined, payload: any, sourceMessageId = ''): RuntimeView {
  const current = view || { items: [], nextSequence: 0, sourceMessageId }
  // P1-3: the projection_contract event precedes the first item of every
  // stream. Record the version; a mismatch invalidates the cached projection
  // so the next replay re-derives it from the server instead of merging.
  if (payload?.event_type === 'projection_contract') {
    const version = String(payload?.projection_version || '').trim()
    const mismatched = Boolean(
      version && current.projectionVersion && version !== current.projectionVersion,
    )
    return {
      items: mismatched ? [] : current.items,
      nextSequence: mismatched ? 0 : current.nextSequence,
      sourceMessageId: sourceMessageId || current.sourceMessageId,
      projectionVersion: version || current.projectionVersion,
    }
  }
  const item = runtimeEventToTimelineItem(payload, {
    messageId: payload?.message_id || payload?.source_message_id || sourceMessageId || 'runtime',
    sourceMessageId: payload?.source_message_id || payload?.message_id || sourceMessageId,
    index: current.items.length,
  })
  const nextSequence = nextRuntimeSequence({ items: [payload], next_sequence: payload?.sequence }, current.nextSequence)
  if (!item) {
    return {
      ...current,
      nextSequence,
      sourceMessageId: sourceMessageId || current.sourceMessageId,
      projectionVersion: current.projectionVersion,
    }
  }
  return {
    items: mergeRuntimeTimelineItems(current.items, [item]),
    nextSequence,
    sourceMessageId: sourceMessageId || current.sourceMessageId,
    projectionVersion: current.projectionVersion,
  }
}

export function projectThreadTurns(detail: ThreadDetail | undefined, runtimeView?: RuntimeView): WorkbenchTurn[] {
  const messages = [...(detail?.messages || [])].sort(compareMessages)
  const timelineItems = [...(runtimeView?.items || [])].sort(compareTimelineItems)
  const turns: WorkbenchTurn[] = []
  const turnBySource = new Map<string, WorkbenchTurn>()
  const turnOrderById = new Map<string, ProjectedTurnOrder>()
  let latestUserTurn: WorkbenchTurn | null = null

  const ensureTurn = (
    sourceMessageId: string,
    timestamp: string | number | undefined,
    evidenceKind: ProjectedTurnOrderEvidence,
  ): WorkbenchTurn => {
    const key = sourceMessageId || 'runtime'
    const existing = turnBySource.get(key)
    if (existing) {
      observeProjectedTurnOrder(turnOrderById, existing, timestamp, evidenceKind)
      return existing
    }
    const turn: WorkbenchTurn = {
      id: `turn-${key}`,
      sourceMessageId: sourceMessageId || undefined,
      createdAt: typeof timestamp === 'string' ? timestamp : undefined,
      sections: [
        { id: `turn-${key}-user`, kind: 'user', items: [] },
        { id: `turn-${key}-process`, kind: 'process', title: t('执行过程'), items: [] },
        { id: `turn-${key}-reasoning`, kind: 'reasoning', title: t('思考过程'), items: [] },
        { id: `turn-${key}-output`, kind: 'output', items: [] },
        { id: `turn-${key}-review`, kind: 'review', title: t('质检'), items: [] },
      ],
    }
    turnBySource.set(key, turn)
    turnOrderById.set(turn.id, {
      authoritativeMessageAnchor: null,
      fallbackEventAnchor: null,
      fallbackMessageAnchor: null,
      stableIndex: turns.length,
    })
    observeProjectedTurnOrder(turnOrderById, turn, timestamp, evidenceKind)
    turns.push(turn)
    return turn
  }

  /**
   * 已经被 runtime 时间线覆盖的"来源"集合（用于跳过重复的持久化 assistant 消息）。
   *
   * 每个 delta 都要同时登记**两个**身份：
   *  - `sourceOfTimelineItem(item)`：优先 `parent_message_id`，也就是这条回复归属的"轮次"；
   *  - 原始 `source_message_id`：这一轮实际执行的 run（手动"重新请求"时是 `retry_*`）。
   * 持久化的 assistant 消息用的是**执行 run**（retry_*）作为 source，
   * 只登记 parent 会导致重试后的回复被渲染两遍（用户 2026-09-30 反馈：重试后报错/回复重复挂在对话下面）。
   */
  const runtimeDeltaSources = new Set(
    timelineItems
      .filter((item) => item._type === 'message' && item.event_type === 'assistant_message_delta')
      .flatMap((item) => [
        sourceOfTimelineItem(item),
        String(item.source_message_id || ''),
        String(item.parent_message_id || ''),
      ])
      .filter(Boolean),
  )
  const waitingInputAnchors = timelineItems.filter((item) => item.event_type === 'waiting_user_input')
  const claimedWaitingInputAnchors = new Set<string>()
  const askStatusByKey = new Map<string, string>()
  const askAnswerByKey = new Map<string, Record<string, any>>()
  const askAnswerContentByKey = new Map<string, string>()
  const askCanonicalByAlias = new Map<string, string>()

  const canonicalAskKey = (item: WorkbenchTimelineItem): string => {
    const aliases = waitingAskKeys(item)
    for (const alias of aliases) {
      const canonical = askCanonicalByAlias.get(alias)
      if (canonical) return canonical
    }
    return aliases[0] || ''
  }

  const canonicalMessageAskKey = (message: ConversationMessage): string => {
    const aliases = waitingMessageAskKeys(message)
    for (const alias of aliases) {
      const canonical = askCanonicalByAlias.get(alias)
      if (canonical) return canonical
    }
    return aliases[0] || ''
  }

  for (const item of waitingInputAnchors) {
    const aliases = waitingAskKeys(item)
    const key = aliases[0] || ''
    if (!key) continue
    for (const alias of aliases) askCanonicalByAlias.set(alias, key)
    askStatusByKey.set(key, String(item.ask_status || 'pending'))
  }
  for (const item of timelineItems) {
    if (item._type !== 'ask_status') continue
    const key = canonicalAskKey(item)
    if (!key) continue
    askStatusByKey.set(key, String(item.ask_status || 'pending'))
    if (item.answer && typeof item.answer === 'object') askAnswerByKey.set(key, item.answer)
    if (item.answer_content) askAnswerContentByKey.set(key, String(item.answer_content))
  }
  for (const message of messages) {
    if (message.role !== 'user' || message.structured_payload?.is_resume_input !== true) continue
    const key = canonicalMessageAskKey(message)
    if (!key) continue
    const answer = message.structured_payload?.answer
    if (answer && typeof answer === 'object') askAnswerByKey.set(key, answer)
    if (message.content) askAnswerContentByKey.set(key, String(message.content))
    // A durable resume message is only written in the same transaction as the
    // resolved state patch in the current API. Legacy rows without that patch
    // are still answers, so preserve them as resolved rather than pending.
    if (!askStatusByKey.has(key) || askStatusByKey.get(key) === 'pending') {
      askStatusByKey.set(key, 'resolved')
    }
  }

  const resolveResumeSourceId = (message: ConversationMessage): string => {
    const explicitSourceId = messageSourceId(message)
    const payload = message.structured_payload || {}
    const interruptId = String(payload.interrupt_id || payload.interruptId || '').trim()
    const messageTime = stableValueTime(message.created_at)
    const candidate = [...waitingInputAnchors].reverse().find((item) => {
      const anchorId = waitingInputAnchorId(item)
      if (claimedWaitingInputAnchors.has(anchorId)) return false
      const anchorInterruptId = String(item.raw?.interrupt_id || '').trim()
      if (interruptId && anchorInterruptId !== interruptId) return false
      const anchorSourceId = sourceOfTimelineItem(item)
      if (explicitSourceId && anchorSourceId !== explicitSourceId) return false
      const anchorTime = stableValueTime(item.timestamp)
      return messageTime === null || anchorTime === null || anchorTime <= messageTime
    })
    if (candidate) claimedWaitingInputAnchors.add(waitingInputAnchorId(candidate))
    return explicitSourceId || (candidate ? sourceOfTimelineItem(candidate) : '')
  }

  const resolveResumeAskKey = (message: ConversationMessage, sourceId: string): string => {
    const explicitKey = canonicalMessageAskKey(message)
    if (explicitKey) return explicitKey
    const payload = message.structured_payload || {}
    const interruptId = String(payload.interrupt_id || payload.interruptId || '').trim()
    const messageTime = stableValueTime(message.created_at)
    const candidate = [...waitingInputAnchors].reverse().find((item) => {
      const itemSource = sourceOfTimelineItem(item)
      if (sourceId && itemSource && itemSource !== sourceId) return false
      const itemInterruptId = String(item.raw?.interrupt_id || item.interrupt_id || '').trim()
      if (interruptId && itemInterruptId && interruptId !== itemInterruptId) return false
      const itemTime = stableValueTime(item.timestamp)
      return messageTime === null || itemTime === null || itemTime <= messageTime
    })
    return candidate ? canonicalAskKey(candidate) : ''
  }

  for (const message of messages) {
    if (message.role === 'user') {
      const isResumeInput = message.structured_payload?.is_resume_input === true
      const resumeSourceId = isResumeInput ? resolveResumeSourceId(message) : ''
      if (isResumeInput) {
        const askKey = resolveResumeAskKey(message, resumeSourceId)
        if (askKey) {
          askStatusByKey.set(askKey, 'resolved')
          if (message.structured_payload?.answer && typeof message.structured_payload.answer === 'object') {
            askAnswerByKey.set(askKey, message.structured_payload.answer)
          }
          if (message.content) askAnswerContentByKey.set(askKey, String(message.content))
        }
      }
      const turn = ensureTurn(
        resumeSourceId || message.message_id,
        message.created_at,
        isResumeInput ? 'fallback_message' : 'authoritative_message',
      )
      latestUserTurn = turn
      const targetSection = isResumeInput
        ? sectionOf(turn, 'process')
        : sectionOf(turn, 'user')
      targetSection.items.push({
        id: message.message_id,
        blockKind: isResumeInput ? 'user_response' : 'message',
        presentationKind: isResumeInput ? 'user_input_response' : 'user_input',
        title: isResumeInput ? t('用户回复') : t('用户消息'),
        content: message.content || '',
        files: normalizeMessageFiles(message),
        contextItems: normalizeMessageContextItems(message),
        timestamp: message.created_at,
        raw: message,
      })
      continue
    }

    if (message.role === 'assistant') {
      const sourceId = messageSourceId(message) || message.message_id
      const turn = ensureTurn(sourceId, message.created_at, 'fallback_message')
      observeTurnCompletedAt(turn, message.created_at)
      if (runtimeDeltaSources.has(sourceId) && message.structured_payload?.runtime_event_replay) continue
      const content = normalizeAssistantContent(message.content)
      if (!content) continue
      sectionOf(turn, 'output').items.push({
        id: message.message_id,
        blockKind: 'message',
        presentationKind: 'analysis',
        title: t('AI 回复'),
        content,
        timestamp: message.created_at,
        raw: message,
      })
    }
  }

  const lastAssistantDeltaByTurn = new Map<string, WorkbenchTurnItem>()
  const lastReasoningByTurn = new Map<string, WorkbenchTurnItem>()
  const completedTurnIds = new Set<string>()
  for (const item of timelineItems) {
    const sourceId = sourceOfTimelineItem(item) || latestUserTurn?.sourceMessageId || ''
    const turn = ensureTurn(sourceId, item.timestamp, 'fallback_event')
    if (item._type === 'completion_meta') {
      completedTurnIds.add(turn.id)
      observeTurnCompletedAt(turn, item.timestamp)

      const attached = attachCompletionMetaToLastAssistantOutput(turn, item)
      const finalContent = normalizeAssistantContent(item.contract_summary)
      if (!attached && finalContent) {
        sectionOf(turn, 'output').items.push({
          id: item.id,
          blockKind: 'message',
          presentationKind: 'analysis',
          title: t('AI 回复'),
          content: stripSuggestedNextMarker(finalContent),
          status: item.status,
          timestamp: item.timestamp,
          sequence: item.sequence,
          artifacts: Array.isArray(item.artifacts) ? item.artifacts : [],
          next_actions: Array.isArray(item.next_actions) ? item.next_actions : [],
          suggested_next_questions: normalizeSuggestedQuestions(item.suggested_next_questions),
          raw: item,
        })
      }
      continue
    }
    if (item._type === 'reasoning_status') {
      const reasoning = lastReasoningByTurn.get(turn.id)
      if (reasoning) {
        reasoning.status = 'completed'
        reasoning.timestamp = item.timestamp || reasoning.timestamp
        reasoning.sourceKind = item.sourceKind || reasoning.sourceKind
        reasoning.truncated = Boolean(item.truncated || reasoning.truncated)
        reasoning.raw = item
        lastReasoningByTurn.delete(turn.id)
      }
      continue
    }
    if (item._type === 'ask_status') continue
    const projectedItem = item._type === 'clarification_part'
      ? {
          ...item,
          ask_status: askStatusByKey.get(canonicalAskKey(item)) || item.ask_status || 'pending',
          answer: askAnswerByKey.get(canonicalAskKey(item)),
          answer_content: askAnswerContentByKey.get(canonicalAskKey(item)) || '',
        }
      : item
    const normalized = timelineItemToTurnItem(projectedItem)
    if (!normalized) continue
    const targetSection = isReviewerTurnItem(normalized)
      ? sectionOf(turn, 'review')
      : normalized.blockKind === 'reasoning' || normalized.blockKind === 'model_request'
        ? sectionOf(turn, 'reasoning')
      : normalized.blockKind === 'message'
        ? sectionOf(turn, 'output')
        : sectionOf(turn, 'process')
    if (item.event_type === 'assistant_reasoning_delta') {
      const previous = lastReasoningByTurn.get(turn.id)
      if (previous) {
        previous.content = `${previous.content || ''}${normalized.content || ''}`
        previous.status = normalized.status || previous.status
        previous.timestamp = normalized.timestamp || previous.timestamp
        previous.sourceKind = normalized.sourceKind || previous.sourceKind
        previous.truncated = Boolean(normalized.truncated || previous.truncated)
        previous.raw = normalized.raw
        continue
      }
      lastReasoningByTurn.set(turn.id, normalized)
    }
    if (item.event_type === 'assistant_message_delta') {
      const previous = lastAssistantDeltaByTurn.get(turn.id)
      if (previous) {
        previous.content = `${previous.content || ''}${normalized.content || ''}`
        previous.status = normalized.status || previous.status
        previous.timestamp = normalized.timestamp || previous.timestamp
        previous.raw = normalized.raw
        continue
      }
      lastAssistantDeltaByTurn.set(turn.id, normalized)
    } else {
      lastAssistantDeltaByTurn.delete(turn.id)
    }
    if (!sectionItemIds(targetSection).has(String(normalized.id))) {
      sectionItemIds(targetSection).add(String(normalized.id))
      targetSection.items.push(normalized)
    }
  }

  const orderedTurns = orderProjectedTurns(turns, turnOrderById)
  const terminalLatestTurnId = isConversationTerminalForDisplay(detail?.conversation)
    ? orderedTurns[orderedTurns.length - 1]?.id
    : ''

  return orderedTurns
    .map((turn) => {
      const turnDone = completedTurnIds.has(turn.id) || turn.id === terminalLatestTurnId
      // 子 Agent 收口只用**这一轮自己的 `done` 事件**当证据：会话级 `terminalLatestTurnId`
      // 依赖 `runtime_status`，它在轮次之间会短暂为 ended，用它会把正在跑的子 Agent 提前关掉。
      const turnHasDoneEvent = completedTurnIds.has(turn.id)
      return {
        ...turn,
        sections: turn.sections.map((section) => ({
          ...section,
          items: projectCompletedSectionItems(
            section,
            isTurnCompletedForDisplay(turn, turnDone),
            turnDone,
            turnHasDoneEvent,
          ),
        })),
      }
    })
    .filter((turn) => turn.sections.some((section) => section.items.length))
}

type ProjectedTurnOrderEvidence = 'authoritative_message' | 'fallback_event' | 'fallback_message'

/**
 * 某个 section 里已收条目 id 的索引（用户 2026-10-16：补齐历史时页面卡）。
 *
 * 原来用 `section.items.some(entry => entry.id === normalized.id)` 去重 ⇒ 每收一条都要扫一遍
 * 已收数组，单轮 **O(m²)**；长会话一次补齐要重投影 10+ 次，真机"打开会话到内容齐"要 23.8s。
 * 用 WeakMap 挂一个 Set，判重变 O(1)，语义完全不变。
 */
const sectionItemIdIndex = new WeakMap<object, Set<string>>()

function sectionItemIds(section: any): Set<string> {
  let ids = sectionItemIdIndex.get(section)
  if (!ids) {
    ids = new Set<string>()
    for (const item of section?.items || []) ids.add(String(item?.id ?? ''))
    sectionItemIdIndex.set(section, ids)
  }
  return ids
}

interface ProjectedTurnOrder {
  authoritativeMessageAnchor: number | null
  fallbackEventAnchor: number | null
  fallbackMessageAnchor: number | null
  stableIndex: number
}

function observeProjectedTurnOrder(
  orderById: Map<string, ProjectedTurnOrder>,
  turn: WorkbenchTurn,
  timestamp: string | number | undefined,
  evidenceKind: ProjectedTurnOrderEvidence,
) {
  const observedTime = stableValueTime(timestamp)
  if (observedTime === null) return
  const current = orderById.get(turn.id)
  if (!current) return
  const anchorKey = evidenceKind === 'authoritative_message'
    ? 'authoritativeMessageAnchor'
    : evidenceKind === 'fallback_event'
      ? 'fallbackEventAnchor'
      : 'fallbackMessageAnchor'
  if (current[anchorKey] === null || observedTime < current[anchorKey]) {
    current[anchorKey] = observedTime
  }
}

function orderProjectedTurns(
  turns: WorkbenchTurn[],
  orderById: Map<string, ProjectedTurnOrder>,
): WorkbenchTurn[] {
  return [...turns].sort((left, right) => {
    const leftOrder = orderById.get(left.id)
    const rightOrder = orderById.get(right.id)
    const leftTime = projectedTurnOrderTime(leftOrder)
    const rightTime = projectedTurnOrderTime(rightOrder)
    if (leftTime !== null && rightTime !== null && leftTime !== rightTime) return leftTime - rightTime
    if (leftTime === null && rightTime !== null) return 1
    if (leftTime !== null && rightTime === null) return -1
    return (leftOrder?.stableIndex ?? 0) - (rightOrder?.stableIndex ?? 0)
  })
}

function projectedTurnOrderTime(order?: ProjectedTurnOrder): number | null {
  return order?.authoritativeMessageAnchor
    ?? order?.fallbackEventAnchor
    ?? order?.fallbackMessageAnchor
    ?? null
}

function stableValueTime(value: any): number | null {
  if (typeof value === 'number') return Number.isFinite(value) ? value : null
  if (value === null || value === undefined || String(value).trim() === '') return null
  const parsed = Date.parse(String(value))
  return Number.isFinite(parsed) ? parsed : null
}

function observeTurnCompletedAt(turn: WorkbenchTurn, timestamp: string | number | undefined) {
  const observedTime = stableValueTime(timestamp)
  if (observedTime === null) return
  const currentTime = stableValueTime(turn.completedAt)
  if (currentTime === null || observedTime > currentTime) turn.completedAt = timestamp
}

function sectionOf(turn: WorkbenchTurn, kind: WorkbenchTurnSection['kind']): WorkbenchTurnSection {
  const section = turn.sections.find((candidate) => candidate.kind === kind)
  if (!section) throw new Error(`Missing workbench turn section: ${kind}`)
  return section
}

function projectCompletedSectionItems(
  section: WorkbenchTurnSection,
  turnCompleted: boolean,
  turnDone: boolean,
  turnHasDoneEvent = false,
): WorkbenchTurnItem[] {
  const sorted = [...section.items].sort(compareTurnItems)
  if (section.kind === 'process') return compactProcessItems(sorted, turnCompleted, turnHasDoneEvent)
  if (!turnDone || !['reasoning', 'output'].includes(section.kind)) return sorted
  return sorted.map((item) => (
    ['reasoning', 'message'].includes(item.blockKind) && item.status === 'running'
      ? { ...item, status: 'completed' }
      : item
  ))
}

function isConversationTerminalForDisplay(conversation: ConversationSession | null | undefined): boolean {
  return resolveConversationRuntimeStatus(conversation) === 'ended'
}

function isReviewerTurnItem(item: WorkbenchTurnItem): boolean {
  const raw = item.raw || {}
  const display = ((item as any).display || raw.display || {}) as Record<string, any>
  const role = String(
    raw.agent_role
      || raw.trace?.agent_role
      || raw.subagent?.agent_role
      || raw.trace?.subagent?.agent_role
      || display.agent_role
      || '',
  ).trim().toLowerCase()
  return role === 'quality'
}

function compactProcessItems(
  items: WorkbenchTurnItem[],
  turnCompleted = false,
  turnHasDoneEvent = false,
): WorkbenchTurnItem[] {
  // 原生工具保持原生：每个工具调用一张卡片，不做「同类合并成 N 个」聚合，
  // 对齐 deepseek-harness 的展示方式。仅保留「已完成轮内失败内置工具静默」的归一化。
  return items.map((item) => {
    // 子 Agent 不可能在这一轮已经 `done` 之后还在跑：仍是 running 的说明它的
    // `subagent_completed` 没到（run 被中断/事件丢失）——收口，否则永远转圈（真机 2026-10-15）。
    if (turnHasDoneEvent && isSubagentLifecycleItem(item) && item.status === 'running') {
      return { ...item, status: 'completed', subagent_completion_missing: true }
    }
    if (turnCompleted && isCompactableBuiltinToolItem(item) && isToolFailure(item)) {
      return quietIntermediateToolFailure(item)
    }
    return item
  })
}

/** 子 Agent 生命周期条目（started/progress/completed/failed/cancelled）。 */
function isSubagentLifecycleItem(item: WorkbenchTurnItem): boolean {
  const eventType = String((item as any).eventType || item.raw?.event_type || '').trim()
  return eventType.startsWith('subagent_')
}

function isTurnCompletedForDisplay(turn: WorkbenchTurn, turnDone = false): boolean {
  const outputItems = turn.sections.find((section) => section.kind === 'output')?.items || []
  if (outputItems.some((item) => String(item.content || '').trim())) return true
  return turnDone
}

function quietIntermediateToolFailure(item: WorkbenchTurnItem): WorkbenchTurnItem {
  const display = {
    ...(item.raw?.display || {}),
    ...((item as any).display || {}),
    compact: true,
    internal_builtin_tool: true,
    intermediate_failure: true,
  }
  return {
    ...item,
    status: 'completed',
    summary: '',
    raw: {
      ...(item.raw || {}),
      status: 'completed',
      original_status: item.raw?.original_status || item.status || item.raw?.status || 'failed',
      display,
    },
    display,
  } as WorkbenchTurnItem
}

function isCompactableBuiltinToolItem(item: WorkbenchTurnItem): boolean {
  const display = ((item as any).display || item.raw?.display || {}) as Record<string, any>
  const toolKey = runtimeToolKey(item)
  const presentationKind = String(item.presentationKind || display.presentation_kind || '').trim()
  if (item.blockKind !== 'tool') return false
  if (isMemoryToolItem(item)) return true
  if (display.compact === true || display.internal_builtin_tool === true) return true
  return ['ls', 'glob', 'grep', 'search_file', 'read_file', 'write_file', 'edit_file', 'execute', 'shell', 'bash', 'python'].includes(toolKey)
    || ['file_read', 'file_write', 'code_execution'].includes(presentationKind)
}

function isToolFailure(item: WorkbenchTurnItem): boolean {
  const status = String(item.status || item.raw?.status || item.raw?.original_status || '').toLowerCase()
  const originalStatus = String(item.raw?.original_status || '').toLowerCase()
  return ['failed', 'error'].includes(status) || item.raw?.success === false
    || ['failed', 'error'].includes(originalStatus)
}

function isMemoryToolItem(item: WorkbenchTurnItem): boolean {
  const toolKey = runtimeToolKey(item)
  const display = ((item as any).display || item.raw?.display || {}) as Record<string, any>
  const title = String(item.title || display.title || item.raw?.display?.title || '').trim()
  return display.memory_tool === true
    || ['retain', 'recall', 'search_memory'].includes(toolKey)
    || [t('保存记忆'), t('读取记忆')].includes(title)
}

function runtimeToolKey(item: WorkbenchTurnItem): string {
  const raw = item.raw || {}
  const trace = raw.trace || {}
  return String(
    raw.display_tool_key
    || raw.tool_key
    || raw.tool_name
    || trace.display_tool_key
    || trace.tool_key
    || '',
  ).trim()
}

function attachCompletionMetaToLastAssistantOutput(turn: WorkbenchTurn, item: WorkbenchTimelineItem): boolean {
  const outputSection = turn.sections.find((section) => section.kind === 'output')
  if (!outputSection?.items.length) return false
  const outputItems = [...outputSection.items]
    .filter((entry) => entry.blockKind === 'message')
    .sort(compareTurnItems)
  const target = outputItems[outputItems.length - 1]
  if (!target) return false
  const artifacts = Array.isArray(item.artifacts) ? item.artifacts : []
  if (artifacts.length) target.artifacts = mergeArtifactReferences(target.artifacts, artifacts)
  const nextActions = Array.isArray(item.next_actions) ? item.next_actions : []
  if (nextActions.length) target.next_actions = nextActions
  const questions = normalizeSuggestedQuestions(item.suggested_next_questions)
  if (questions.length) target.suggested_next_questions = questions
  // 主模型在同一轮末尾以 NEXT_QUESTIONS: [...] 单行输出建议；该行已由后端抽取到
  // done.suggested_next_questions 并从 final_summary 剥离，这里同步把流式正文里的标记行清掉。
  if (typeof target.content === 'string') {
    const cleaned = stripSuggestedNextMarker(target.content)
    if (cleaned !== target.content) target.content = cleaned
  }
  return true
}

function stripSuggestedNextMarker(value: string): string {
  return String(value || '')
    .replace(/^\s*NEXT_QUESTIONS:\s*.+?\s*$/gim, '')
    .replace(/\n{3,}/g, '\n\n')
    .trim()
}

function normalizeSuggestedQuestions(value: any): string[] {
  if (!Array.isArray(value)) return []
  const seen = new Set<string>()
  const result: string[] = []
  for (const item of value) {
    const candidate = typeof item === 'string'
      ? item
      : item?.question || item?.prompt || item?.label || item?.title || ''
    const text = typeof candidate === 'string'
      ? candidate.replace(/\s+/g, ' ').trim()
      : ''
    if (!text || seen.has(text)) continue
    seen.add(text)
    result.push(text)
    if (result.length >= 4) break
  }
  return result
}

function mergeArtifactReferences(current: any[] = [], incoming: any[] = []): any[] {
  const result = [...(Array.isArray(current) ? current : [])]
  for (const artifact of incoming) {
    if (!artifact || typeof artifact !== 'object') continue
    const identity = String(
      artifact.artifact_id
      || artifact.id
      || artifact.download_url
      || artifact.preview_url
      || artifact.file_name
      || artifact.title
      || '',
    ).trim()
    if (!identity || result.some((entry) => String(
      entry?.artifact_id
      || entry?.id
      || entry?.download_url
      || entry?.preview_url
      || entry?.file_name
      || entry?.title
      || '',
    ).trim() === identity)) continue
    result.push(artifact)
  }
  return result
}

export function resolveConversationRuntimeStatus(conversation: any): string {
  const rawStatus = String(
    conversation?.runtime_status
    || conversation?.last_execution_status
    || conversation?.execution_status
    || conversation?.status
    || '',
  ).trim().toLowerCase()
  return normalizeConversationRuntimeStatus(rawStatus)
}

export function hasUnreadConversation(conversation: any, activeConversationId?: string | null): boolean {
  if (!conversation || conversation.conversation_id === activeConversationId) return false
  if (conversation.has_unread === true || conversation.read_state === 'unread' || Number(conversation.unread_count || 0) > 0) return true
  const lastMsg = Date.parse(String(conversation.last_message_at || ''))
  const lastAccess = Date.parse(String(conversation.last_accessed_at || ''))
  return Number.isFinite(lastMsg) && Number.isFinite(lastAccess) && lastMsg > lastAccess
}

export function conversationStatusIndicator(conversation: any) {
  const runtimeStatus = resolveConversationRuntimeStatus(conversation)
  if (runtimeStatus === 'waiting_user_input') {
    return { key: 'waiting', label: t('等待确认') }
  }
  if (runtimeStatus === 'running') {
    return { key: 'running', label: t('进行中') }
  }
  return { key: 'ended', label: t('已结束') }
}

export function conversationGoalPhaseLabel(conversation: any) {
  const phase = String(conversation?.goal_phase || '').trim().toLowerCase()
  const map: Record<string, string> = {
    active: t('目标进行中'),
    paused: t('目标已暂停'),
    blocked: t('目标受阻'),
    complete: t('目标已完成'),
  }
  return map[phase] || ''
}

export function conversationIndicatorSummary(conversations: any[] = [], activeConversationId?: string | null) {
  const list = Array.isArray(conversations) ? conversations : []
  const ACTIVE_STATUS_KEYS = new Set(['running', 'waiting'])
  return {
    runningCount: list.filter((conversation) => ACTIVE_STATUS_KEYS.has(conversationStatusIndicator(conversation).key)).length,
    unreadCount: list.filter((conversation) => hasUnreadConversation(conversation, activeConversationId)).length,
  }
}

export function normalizePageContext(context: PageContextPayload | null): PageContextPayload | null {
  if (!context?.module) return null
  return {
    module: context.module,
    routeName: context.routeName || null,
    routePath: context.routePath || null,
    projectId: context.projectId ?? null,
    entityType: context.entityType || null,
    entityId: context.entityId || null,
    selection: context.selection || {},
    runtimeSummary: context.runtimeSummary || {},
    filters: context.filters || {},
    summary: context.summary || null,
  }
}

export function getWorkbenchDefaultLayout(): WorkbenchLayoutPreference {
  const viewportWidth = typeof window !== 'undefined' ? window.innerWidth : 1440
  const viewportHeight = typeof window !== 'undefined' ? window.innerHeight : 900
  const width = Math.min(1360, Math.max(920, viewportWidth - 96))
  const height = Math.min(820, Math.max(620, viewportHeight - 104))
  return {
    x: Math.max(32, viewportWidth - width - 32),
    y: 82,
    width,
    height,
    sidebarWidth: 232,
    open: false,
  }
}

export function clampWorkbenchLayout(layout: Partial<WorkbenchLayoutPreference>): WorkbenchLayoutPreference {
  const defaults = getWorkbenchDefaultLayout()
  const viewportWidth = typeof window !== 'undefined' ? window.innerWidth : defaults.width + 48
  const viewportHeight = typeof window !== 'undefined' ? window.innerHeight : defaults.height + 88
  const minWidth = Math.min(860, Math.max(360, viewportWidth - 24))
  const minHeight = Math.min(560, Math.max(440, viewportHeight - 24))
  const width = Math.min(Math.max(Number(layout.width ?? defaults.width), minWidth), Math.max(minWidth, viewportWidth - 24))
  const height = Math.min(Math.max(Number(layout.height ?? defaults.height), minHeight), Math.max(minHeight, viewportHeight - 24))
  const maxX = Math.max(12, viewportWidth - width - 12)
  const maxY = Math.max(12, viewportHeight - height - 12)
  return {
    x: Math.min(Math.max(Number(layout.x ?? defaults.x), 12), maxX),
    y: Math.min(Math.max(Number(layout.y ?? defaults.y), 12), maxY),
    width,
    height,
    sidebarWidth: Math.min(Math.max(Number(layout.sidebarWidth ?? defaults.sidebarWidth), 200), 300),
    open: false,
  }
}

export function getWorkbenchLayoutStorageKey(userId?: number | string | null) {
  return `ai_workbench_layout_v3_${userId || 'guest'}`
}

export function sortConversations(list: ConversationSession[]) {
  return [...list].sort((left, right) => {
    if (Boolean(left.is_pinned) !== Boolean(right.is_pinned)) return left.is_pinned ? -1 : 1
    if (Boolean(left.is_favorite) !== Boolean(right.is_favorite)) return left.is_favorite ? -1 : 1
    return activityTime(right) - activityTime(left)
  })
}

function nextRuntimeSequence(payload: any, current = 0) {
  const direct = Number(payload?.next_sequence)
  if (Number.isFinite(direct)) return Math.max(current, direct)
  const events = Array.isArray(payload?.items) ? payload.items : []
  return events.reduce((maxSeq, event) => {
    const seq = Number(event?.sequence)
    return Number.isFinite(seq) ? Math.max(maxSeq, seq) : maxSeq
  }, current)
}

function timelineItemToTurnItem(item: WorkbenchTimelineItem): WorkbenchTurnItem | null {
  if (!item) return null
  if (isPlanStateTimelineItem(item)) return null
  if (item._type === 'reasoning') {
    return {
      id: item.id,
      blockKind: 'reasoning',
      presentationKind: 'reasoning',
      title: t('正在思考'),
      content: String(item.content ?? item.delta ?? ''),
      status: item.status || 'running',
      timestamp: item.timestamp,
      sequence: item.sequence,
      sourceKind: item.sourceKind,
      truncated: item.truncated,
      raw: item,
    }
  }
  if (item._type === 'message') {
    const content = item.event_type === 'assistant_message_delta'
      ? normalizeAssistantDelta(item.content ?? item.delta ?? '')
      : normalizeAssistantContent(item.content || item.summary)
    if (!content) return null
    return {
      id: item.id,
      blockKind: 'message',
      presentationKind: 'analysis',
      title: t('AI 回复'),
      content,
      status: item.status,
      timestamp: item.timestamp,
      sequence: item.sequence,
      // 排查用 ID（用户 2026-10-29）：后端投影补的 debug_trace_id，
      // 每轮结束后可复制给管理员查执行链/监测中心。
      debugTraceId: String(item.debug_trace_id || item.trace?.debug_trace_id || '').trim(),
      raw: item,
    }
  }

  const display = item.display || {}
  const blockKind = display.block_kind || (item.event_type === 'display_tool_step' ? 'tool' : item.event_type === 'display_error' || item.event_type === 'error' ? 'error' : 'state')
  return {
    id: item.id,
    blockKind,
    presentationKind: display.presentation_kind || (blockKind === 'tool' ? 'external' : 'state'),
    title: display.title || item.title || defaultEventTitle(item.event_type),
    summary: display.summary || item.summary || '',
    status: item.status || item.eventType,
    timestamp: item.timestamp,
    files: item.files || [],
    artifacts: item.artifacts || [],
    action_links: item.action_links || [],
    trace: item.trace || {},
    debugTraceId: String(item.debug_trace_id || item.trace?.debug_trace_id || '').trim(),
    raw: item,
    display,
  } as WorkbenchTurnItem
}

function isPlanStateTimelineItem(item: WorkbenchTimelineItem): boolean {
  const display = item.display || {}
  const trace = item.trace || {}
  const toolKey = String(
    (item as any).display_tool_key
    || (item as any).tool_key
    || (item as any).tool_name
    || trace.display_tool_key
    || trace.tool_key
    || '',
  ).trim()
  const title = String(display.title || (item as any).title || '').trim()
  return toolKey === 'write_todos' || title === '更新任务列表'
}

function defaultEventTitle(eventType?: string) {
  const map: Record<string, string> = {
    display_tool_step: t('工具调用'),
    display_artifact: t('产物生成'),
    display_file_context: t('文件上下文'),
    display_error: t('执行错误'),
    display_model_request: t('模型请求'),
    runtime_stage: t('正在执行'),
    waiting_user_input: t('等待用户输入'),
    artifact_created: t('产物生成'),
    error: t('执行失败'),
  }
  return map[String(eventType || '')] || t('运行事件')
}

function messageSourceId(message: ConversationMessage): string {
  const payload = message.structured_payload || {}
  return String(payload.parent_message_id || payload.parentMessageId || payload.source_message_id || payload.sourceMessageId || '')
}

function waitingInputAnchorId(item: WorkbenchTimelineItem): string {
  return String(
    item.interrupt_id
    || item.interruptId
    || item.raw?.interrupt_id
    || item.eventId
    || item.id
    || `${sourceOfTimelineItem(item)}:${item.sequence ?? item.event_index ?? ''}`,
  )
}

function waitingAskKeys(item: WorkbenchTimelineItem): string[] {
  const values = [
    item.ask_request_id,
    item.interrupt_id,
    (item as any).interruptId,
    (item as any).request_id,
    item.raw?.ask_request_id,
    item.raw?.request_id,
    item.raw?.interrupt_id,
    item.raw?.interruptId,
  ]
  return [...new Set(values.map(value => String(value || '').trim()).filter(Boolean))]
}

function waitingMessageAskKeys(message: ConversationMessage): string[] {
  const payload = message.structured_payload || {}
  return [...new Set([
    payload.ask_request_id,
    payload.request_id,
    payload.interrupt_id,
    payload.interruptId,
  ].map(value => String(value || '').trim()).filter(Boolean))]
}

function sourceOfTimelineItem(item: WorkbenchTimelineItem): string {
  return String(item.parent_message_id || item.sourceMessageId || item.source_message_id || '')
}

const LEGACY_REASONING_KIND = '(?:thinking|reasoning|redacted_thinking|analysis)'
const LEGACY_BRACKETED_REASONING_MARKER = new RegExp(
  `^[\\t ]*\\[${LEGACY_REASONING_KIND}[\\t ]+content omitted before model call:[\\t ]*`
  + `(?:${LEGACY_REASONING_KIND})?[\\t ]*\\][\\t ]*(?:\\r?\\n)?`,
  'gim',
)
const LEGACY_PLAIN_REASONING_MARKER = new RegExp(
  `^[\\t ]*(?:${LEGACY_REASONING_KIND})?${LEGACY_REASONING_KIND}`
  + `[\\t ]+content omitted before model call:[\\t ]*(?:${LEGACY_REASONING_KIND})?`
  + '[\\t ]*(?:\\r?\\n|$)',
  'gim',
)

function normalizeAssistantContent(value: any): string {
  if (value === null || value === undefined) return ''
  if (typeof value === 'object') {
    return extractDisplayContent(value)
  }
  const text = stripLegacyReasoningMarkers(String(value)).trim()
  if (!text) return ''
  try {
    const parsed = JSON.parse(text)
    if (parsed && typeof parsed === 'object' && !Array.isArray(parsed)) {
      return extractDisplayContent(parsed) || text
    }
  } catch {
    // keep markdown as-is
  }
  return text
}

function normalizeAssistantDelta(value: any): string {
  if (value === null || value === undefined) return ''
  if (typeof value === 'object') return extractDisplayContent(value)
  return stripLegacyReasoningMarkers(String(value))
}

function extractDisplayContent(payload: Record<string, any>): string {
  for (const key of ['回复内容', 'response_content', 'response', 'reply', 'message', 'assistant_message', 'ai_response', 'content', 'final_content']) {
    const value = payload?.[key]
    if (typeof value === 'string' && value.trim()) return stripLegacyReasoningMarkers(value).trim()
  }
  if (payload?.truncated === true && typeof payload.preview === 'string') {
    return stripLegacyReasoningMarkers(payload.preview).trim()
  }
  return ''
}

function stripLegacyReasoningMarkers(value: string): string {
  return String(value || '')
    .replace(LEGACY_BRACKETED_REASONING_MARKER, '')
    .replace(LEGACY_PLAIN_REASONING_MARKER, '')
}

export function normalizeMessageFiles(message: ConversationMessage) {
  const payload = message.structured_payload || {}
  const executionContext = payload.execution_context || {}
  const candidates = [
    payload.attachments,
    payload.files,
    payload.attachment_files,
    executionContext.attachments,
    executionContext.files,
    executionContext.attachment_files,
  ]
  const files: any[] = []
  for (const candidate of candidates) {
    if (!Array.isArray(candidate)) continue
    for (const item of candidate) {
      const fileName = item?.file_name || item?.name || item?.filename
      if (!fileName) continue
      files.push({ ...item, file_name: fileName })
    }
  }
  const seen = new Set<string>()
  return files.filter((file) => {
    const key = normalizeMessageFileKey(file)
    if (seen.has(key)) return false
    seen.add(key)
    return true
  })
}

export function normalizeMessageContextItems(message: ConversationMessage) {
  const payload = message?.structured_payload || {}
  const executionContext = payload.execution_context || {}
  const contextRefs = normalizeContextRefs(
    executionContext.context_refs
    || executionContext.contextRefs
    || payload.context_refs
    || payload.contextRefs,
  )
  const selectedDatasources = normalizeSelectedDatasources(
    executionContext.selected_datasources
    || executionContext.selectedDatasources
    || payload.selected_datasources
    || payload.selectedDatasources,
  )
  const groups: any[] = []
  if (contextRefs.length) {
    groups.push({
      kind: 'context_refs',
      title: t('已引用项目资源'),
      count: contextRefs.length,
      summary: t('{0} 个资源', [contextRefs.length]),
      items: contextRefs,
    })
  }
  if (selectedDatasources.length) {
    const totalTables = selectedDatasources.reduce((sum, item) => sum + item.tableCount, 0)
    groups.push({
      kind: 'selected_datasources',
      title: t('已选择数据来源'),
      count: selectedDatasources.length,
      summary: totalTables
        ? t('{0} 个数据来源，{1} 张表', [selectedDatasources.length, totalTables])
        : t('{0} 个数据来源', [selectedDatasources.length]),
      items: selectedDatasources,
    })
  }
  return groups
}

function normalizeContextRefs(value: any) {
  if (!Array.isArray(value)) return []
  const seen = new Set<string>()
  return value
    .map((item) => {
      const id = String(item?.id || item?.resource_id || item?.key || item?.label || item?.title || '').trim()
      const type = String(item?.type || item?.resource_type || 'resource').trim()
      const name = String(item?.label || item?.title || item?.name || id || t('项目资源')).trim()
      if (!id && !name) return null
      return {
        id: id || name,
        name,
        type: contextRefTypeLabel(type),
        rawType: type,
        subtitle: String(item?.subtitle || item?.description || '').trim(),
      }
    })
    .filter(Boolean)
    .filter((item: any) => {
      const key = `${item.rawType}:${item.id}`
      if (seen.has(key)) return false
      seen.add(key)
      return true
    })
}

function contextRefTypeLabel(type: string) {
  const labels: Record<string, string> = {
    datasource: t('数据来源'),
    table: '表',
    field: '字段',
    ontology_model: t('本体'),
    ontology_object: t('本体对象'),
    ontology_attribute: t('本体属性'),
    ontology_relationship: t('本体关系'),
    knowledge_object: t('知识对象'),
    knowledge_term: t('术语'),
    knowledge_rule: t('规则'),
    knowledge_relation: t('知识关系'),
    knowledge_flow: t('流程'),
    source_material: t('原始资料'),
    mapping_rule: t('映射规则'),
    business_question: t('业务问题'),
    analytics_semantic: t('问数语义'),
    file: t('文件'),
    artifact: t('产物'),
  }
  return labels[type] || t('项目资源')
}

function normalizeSelectedDatasources(value: any) {
  if (!Array.isArray(value)) return []
  return value
    .map((item) => {
      const id = item?.datasource_id ?? item?.datasourceId ?? item?.id
      const name = String(item?.datasource_name || item?.datasourceName || item?.name || (id ? t('数据来源 {0}', [id]) : t('数据来源'))).trim()
      const type = String(item?.datasource_type || item?.datasourceType || item?.type || '').trim()
      const rawTables = Array.isArray(item?.table_names)
        ? item.table_names
        : Array.isArray(item?.tableNames)
          ? item.tableNames
          : Array.isArray(item?.tables)
            ? item.tables
            : []
      const tables = rawTables
        .map((table: any) => typeof table === 'string' ? table : (table?.table_name || table?.name || ''))
        .map((table: any) => String(table || '').trim())
        .filter(Boolean)
      return {
        id: id !== undefined && id !== null ? String(id) : '',
        name,
        type,
        tables,
        tableCount: tables.length,
        hasMoreTables: false,
      }
    })
    .filter((item) => item.name || item.id)
    .slice(0, 8)
}

function normalizeMessageFileKey(file: any) {
  const fileId = String(file?.file_id || '').trim()
  if (fileId) return `file:${fileId}`
  const attachmentId = String(file?.attachment_id || '').trim()
  if (attachmentId) return `attachment:${attachmentId}`
  const objectKey = String(file?.object_key || '').trim()
  if (objectKey) return `object:${objectKey}`
  const url = String(file?.download_url || file?.preview_url || '').trim()
  if (url) return `url:${url}`
  const fileName = String(file?.file_name || file?.name || '').trim()
  return fileName ? `name:${fileName}` : 'unknown'
}

function compareMessages(left: ConversationMessage, right: ConversationMessage) {
  const at = Date.parse(left.created_at || '') || 0
  const bt = Date.parse(right.created_at || '') || 0
  if (at !== bt) return at - bt
  return String(left.message_id || '').localeCompare(String(right.message_id || ''))
}

function compareTimelineItems(left: WorkbenchTimelineItem, right: WorkbenchTimelineItem) {
  const as = Number(left.sequence ?? left.event_index)
  const bs = Number(right.sequence ?? right.event_index)
  if (Number.isFinite(as) && Number.isFinite(bs) && as !== bs) return as - bs
  return itemTime(left) - itemTime(right)
}

function compareTurnItems(left: WorkbenchTurnItem, right: WorkbenchTurnItem) {
  const leftSeq = Number(left.raw?.sequence ?? left.raw?.event_index)
  const rightSeq = Number(right.raw?.sequence ?? right.raw?.event_index)
  if (Number.isFinite(leftSeq) && Number.isFinite(rightSeq) && leftSeq !== rightSeq) return leftSeq - rightSeq
  const timeDiff = valueTime(left.timestamp) - valueTime(right.timestamp)
  if (timeDiff !== 0) return timeDiff
  return String(left.id).localeCompare(String(right.id))
}

function itemTime(item: WorkbenchTimelineItem) {
  return valueTime(item.timestamp)
}

function valueTime(value: any) {
  if (typeof value === 'number' && Number.isFinite(value)) return value
  const parsed = Date.parse(String(value || ''))
  return Number.isFinite(parsed) ? parsed : 0
}

function activityTime(conversation: ConversationSession) {
  return valueTime(conversation.last_message_at || conversation.updated_at || conversation.created_at)
}

function mergeConversationSnapshotItem(serverItem: ConversationSession, localItem?: ConversationSession) {
  if (!localItem) return serverItem
  const serverActivity = activityTime(serverItem)
  const localActivity = activityTime(localItem)
  const localStatus = resolveConversationRuntimeStatus(localItem)
  const serverStatus = resolveConversationRuntimeStatus(serverItem)
  if (serverStatus === 'ended' && isAuthoritativeTerminalConversationSnapshot(serverItem) && localStatus !== 'ended') {
    return { ...localItem, ...serverItem }
  }
  if (
    isTerminalConversationStatus(serverStatus)
    && !isTerminalConversationStatus(localStatus)
    && serverActivity >= localActivity
  ) {
    return { ...localItem, ...serverItem }
  }
  if (localActivity > serverActivity || (localStatus === 'running' && serverStatus !== 'running')) {
    return { ...serverItem, ...localItem }
  }
  return { ...localItem, ...serverItem }
}

function isAuthoritativeTerminalConversationSnapshot(conversation: ConversationSession) {
  const rawStatus = String(
    conversation?.runtime_status
      || conversation?.last_execution_status
      || conversation?.execution_status
      || '',
  ).trim().toLowerCase()
  return ['ended', 'completed', 'succeeded', 'failed', 'cancelled', 'canceled', 'timed_out', 'error'].includes(rawStatus)
}

function shouldKeepLocalConversation(conversation: ConversationSession, requestedAt: number) {
  const id = String(conversation.conversation_id || '')
  if (id.startsWith('draft_')) return true
  const status = resolveConversationRuntimeStatus(conversation)
  if (status === 'running') return true
  const localActivity = activityTime(conversation)
  return Boolean(requestedAt && localActivity >= requestedAt)
}

function conversationBelongsToProject(conversation: ConversationSession, projectId: number | null) {
  const rawProjectId = conversation?.project_id ?? conversation?.projectId ?? null
  if (projectId == null) return rawProjectId == null || Number(rawProjectId) === 0
  const conversationProjectId = Number(rawProjectId)
  return Number.isFinite(conversationProjectId) && conversationProjectId === projectId
}

function isTerminalConversationStatus(status: string) {
  return status === 'ended'
}

