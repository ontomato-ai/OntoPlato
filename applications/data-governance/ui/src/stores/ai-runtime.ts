import { apiUrl } from '@/utils/request'
import { browserStorage as localStorage } from '@/utils/browserStorage.js'
import { computed, nextTick, ref, watch } from 'vue'
import { defineStore } from 'pinia'
import { aiRuntime } from '@/api'
import {
  dispatchBusinessRefreshFromReplayPage,
  dispatchBusinessRefreshOnce,
} from '@/utils/businessRefresh.js'
import {
  normalizeProjectId,
  resolveConversationProjectId,
} from '@/utils/projectRequestContext.js'
import { createLatestRequestCoordinator } from '@/utils/trailingRefreshCoordinator.js'
import { appendUniqueUploadItems, createUploadFileKey } from './ai-workbench/uploadQueue.js'
import { partitionUploadItems } from './ai-workbench/uploadBatching.js'
import { requestFileIntakePlan } from '@/utils/fileIntakePlanBus.js'
import {
  pinConversation,
  registerConversationCacheEvictor,
  retainConversation,
} from './ai-workbench/conversationCacheRetention.js'
import {
  isRetriableRuntimeStreamError,
  runtimeStreamReconnectDelayMs,
} from './ai-workbench/runtimeStreamPolicy'
import {
  applyRuntimeEvent,
  clampWorkbenchLayout,
  conversationIndicatorSummary,
  getWorkbenchDefaultLayout,
  getWorkbenchLayoutStorageKey,
  hasUnreadConversation,
  mergeConversationListSnapshot,
  mergeRuntimeTimelineItems,
  normalizeConversationDetail,
  normalizeConversationList,
  normalizePageContext,
  normalizeRuntimeReplay,
  projectThreadTurns,
  replayRuntimeEventsFully,
  resolveConversationRuntimeStatus,
  sortConversations,
  unwrapApiPayload,
} from './ai-workbench/projection'
import type {
  ConversationSession,
  EnsureWorkbenchConversationOptions,
  PageContextPayload,
  RuntimeView,
  ThreadDetail,
  TriggerExecutionPayload,
  WorkbenchLayoutPreference,
  WorkbenchUploadItem,
} from './ai-workbench/types'
import {
  buildCredentialResumePayload,
  buildUserInputResumePayload,
  isWaitingForUserInput,
} from './ai-workbench/runtimeLifecycle.js'
import {
  extractAiTodoSnapshot,
  mergeAiAgentStateSnapshot,
  patchAiAgentStateAtSequence,
} from '@/components/ai/aiTaskProgressModel.js'
import { isDraftConversationId } from '@/utils/askSubmission.js'
import {
  buildRuntimeStreamErrorMessage,
  extractRuntimeStreamErrorDetail,
} from '@/utils/runtimeStreamError.js'
import { t } from '@/i18n'


type StreamState = {
  conversationId: string
  sourceMessageId: string
  controller: AbortController
  status: 'running' | 'stopping'
  mode?: 'turn' | 'follow' | 'resume'
}

export const useConversationListStore = defineStore('aiRuntime.conversationList', () => {
  const items = ref<ConversationSession[]>([])
  const loading = ref(false)
  /** 是否还有下一页（服务端 `has_more`；用户 2026-10-16：左栏"加载更多会话"）。 */
  const hasMore = ref(false)
  /** 正在加载下一页（与首屏 `loading` 分开，避免翻页把整列表打回 loading 态）。 */
  const loadingMore = ref(false)
  const error = ref('')
  const conversationListRequestCoordinator = createLatestRequestCoordinator()
  const conversationListScopeProjectId = ref<number | null | undefined>(undefined)

  function fetch(params: {
    projectId?: number | null
    module?: string | null
    status?: string | null
    executionStatus?: string | null
    limit?: number
    /** >0 表示"翻下一页"：结果**追加**到现有列表（去重），而不是替换。 */
    offset?: number
  } = {}) {
    const requestedAt = Date.now()
    const offset = Math.max(0, Number(params.offset || 0))
    const append = offset > 0
    /**
     * 不再默认只取 active（用户 2026-09-25）。
     *
     * 原来这里写死 `status: params.status || 'active'`：归档（status=archived）的会话
     * 永远不会出现在本地列表里，于是归档后只要发生一次列表刷新（15 秒的会话指示轮询就会刷），
     * 该会话就"消失"、归档列表也空掉。
     * 现在不传 status（后端不传即返回全部），界面按 status 自行分流「活跃 / 已归档」，
     * 归档后无论怎么刷新都还在。
     */
    const statusFilter = params.status || null
    const requestKey = JSON.stringify({
      projectId: params.projectId ?? null,
      module: params.module || null,
      status: statusFilter || 'all',
      executionStatus: params.executionStatus || null,
      limit: params.limit || 80,
      offset,
    })
    const requestedProjectId = params.projectId == null ? null : Number(params.projectId)
    if (conversationListScopeProjectId.value !== requestedProjectId) {
      conversationListScopeProjectId.value = requestedProjectId
      items.value = items.value.filter((item) => conversationBelongsToProject(item, requestedProjectId))
    }
    return conversationListRequestCoordinator.run(requestKey, async (lifecycle) => {
      if (append) loadingMore.value = true
      else loading.value = true
      try {
        const payload = await aiRuntime.listConversations({
          project_id: params.projectId ?? undefined,
          module: params.module || undefined,
          status: statusFilter || undefined,
          execution_status: params.executionStatus || undefined,
          limit: params.limit || 80,
          offset: offset || undefined,
        })
        const normalized = normalizeConversationList(payload)
        const body = unwrapApiPayload(payload) || {}
        const nextHasMore = Boolean(body?.has_more)
        if (append) {
          // 翻页：**追加 + 去重**（offset 分页在数据变动时可能重发同一条，去重比覆盖安全）
          const known = new Set(items.value.map((item) => item.conversation_id))
          const appended = normalized.filter((item) => item && !known.has(item.conversation_id))
          const merged = sortConversations([...items.value, ...appended])
          if (lifecycle.isCurrent()) {
            items.value = merged
            hasMore.value = nextHasMore
          }
          return merged
        }
        const nextItems = mergeConversationListSnapshot(normalized, items.value, {
          requestedAt,
          projectId: params.projectId ?? null,
        })
        /**
         * 用户 2026-10-16：**首屏刷新不能把用户翻出来的页丢掉**。
         * 列表有 15 秒级的运行态轮询（offset=0 覆盖式刷新），若直接替换，用户"加载更多"到的
         * 第 2..N 页会被一次后台刷新砍回第一页（真机复现：滚到 301 条后又被重置成 80 条）。
         * 口径：第一页照旧重排，**已加载的后续页按原相对顺序接在后面**（按 id 去重）。
         */
        const pageSize = Number(params.limit || 80)
        if (items.value.length > pageSize) {
          const fresh = new Set(nextItems.map((item) => item.conversation_id))
          const carried = items.value.filter((item) => item && !fresh.has(item.conversation_id))
          if (carried.length) {
            const carriedIds = new Set(carried.map((item) => item.conversation_id))
            const merged = [...nextItems, ...carried].filter((item) => (
              item && (fresh.has(item.conversation_id) || carriedIds.has(item.conversation_id))
            ))
            if (lifecycle.isCurrent()) {
              items.value = merged
              hasMore.value = nextHasMore
            }
            return merged
          }
        }
        if (lifecycle.isCurrent()) {
          items.value = nextItems
          hasMore.value = nextHasMore
        }
        return nextItems
      } catch (err: any) {
        if (lifecycle.isCurrent()) error.value = err?.message || t('加载会话列表失败')
        throw err
      } finally {
        if (lifecycle.isCurrent()) {
          loading.value = false
          loadingMore.value = false
        }
      }
    })
  }

  function upsert(conversation: Partial<ConversationSession>) {
    if (!conversation?.conversation_id) return
    const existing = items.value.find((item) => item.conversation_id === conversation.conversation_id)
    const next = existing ? { ...existing, ...conversation } as ConversationSession : conversation as ConversationSession
    if (conversationListScopeProjectId.value !== undefined
      && !conversationBelongsToProject(next, conversationListScopeProjectId.value)) return
    items.value = sortConversations([
      next,
      ...items.value.filter((item) => item.conversation_id !== next.conversation_id),
    ])
  }

  function remove(conversationId: string) {
    items.value = items.value.filter((item) => item.conversation_id !== conversationId)
  }

  function markRead(conversationId: string) {
    items.value = items.value.map((item) => item.conversation_id === conversationId
      ? { ...item, has_unread: false, unread_count: 0, read_state: 'read', last_accessed_at: new Date().toISOString() }
      : item)
  }

  function setRuntimeStatus(conversationId: string, status: string) {
    upsert({
      conversation_id: conversationId,
      runtime_status: status,
      last_execution_status: status,
      updated_at: new Date().toISOString(),
    })
  }

  return { items, loading, hasMore, loadingMore, error, fetch, upsert, remove, markRead, setRuntimeStatus }
})

export const useActiveConversationStore = defineStore('aiRuntime.activeConversation', () => {
  const activeId = ref<string | null>(null)
  const detailsByConversation = ref<Record<string, ThreadDetail>>({})
  const agentStateByConversation = ref<Record<string, any>>({})
  // 会话 Token 用量投影（AI 对话框底部统计条）：只在会话打开/轮次结束时刷新，
  // 运行中由外层按需轮询，避免每个事件都打一次接口。
  const usageByConversation = ref<Record<string, any>>({})
  // 同一会话的用量请求去重（并发调用共用同一个 Promise）。
  const usageStatsRequests = new Map<string, Promise<any>>()
  const loading = ref(false)
  const error = ref('')

  const detail = computed(() => activeId.value ? detailsByConversation.value[activeId.value] || null : null)

  // 当前正在看的会话永久保留；超出保留上限时把最旧的会话缓存清掉（会话级缓存唯一口径）
  watch(activeId, (id) => { pinConversation(String(id || '')) })
  registerConversationCacheEvictor((conversationId: string) => {
    const { [conversationId]: _detail, ...restDetails } = detailsByConversation.value
    detailsByConversation.value = restDetails
    const { [conversationId]: _state, ...restStates } = agentStateByConversation.value
    agentStateByConversation.value = restStates
    const { [conversationId]: _usage, ...restUsage } = usageByConversation.value
    usageByConversation.value = restUsage
    usageStatsRequests.delete(conversationId)
  })

  async function fetchDetail(conversationId: string, options: { replayEvents?: boolean } = {}) {
    if (!conversationId) return null
    loading.value = true
    // Agent state contains the durable plan/interrupt snapshot and is useful
    // before the potentially large transcript has finished loading. Start it
    // at the same time as the detail request so the plan pill and ask card do
    // not remain blank while replay pagination is still in flight.
    const agentStatePromise = fetchAgentState(conversationId).catch(() => null)
    // 面向会话的用量统计同理：与详情/状态并行取，谁先回来谁先更新自己的投影。
    const usageStatsPromise = fetchUsageStats(conversationId).catch(() => null)
    try {
      const detail = normalizeConversationDetail(await aiRuntime.getConversation(conversationId))
      detailsByConversation.value = {
        ...detailsByConversation.value,
        [conversationId]: detail,
      }
      // Do not make transcript replay wait on the state request either. Both
      // are independent durable reads; whichever returns first can update its
      // own projection while the other continues in the background.
      void agentStatePromise
      void usageStatsPromise
      return detail
    } catch (err: any) {
      error.value = err?.message || t('加载会话详情失败')
      throw err
    } finally {
      loading.value = false
    }
  }

  async function fetchAgentState(conversationId: string) {
    if (!conversationId || String(conversationId).startsWith('draft_')) return null
    const payload = await aiRuntime.getAgentState(conversationId)
    const state = unwrapApiPayload(payload) || {}
    const current = agentStateByConversation.value[conversationId] || {}
    const merged = mergeAiAgentStateSnapshot(current, state)
    agentStateByConversation.value = {
      ...agentStateByConversation.value,
      [conversationId]: merged,
    }
    return merged
  }

  /**
   * 拉取会话 Token 用量与上下文占用（底部统计条数据来源）。
   *
   * 只做投影读取：失败不当成错误抛给界面（统计条缺数据就不显示），
   * 避免 AI 用量读取失败影响正常对话。
   */
  async function fetchUsageStats(conversationId: string) {
    const id = String(conversationId || '').trim()
    if (!id || id.startsWith('draft_')) return null
    // 同一会话的并发请求合并成一次（详情加载 / 运行中轮询 / 终态补取会同时打过来）。
    const inFlight = usageStatsRequests.get(id)
    if (inFlight) return inFlight
    const request = (async () => {
      try {
        const payload = await aiRuntime.getConversationUsageStats(id)
        const stats = unwrapApiPayload(payload) || null
        if (!stats || typeof stats !== 'object') return null
        usageByConversation.value = {
          ...usageByConversation.value,
          [id]: stats,
        }
        return stats
      } finally {
        usageStatsRequests.delete(id)
      }
    })()
    usageStatsRequests.set(id, request)
    return request
  }

  function patchAgentState(
    conversationId: string,
    patch: Record<string, any> = {},
    sequence?: unknown,
  ) {
    if (!conversationId || !patch || typeof patch !== 'object') return false
    const current = agentStateByConversation.value[conversationId] || {}
    const next = patchAiAgentStateAtSequence(current, patch, sequence)
    if (next === current) return false
    agentStateByConversation.value = {
      ...agentStateByConversation.value,
      [conversationId]: next,
    }
    return true
  }

  function setActive(conversationId: string | null) {
    activeId.value = conversationId
  }

  function setDraft(detail: ThreadDetail) {
    if (!detail.conversation?.conversation_id) return
    detailsByConversation.value = {
      ...detailsByConversation.value,
      [detail.conversation.conversation_id]: detail,
    }
    activeId.value = detail.conversation.conversation_id
  }

  function appendMessage(conversationId: string, message: any, conversation: ConversationSession) {
    const detail = detailsByConversation.value[conversationId] || { conversation, messages: [], attachments: [], contextItems: [] }
    detailsByConversation.value = {
      ...detailsByConversation.value,
      [conversationId]: {
        ...detail,
        conversation,
        messages: [...(detail.messages || []), message],
      },
    }
  }

  function updateConversation(conversationId: string, patch: Partial<ConversationSession>) {
    const detail = detailsByConversation.value[conversationId]
    if (!detail?.conversation) return
    detailsByConversation.value = {
      ...detailsByConversation.value,
      [conversationId]: {
        ...detail,
        conversation: { ...detail.conversation, ...patch },
      },
    }
  }

  function remove(conversationId: string) {
    const { [conversationId]: _detail, ...details } = detailsByConversation.value
    const { [conversationId]: _state, ...states } = agentStateByConversation.value
    const { [conversationId]: _usage, ...usages } = usageByConversation.value
    detailsByConversation.value = details
    agentStateByConversation.value = states
    usageByConversation.value = usages
    if (activeId.value === conversationId) activeId.value = null
  }

  return {
    activeId,
    detail,
    detailsByConversation,
    agentStateByConversation,
    usageByConversation,
    loading,
    error,
    fetchDetail,
    fetchAgentState,
    fetchUsageStats,
    patchAgentState,
    setActive,
    setDraft,
    appendMessage,
    updateConversation,
    remove,
  }
})

export const useRuntimeProjectionStore = defineStore('aiRuntime.projection', () => {
  const runtimeViewsByConversation = ref<Record<string, RuntimeView>>({})

  /**
   * 流式事件批量应用（2026-10-13）。
   *
   * 以前每个 SSE 事件都直接 `apply()`：替换整个会话视图 map + `mergeRuntimeTimelineItems`
   * 全量合并排序 + `workbenchTurnSections` computed 全量重投影一遍。实测单事件成本随会话长度
   * 线性增长（200 条目 0.26ms、3000 条目 1.4ms），10~20 事件/秒时每秒十几毫秒主线程全花在这上面。
   * 现在事件先入队，`BATCH_FLUSH_MS` 内合并成**一次**写入：重投影次数降到 ≤ 帧率，
   * 而界面上的延迟最多一帧多点（用户无感）。
   */
  const BATCH_FLUSH_MS = 16
  let pendingEvents: Array<{ conversationId: string; sourceMessageId: string; event: any }> = []
  let flushTimer: ReturnType<typeof setTimeout> | null = null

  function flushPendingEvents() {
    if (flushTimer !== null) {
      clearTimeout(flushTimer)
      flushTimer = null
    }
    if (!pendingEvents.length) return
    const batch = pendingEvents
    pendingEvents = []
    // 同一会话的事件按顺序折叠成一个视图，最后只写一次响应式 map
    const nextViews = { ...runtimeViewsByConversation.value }
    for (const { conversationId, sourceMessageId, event } of batch) {
      if (!conversationId) continue
      nextViews[conversationId] = applyRuntimeEvent(nextViews[conversationId], event, sourceMessageId)
    }
    runtimeViewsByConversation.value = nextViews
    const conversations = new Set(batch.map((item) => item.conversationId).filter(Boolean))
    for (const conversationId of conversations) retainConversation(conversationId)
  }

  function enqueue(conversationId: string, sourceMessageId: string, event: any) {
    if (!conversationId) return
    pendingEvents.push({ conversationId, sourceMessageId, event })
    // 队列已经很长（例如回放/背景标签页被节流）时立刻冲一次，避免无界堆积
    if (pendingEvents.length >= 200) {
      flushPendingEvents()
      return
    }
    if (flushTimer !== null) return
    flushTimer = setTimeout(() => {
      flushTimer = null
      flushPendingEvents()
    }, BATCH_FLUSH_MS)
  }

  // 会话缓存保留上限：超出时把最旧的会话视图删掉（见 conversationCacheRetention）
  registerConversationCacheEvictor((conversationId: string) => remove(conversationId))

  async function replay(
    conversationId: string,
    afterSequence?: number,
    messageId = '',
    options: { replaceExisting?: boolean } = {},
  ) {
    if (!conversationId) return null
    retainConversation(conversationId)
    const current = runtimeViewsByConversation.value[conversationId]
    const resolvedAfterSequence = afterSequence ?? current?.nextSequence ?? 0
    const { view, replay } = await replayRuntimeEventsFully({
      existing: current,
      afterSequence: resolvedAfterSequence,
      replaceExisting: Boolean(options.replaceExisting),
      fetchPage: ({ afterSequence: pageAfterSequence, limit }) => aiRuntime.replayEvents(conversationId, {
        after_sequence: pageAfterSequence,
        ...(messageId ? { message_id: messageId } : {}),
        view: 'display',
        limit,
      }),
    })
    runtimeViewsByConversation.value = {
      ...runtimeViewsByConversation.value,
      [conversationId]: view,
    }
    return replay
  }

  /**
   * 长会话分页（2026-09-30 用户要求）：打开会话只回放**最近一窗**，不要全量重放。
   *
   * 以前打开一个长会话会从 sequence 0 开始一页页拉完（最多 50 页 × 500 条），
   * 内网机器上渲染压力直接爆掉；现在首屏只取最近 `limit` 条，更早的用
   * `replayEarlier` 按需往上翻。
   */
  async function replayTail(
    conversationId: string,
    options: { limit?: number; replaceExisting?: boolean } = {},
  ) {
    if (!conversationId) return null
    const limit = Math.max(1, Math.min(Number(options.limit || 200), 500))
    retainConversation(conversationId)
    const response = await aiRuntime.replayEvents(conversationId, {
      tail: true,
      limit,
      view: 'display',
    })
    const body = unwrapApiPayload(response) || {}
    const view = normalizeRuntimeReplay(response, { items: [], nextSequence: 0, sourceMessageId: '' })
    runtimeViewsByConversation.value = {
      ...runtimeViewsByConversation.value,
      [conversationId]: view,
    }
    return {
      ...body,
      has_earlier: Boolean(view.hasEarlier),
      first_sequence: Number(view.earliestSequence || 0),
      next_sequence: view.nextSequence,
    }
  }

  /** 往上翻一页更早的历史（合并进现有视图，merge 会按 sequence 排好序）。 */
  async function replayEarlier(conversationId: string, options: { limit?: number } = {}) {
    if (!conversationId) return null
    retainConversation(conversationId)
    const current = runtimeViewsByConversation.value[conversationId]
    const beforeSequence = Number(current?.earliestSequence || 0)
    if (!beforeSequence) return null
    const limit = Math.max(1, Math.min(Number(options.limit || 200), 500))
    const response = await aiRuntime.replayEvents(conversationId, {
      before_sequence: beforeSequence,
      limit,
      view: 'display',
    })
    const body = unwrapApiPayload(response) || {}
    const next = normalizeRuntimeReplay(response, current)
    // 合并页的 has_earlier/first_sequence 以本页为准；items 由 merge 保留历史。
    const merged: RuntimeView = {
      ...next,
      items: mergeRuntimeTimelineItems(current?.items || [], next.items || []),
      nextSequence: Math.max(Number(current?.nextSequence || 0), Number(next.nextSequence || 0)),
      hasEarlier: Boolean(body.has_earlier),
      earliestSequence: Number(body.first_sequence) > 0
        ? Number(body.first_sequence)
        : next.earliestSequence,
    }
    runtimeViewsByConversation.value = {
      ...runtimeViewsByConversation.value,
      [conversationId]: merged,
    }
    return {
      ...body,
      has_earlier: Boolean(body.has_earlier),
      first_sequence: Number(body.first_sequence || 0),
    }
  }

  /**
   * 一次连着翻若干页更早的历史，**只在最后写一次响应式视图**（用户 2026-10-16：页面不卡）。
   *
   * 为什么需要批量入口：逐页写视图 ⇒ 每页触发一次**全量重渲染**。真机 conv_22158315e9c3（2294 条事件）
   * 逐页补齐 12 页 = 12 次重渲染，"打开会话到内容齐"要 23.8s，这期间页面一直发涩。
   * 这里把 12 页的合并放在**局部变量**里算完，最后一次性写回 —— 只重渲染一次，语义与逐页完全一致。
   */
  async function replayEarlierBulk(
    conversationId: string,
    options: { limit?: number; maxPages?: number } = {},
  ) {
    if (!conversationId) return 0
    retainConversation(conversationId)
    const limit = Math.max(1, Math.min(Number(options.limit || 200), 500))
    const maxPages = Math.max(1, Number(options.maxPages || 30))
    let view = runtimeViewsByConversation.value[conversationId]
    if (!view) return 0
    let pages = 0
    for (let i = 0; i < maxPages; i += 1) {
      if (!view.hasEarlier) break
      const beforeSequence = Number(view.earliestSequence || 0)
      if (!beforeSequence || beforeSequence <= 1) break
      const response = await aiRuntime.replayEvents(conversationId, {
        before_sequence: beforeSequence,
        limit,
        view: 'display',
      })
      const body = unwrapApiPayload(response) || {}
      const next = normalizeRuntimeReplay(response, view)
      view = {
        ...next,
        items: mergeRuntimeTimelineItems(view.items || [], next.items || []),
        nextSequence: Math.max(Number(view.nextSequence || 0), Number(next.nextSequence || 0)),
        hasEarlier: Boolean(body.has_earlier),
        earliestSequence: Number(body.first_sequence) > 0
          ? Number(body.first_sequence)
          : next.earliestSequence,
      }
      pages += 1
    }
    if (pages > 0) {
      runtimeViewsByConversation.value = {
        ...runtimeViewsByConversation.value,
        [conversationId]: view,
      }
    }
    return pages
  }

  function apply(conversationId: string, sourceMessageId: string, event: any) {
    if (!conversationId) return
    // 保序：先把队列里尚未落盘的更早事件冲掉，再立即应用这一条
    flushPendingEvents()
    runtimeViewsByConversation.value = {
      ...runtimeViewsByConversation.value,
      [conversationId]: applyRuntimeEvent(runtimeViewsByConversation.value[conversationId], event, sourceMessageId),
    }
    retainConversation(conversationId)
  }

  function remove(conversationId: string) {
    const { [conversationId]: _view, ...views } = runtimeViewsByConversation.value
    runtimeViewsByConversation.value = views
  }

  return {
    runtimeViewsByConversation,
    replay,
    replayTail,
    replayEarlier,
    replayEarlierBulk,
    apply,
    enqueue,
    flushPendingEvents,
    remove,
  }
})

export const useRuntimeStreamStore = defineStore('aiRuntime.stream', () => {
  const streamsByConversation = ref<Record<string, StreamState>>({})

  const isSending = (conversationId?: string | null) => Boolean(conversationId && streamsByConversation.value[conversationId])
  const isUserTurnSending = (conversationId?: string | null) => {
    if (!conversationId) return false
    const mode = streamsByConversation.value[conversationId]?.mode
    return mode === 'turn' || mode === 'resume'
  }

  function set(conversationId: string, state: StreamState) {
    streamsByConversation.value = { ...streamsByConversation.value, [conversationId]: state }
  }

  function get(conversationId: string) {
    return streamsByConversation.value[conversationId]
  }

  function markStopping(conversationId: string) {
    const state = streamsByConversation.value[conversationId]
    if (state) state.status = 'stopping'
  }

  function bindSourceMessageId(conversationId: string, sourceMessageId: string) {
    const state = streamsByConversation.value[conversationId]
    const normalizedSourceMessageId = String(sourceMessageId || '').trim()
    if (!state || !normalizedSourceMessageId || state.sourceMessageId) {
      return state?.sourceMessageId || ''
    }
    streamsByConversation.value = {
      ...streamsByConversation.value,
      [conversationId]: { ...state, sourceMessageId: normalizedSourceMessageId },
    }
    return normalizedSourceMessageId
  }

  function remove(conversationId: string, controller?: AbortController) {
    const state = streamsByConversation.value[conversationId]
    if (controller && state?.controller !== controller) return
    const { [conversationId]: _state, ...rest } = streamsByConversation.value
    streamsByConversation.value = rest
  }

  function removeStale(conversationId: string) {
    const state = streamsByConversation.value[conversationId]
    if (!state || state.status === 'stopping') return
    try {
      state.controller.abort()
    } catch {
      // AbortController can be unavailable in lightweight tests.
    }
    remove(conversationId)
  }

  // 会话缓存保留上限：淘汰会话时一并清掉它的流状态（并中止仍在跑的连接）
  registerConversationCacheEvictor((conversationId: string) => {
    const state = streamsByConversation.value[conversationId]
    if (state?.controller) {
      try { state.controller.abort() } catch { /* 轻量测试环境没有 AbortController */ }
    }
    remove(conversationId)
  })

  return {
    streamsByConversation,
    isSending,
    isUserTurnSending,
    set,
    get,
    markStopping,
    bindSourceMessageId,
    remove,
    removeStale,
  }
})

export const useWorkbenchComposerStore = defineStore('aiRuntime.composer', () => {
  const uploadItemsByConversation = ref<Record<string, WorkbenchUploadItem[]>>({})

  function items(conversationId?: string | null) {
    return uploadItemsByConversation.value[conversationId || 'draft'] || []
  }

  function queue(conversationId: string | null | undefined, files: File[] = []) {
    const id = conversationId || 'draft'
    const next = appendUniqueUploadItems(items(id), files)
    uploadItemsByConversation.value = { ...uploadItemsByConversation.value, [id]: next }
  }

  function removeQueued(conversationId: string | null | undefined, uploadId: string) {
    const id = conversationId || 'draft'
    uploadItemsByConversation.value = {
      ...uploadItemsByConversation.value,
      [id]: items(id).filter((item) => item.id !== uploadId || item.uploadStatus !== 'queued'),
    }
  }

  function moveQueue(fromConversationId: string | null | undefined, toConversationId: string | null | undefined) {
    const fromId = fromConversationId || 'draft'
    const toId = toConversationId || 'draft'
    if (!fromId || !toId || fromId === toId) return
    const fromItems = items(fromId)
    if (!fromItems.length) return
    const toItems = items(toId)
    const existingKeys = new Set(
      toItems
        .filter((item) => item?.uploadStatus !== 'failed' && item?.file)
        .map((item) => createUploadFileKey(item.file)),
    )
    const movedItems = fromItems.filter((item) => {
      if (!item?.file) return true
      const key = createUploadFileKey(item.file)
      if (existingKeys.has(key)) return false
      existingKeys.add(key)
      return true
    })
    const { [fromId]: _removed, ...rest } = uploadItemsByConversation.value
    uploadItemsByConversation.value = {
      ...rest,
      [toId]: [...toItems, ...movedItems],
    }
  }

  async function uploadQueued(conversationId: string, projectId?: number | null) {
    const queued = items(conversationId).filter((item) => item.uploadStatus === 'queued')
    if (!queued.length) return []
    const uploaded: any[] = []
    const failedNames: string[] = []
    const batches = partitionUploadItems(queued)
    for (const batch of batches) {
      batch.forEach((item) => {
        item.uploadStatus = 'uploading'
        item.progress = 0
        item.error = ''
      })
      const form = new FormData()
      if (batch.length > 1) {
        batch.forEach((item) => form.append('files', item.file))
      } else {
        form.append('file', batch[0].file)
      }
      try {
        const uploadOptions = {
          project_id: projectId || undefined,
          onUploadProgress: (event: any) => {
            const progress = event?.total ? Math.round((event.loaded / event.total) * 100) : 0
            batch.forEach((item) => {
              item.progress = progress
            })
          },
        }
        const result = batch.length > 1
          ? await aiRuntime.uploadAttachmentsBatch(conversationId, form, uploadOptions) as any
          : await aiRuntime.uploadAttachment(conversationId, form, uploadOptions) as any
        const uploadPayload = unwrapApiPayload(result) || result || {}
        const uploadedItems = batch.length > 1
          ? normalizeBatchUploadItems(result)
          : [uploadPayload]
        const uploadedKeys = new Set(
          uploadedItems
            .map((item: any) => String(item?.file_name || item?.name || '').trim())
            .filter(Boolean),
        )

        batch.forEach((item, index) => {
          const uploadedItem = uploadedItems.length === batch.length
            ? uploadedItems[index]
            : uploadedItems.find((candidate: any) => String(candidate?.file_name || candidate?.name || '').trim() === item.fileName)
          if (!uploadedItem) {
            item.uploadStatus = 'failed'
            item.parseStatus = 'failed'
            item.error = batchUploadFailureMessage(uploadPayload)
            failedNames.push(item.fileName)
            return
          }
          item.uploadStatus = 'uploaded'
          item.parseStatus = 'context_ready'
          item.progress = 100
          item.attachmentId = uploadedItem.attachment_id
          uploaded.push(uploadedItem)
          if (uploadedItem.file_id) {
            requestFileIntakePlan({
              fileId: uploadedItem.file_id,
              projectId: projectId || null,
              entry: 'ai_conversation',
              fileName: uploadedItem.file_name || uploadedItem.name || item.fileName,
              initialPlan: uploadedItem.intake_plan || null,
            })
          }
        })
        // A batch may report partial failures while still committing the files
        // it did return. Keep that distinction instead of failing the whole queue.
        batch.forEach((item) => {
          if (item.uploadStatus === 'uploading' && !uploadedKeys.has(item.fileName)) {
            item.uploadStatus = 'failed'
            item.parseStatus = 'failed'
            item.error = batchUploadFailureMessage(uploadPayload)
            failedNames.push(item.fileName)
          }
        })
      } catch (err: any) {
        const uploadError = err?.message || t('批量上传失败')
        batch.forEach((item) => {
          if (item.uploadStatus !== 'uploaded') {
            item.uploadStatus = 'failed'
            item.parseStatus = 'failed'
            item.error = uploadError
            failedNames.push(item.fileName)
          }
        })
      }
      uploadItemsByConversation.value = {
        ...uploadItemsByConversation.value,
        [conversationId]: items(conversationId).filter((item) => item.uploadStatus !== 'uploaded'),
      }
    }
    if (failedNames.length) {
      const names = failedNames.slice(0, 3).join('、')
      const suffix = failedNames.length > 3 ? t(' 等 {0} 个文件', [failedNames.length]) : ''
      throw new Error(t('{0} 个文件上传失败：{1}{2}', [failedNames.length, names, suffix]))
    }
    return uploaded
  }

  return { uploadItemsByConversation, items, queue, removeQueued, moveQueue, uploadQueued }
})

export const useAiRuntimeStore = defineStore('aiRuntime', () => {
  /**
   * 长会话分页（2026-09-30 用户要求）：首屏只回放最近一窗，一页 = 这么多条 timeline 事件。
   * 一"轮"对话可能包含几十~几百条事件，200 条在正常会话里约等于最近几轮，
   * 既能立刻看到最新内容，也不会在内网机器上把首屏渲染压垮。
   */
  const WORKBENCH_HISTORY_PAGE_SIZE = 200

  const listStore = useConversationListStore()
  const activeStore = useActiveConversationStore()
  const streamStore = useRuntimeStreamStore()
  const projectionStore = useRuntimeProjectionStore()
  const composerStore = useWorkbenchComposerStore()

  /** 「加载更早」进行中（避免重复点击 / 并发拉同一页）。 */
  const loadingEarlier = ref(false)

  const workbenchOpen = ref(false)
  const workbenchLayout = ref<WorkbenchLayoutPreference>(getWorkbenchDefaultLayout())
  const workbenchInputPrefill = ref('')
  const workbenchPrefillExecutionContext = ref<Record<string, any>>({})
  const workbenchInputPrefillScope = ref<{ projectId: number | null; conversationId: string | null }>({
    projectId: null,
    conversationId: null,
  })
  const workbenchContextRefs = ref<any[]>([])
  const workbenchMentionResourceSuggestions = ref<any[]>([])
  const workbenchMentionResourceTotal = ref(0)
  const workbenchMentionResourcePage = ref(1)
  const workbenchMentionResourcePageSize = ref(10)
  const currentPageContext = ref<PageContextPayload | null>(null)
  const error = ref('')
  const layoutStorageKey = ref(getWorkbenchLayoutStorageKey('guest'))
  const dispatchedBusinessRefreshKeys = new Set<string>()
  const titleRefreshTasks = new Map<string, { cancelled: boolean }>()
  const autoSteerInFlight = new Set<string>()
  const workbenchShellRequestCoordinator = createLatestRequestCoordinator()

  const workbenchConversationList = computed(() => listStore.items)
  const workbenchConversationId = computed({
    get: () => activeStore.activeId,
    set: (value) => activeStore.setActive(value),
  })
  const workbenchConversation = computed(() => {
    const activeId = activeStore.activeId
    if (!activeId) return null
    return activeStore.detailsByConversation[activeId]?.conversation
      || listStore.items.find((item) => item.conversation_id === activeId)
      || null
  })
  const workbenchMessages = computed(() => {
    const id = activeStore.activeId
    return id ? activeStore.detailsByConversation[id]?.messages || [] : []
  })
  const workbenchUploadItems = computed(() => composerStore.items(activeStore.activeId || 'draft'))
  const currentWorkbenchSending = computed(() => {
    const conversationId = activeStore.activeId
    if (!conversationId || !streamStore.isSending(conversationId)) return false
    const conversation = activeStore.detailsByConversation[conversationId]?.conversation
      || listStore.items.find((item) => item.conversation_id === conversationId)
    return resolveConversationRuntimeStatus(conversation) === 'running'
  })
  const workbenchAgentState = computed(() => activeStore.activeId ? activeStore.agentStateByConversation[activeStore.activeId] || null : null)
  /**
   * 当前会话在**服务端**是否仍在跑 —— 「最后一轮是否进行中」的权威信号（用户 2026-10-16）。
   *
   * 为什么不能用"这一轮的条目里有没有 `status === 'running'`"：那是**易失信号**。
   * 补齐历史后会把早已结束的旧 `running` 条目带进最后一轮 ⇒ 最后一轮被判"还在跑" ⇒
   * 折叠入口消失、整轮直出（真机症状：打开会话时最后一轮先是折叠的，闪一下后全部展开且再没有折叠按钮；
   * 而倒数第二轮没有这种旧条目，所以照旧默认折叠）。服务端 `runtime_status` 才是权威判据。
   */
  const workbenchConversationRunning = computed(() => {
    const conversationId = activeStore.activeId
    if (!conversationId) return false
    const conversation = activeStore.detailsByConversation[conversationId]?.conversation
      || listStore.items.find((item) => item.conversation_id === conversationId)
    return resolveConversationRuntimeStatus(conversation) === 'running'
  })
  // 底部统计条的会话用量投影（上下文占用 / 会话 Token 总量 / 首 token / 输出速度）
  const workbenchUsageStats = computed(() => (
    activeStore.activeId ? activeStore.usageByConversation[activeStore.activeId] || null : null
  ))
  const workbenchTurnSections = computed(() => {
    const id = activeStore.activeId || ''
    return projectThreadTurns(activeStore.detailsByConversation[id], projectionStore.runtimeViewsByConversation[id])
  })
  /**
   * 当前会话是否还有更早的历史没加载 —— 「加载更早」入口的显隐依据。
   *
   * 用户 2026-10-16 重构：**只信一个权威信号 = 服务端返回的 `has_earlier`**。
   * 历史教训（这三个信号叠在一起，把入口永久藏掉过）：
   *   · 2026-09-30 加的"粘性 exhausted"：一次"这页没新增消息"就永久隐藏入口；
   *   · "最早 sequence ≤ 1" 与"消息维度已覆盖首条"：消息维度与事件窗口不是一回事。
   * 服务端 `has_earlier` 已按"本窗之前是否还有属于别的轮次的事件"判定（见
   * `services/ai_runtime/timeline_store.py`），翻到开头自然变 False —— 一件事只留一个判据。
   */
  const workbenchHasEarlierHistory = computed(() => {
    const id = activeStore.activeId || ''
    if (!id) return false
    return Boolean(projectionStore.runtimeViewsByConversation[id]?.hasEarlier)
  })
  /** 本会话已加载的最早 sequence（用于提示/调试，UI 不必展示具体值）。 */
  const workbenchEarliestLoadedSequence = computed(() => {
    const id = activeStore.activeId || ''
    return Number(projectionStore.runtimeViewsByConversation[id]?.earliestSequence || 0)
  })
  const workbenchLoadingEarlier = computed(() => loadingEarlier.value)
  const loadingList = computed(() => listStore.loading)
  const loadingDetail = computed(() => activeStore.loading)

  /**
   * 运行中轮询会话用量：一次模型调用结束后才落一行用量记录，
   * 所以轮询能让底部统计条在长任务里"边长边看"（会话 Token 增长、
   * 上下文占用抬升、输出速度更新），停下就立刻停轮询。
   * 轮询间隔比执行链索引（1.2s）宽，避免同一面板里两个高频请求叠加。
   */
  const USAGE_STATS_POLL_INTERVAL_MS = 4000
  let usageStatsPollTimer: ReturnType<typeof globalThis.setInterval> | null = null

  function stopUsageStatsPolling() {
    if (usageStatsPollTimer !== null) globalThis.clearInterval(usageStatsPollTimer)
    usageStatsPollTimer = null
  }

  function syncUsageStatsPolling() {
    if (!currentWorkbenchSending.value) {
      stopUsageStatsPolling()
      return
    }
    if (usageStatsPollTimer !== null) return
    usageStatsPollTimer = globalThis.setInterval(() => {
      void fetchWorkbenchUsageStats().catch(() => null)
    }, USAGE_STATS_POLL_INTERVAL_MS)
  }

  watch(currentWorkbenchSending, syncUsageStatsPolling)
  watch(() => activeStore.activeId, () => {
    // 切会话后按新会话的运行态决定要不要继续轮询（读计算属性会拿到新值）。
    stopUsageStatsPolling()
    syncUsageStatsPolling()
  })

  function projectIdForConversation(conversationId: string) {
    const detailConversation = activeStore.detailsByConversation[conversationId]?.conversation || null
    const listedConversation = listStore.items.find((item) => item.conversation_id === conversationId) || null
    return resolveConversationProjectId(detailConversation, listedConversation)
  }

  const fabStatus = computed(() => {
    const values = listStore.items.map(resolveConversationRuntimeStatus)
    if (values.includes('running')) return 'running'
    return 'idle'
  })
  const fabSummary = computed(() => {
    if (fabStatus.value === 'running') return t('有 Harness Agent 会话正在执行')
    return t('打开 AI 工作台')
  })
  const conversationIndicators = computed(() => conversationIndicatorSummary(
    listStore.items,
    activeStore.activeId,
  ))

  function initWorkbenchLayout(userId?: number | string | null) {
    layoutStorageKey.value = getWorkbenchLayoutStorageKey(userId)
    workbenchOpen.value = false
    try {
      const raw = localStorage.getItem(layoutStorageKey.value)
      workbenchLayout.value = raw ? clampWorkbenchLayout(JSON.parse(raw)) : getWorkbenchDefaultLayout()
      if (raw) persistWorkbenchLayout()
    } catch {
      workbenchLayout.value = getWorkbenchDefaultLayout()
    }
  }

  function updateWorkbenchLayout(patch: Partial<WorkbenchLayoutPreference>, options: { persist?: boolean } = {}) {
    workbenchLayout.value = clampWorkbenchLayout({ ...workbenchLayout.value, ...patch })
    if (options.persist !== false) persistWorkbenchLayout()
  }

  function persistWorkbenchLayout() {
    try {
      const { open: _open, ...layout } = workbenchLayout.value
      localStorage.setItem(layoutStorageKey.value, JSON.stringify(layout))
    } catch {
      // localStorage may be unavailable in tests/private modes.
    }
  }

  function resetWorkbenchLayout() {
    workbenchLayout.value = getWorkbenchDefaultLayout()
    persistWorkbenchLayout()
  }

  function openWorkbench() {
    workbenchOpen.value = true
    updateWorkbenchLayout({})
    void refreshActiveWorkbenchRuntime().catch(() => null)
  }

  function closeWorkbench() {
    workbenchOpen.value = false
  }

  function toggleWorkbench() {
    if (workbenchOpen.value) closeWorkbench()
    else openWorkbench()
  }

  function prefillWorkbenchInput(content: string, executionContext: Record<string, any> = {}) {
    workbenchInputPrefill.value = String(content || '').trim()
    workbenchPrefillExecutionContext.value = { ...executionContext }
    const rawProjectId = executionContext.project_id
      ?? executionContext.projectId
      ?? currentPageContext.value?.projectId
      ?? null
    const numericProjectId = Number(rawProjectId)
    workbenchInputPrefillScope.value = {
      projectId: Number.isFinite(numericProjectId) && numericProjectId > 0 ? numericProjectId : null,
      conversationId: activeStore.activeId || null,
    }
  }

  function prefillScopeMatches(projectId?: number | null, conversationId?: string | null) {
    const numericProjectId = Number(projectId)
    const requestedProjectId = Number.isFinite(numericProjectId) && numericProjectId > 0 ? numericProjectId : null
    const requestedConversationId = conversationId ? String(conversationId) : null
    const scope = workbenchInputPrefillScope.value
    if (scope.projectId !== null && scope.projectId !== requestedProjectId) return false
    if (scope.conversationId !== null && scope.conversationId !== requestedConversationId) return false
    return true
  }

  function getWorkbenchInputPrefill(projectId?: number | null, conversationId?: string | null) {
    return prefillScopeMatches(projectId, conversationId) ? workbenchInputPrefill.value : ''
  }

  function consumeWorkbenchPrefillExecutionContext(projectId?: number | null, conversationId?: string | null) {
    if (!prefillScopeMatches(projectId, conversationId)) {
      clearWorkbenchInputPrefill()
      return {}
    }
    const context = { ...workbenchPrefillExecutionContext.value }
    workbenchPrefillExecutionContext.value = {}
    return context
  }

  function clearWorkbenchInputPrefill() {
    workbenchInputPrefill.value = ''
    workbenchPrefillExecutionContext.value = {}
    workbenchInputPrefillScope.value = { projectId: null, conversationId: null }
  }

  function contextRefKey(item: any) {
    return `${item?.type || 'resource'}:${item?.id || item?.resource_id || item?.key || item?.label || item?.title || ''}`
  }

  function normalizeContextRef(item: any) {
    return {
      type: item?.type || 'resource',
      id: String(item?.id || item?.resource_id || item?.key || item?.label || item?.title || ''),
      label: item?.label || item?.title || item?.name || item?.id || t('项目资源'),
      subtitle: item?.subtitle || item?.description || item?.reason || '',
      source: 'mention',
      metadata: item?.metadata || {},
    }
  }

  function addWorkbenchContextRef(resource: any) {
    const normalized = normalizeContextRef(resource)
    if (!normalized.id) return
    const key = contextRefKey(normalized)
    workbenchContextRefs.value = [
      normalized,
      ...workbenchContextRefs.value.filter(item => contextRefKey(item) !== key),
    ].slice(0, 12)
  }

  function removeWorkbenchContextRef(key: string) {
    workbenchContextRefs.value = workbenchContextRefs.value.filter(item => contextRefKey(item) !== key)
  }

  function clearWorkbenchContextRefs() {
    workbenchContextRefs.value = []
  }

  async function searchWorkbenchContextResources(options: {
    projectId?: number | null
    query?: string
    module?: string | null
    resourceTypes?: string[]
    page?: number
    pageSize?: number
  } = {}) {
    const projectId = options.projectId ?? currentPageContext.value?.projectId ?? null
    if (!projectId) {
      workbenchMentionResourceSuggestions.value = []
      workbenchMentionResourceTotal.value = 0
      return []
    }
    const request: Record<string, any> = {
      project_id: projectId,
      query: options.query || '',
      module: options.module || currentPageContext.value?.module || 'general_ai',
      resource_types: options.resourceTypes || [],
      current_context: buildPageExecutionContextEvidence(options.module || null),
    }
    // 只有显式传 pageSize 的调用方（@ 引用框）才启用服务端分页；
    // 技能下拉等仍走旧的「一次取全」路径。
    if (options.pageSize !== undefined) {
      request.page = Math.max(1, Number(options.page || 1))
      request.page_size = Math.max(1, Number(options.pageSize || 10))
    }
    const payload = await aiRuntime.searchContextResources(request).catch(() => ({ resources: [], total: 0 }))
    const resources = Array.isArray((payload as any)?.resources) ? (payload as any).resources : []
    workbenchMentionResourceSuggestions.value = resources
    if (options.pageSize !== undefined) {
      workbenchMentionResourceTotal.value = Number((payload as any)?.total ?? resources.length)
      workbenchMentionResourcePage.value = Math.max(1, Number((payload as any)?.page || options.page || 1))
      workbenchMentionResourcePageSize.value = Math.max(1, Number((payload as any)?.page_size || options.pageSize || 10))
    }
    return resources
  }

  async function loadWorkbenchShell(options: { projectId?: number | null; autoSelectLatest?: boolean } = {}) {
    const targetProjectId = options.projectId ?? currentPageContext.value?.projectId ?? null
    const autoSelectLatest = options.autoSelectLatest === true
    const shellKey = `project:${targetProjectId ?? 'global'}:autoSelect:${autoSelectLatest}`
    return workbenchShellRequestCoordinator.run(shellKey, async (lifecycle) => {
      const existingActiveId = activeStore.activeId
      const existingActiveConversation = existingActiveId
        ? activeStore.detailsByConversation[existingActiveId]?.conversation
          || listStore.items.find((item) => item.conversation_id === existingActiveId)
        : null
      if (existingActiveId && (!existingActiveConversation || !conversationBelongsToProject(existingActiveConversation, targetProjectId))) {
        activeStore.setActive(null)
      }
      const conversations = await listStore.fetch({ projectId: targetProjectId ?? undefined })
      if (!lifecycle.isCurrent()) return conversations
      const activeId = activeStore.activeId
      const activeConversation = activeId
        ? activeStore.detailsByConversation[activeId]?.conversation
          || conversations.find((item) => item.conversation_id === activeId)
        : null
      if (activeId && (!activeConversation || !conversationBelongsToProject(activeConversation, targetProjectId))) {
        activeStore.setActive(null)
      }
      // 自动选中最新会话时要跳过已归档的（列表现在会带上 archived，用户 2026-09-25）
      const selectableConversations = (conversations || []).filter(
        (item: any) => String(item?.status || '') !== 'archived',
      )
      const shouldSelect = autoSelectLatest && !activeStore.activeId && selectableConversations.length > 0
      if (shouldSelect) {
        void switchWorkbenchConversation(selectableConversations[0].conversation_id).catch((err: any) => {
          if (lifecycle.isCurrent()) error.value = err?.message || t('加载会话详情失败')
        })
      }
      return conversations
    })
  }

  async function fetchWorkbenchConversationList(params: {
    projectId?: number | null
    module?: string | null
    status?: string | null
    executionStatus?: string | null
    limit?: number
    offset?: number
  } = {}) {
    try {
      return await listStore.fetch(params)
    } catch (err: any) {
      error.value = listStore.error || err?.message || t('加载会话列表失败')
      throw err
    }
  }

  /** 左栏是否还有更多会话（后端 `has_more`）。 */
  const workbenchConversationsHasMore = computed(() => listStore.hasMore)
  /** 正在加载下一页会话。 */
  const workbenchConversationsLoadingMore = computed(() => listStore.loadingMore)

  /**
   * 加载更多会话（用户 2026-10-16：会话很多时左栏要分页）。
   * 口径：用**已加载条数**当 offset；并发/到底时直接返回；结果在 store 内追加去重。
   */
  async function loadMoreWorkbenchConversations(params: {
    projectId?: number | null
    module?: string | null
    status?: string | null
    executionStatus?: string | null
    limit?: number
  } = {}) {
    if (listStore.loadingMore || listStore.loading) return []
    if (!listStore.hasMore) return []
    const offset = listStore.items.length
    if (!offset) return []
    return fetchWorkbenchConversationList({ ...params, offset })
  }

  async function refreshConversationTitleUntilSettled(conversationId: string) {
    const normalizedConversationId = String(conversationId || '').trim()
    if (!normalizedConversationId || normalizedConversationId.startsWith('draft_')) return

    const previous = titleRefreshTasks.get(normalizedConversationId)
    if (previous) previous.cancelled = true
    const task = { cancelled: false }
    titleRefreshTasks.set(normalizedConversationId, task)
    const current = listStore.items.find((item) => item.conversation_id === normalizedConversationId)
      || activeStore.detailsByConversation[normalizedConversationId]?.conversation
    const baselineTitle = String(current?.title || '').trim()
    const delays = [350, 700, 1000, 1400, 1800, 2500, 3500]

    try {
      for (const delayMs of delays) {
        await new Promise((resolve) => setTimeout(resolve, delayMs))
        if (task.cancelled) return
        const items = await fetchWorkbenchConversationList({
          projectId: projectIdForConversation(normalizedConversationId),
        }).catch(() => [])
        if (task.cancelled) return
        const updated = items.find((item) => item.conversation_id === normalizedConversationId)
        if (!updated) continue
        applyConversationTitleProjection(normalizedConversationId, updated)
        if (String(updated.title || '').trim() && String(updated.title || '').trim() !== baselineTitle) return
      }
    } finally {
      if (titleRefreshTasks.get(normalizedConversationId) === task) {
        titleRefreshTasks.delete(normalizedConversationId)
      }
    }
  }

  async function fetchWorkbenchConversation(conversationId: string, options: { replayEvents?: boolean } = {}) {
    const detail = await activeStore.fetchDetail(conversationId, options)
    if (detail?.conversation) listStore.upsert(detail.conversation)
    // 长会话分页（2026-09-30）：只回放最近一窗，更早的记录等用户点「加载更早」。
    if (options.replayEvents !== false) await replayWorkbenchRuntimeTail(conversationId)
    ensureConversationRuntimeSubscription(conversationId)
    return detail
  }

  /** 首屏最近一窗（workbench）：不 dispatch 业务刷新——历史重放不该产生副作用。 */
  async function replayWorkbenchRuntimeTail(conversationId: string) {
    const page = await projectionStore.replayTail(conversationId, { limit: WORKBENCH_HISTORY_PAGE_SIZE })
    applyConversationTitleProjection(conversationId, page)
    return page
  }

  /**
   * 「加载更早」：往上翻一页历史。只补历史，不触发业务刷新。
   *
   * 用户 2026-10-16 重构：这里不再做"粘性 exhausted"判断 —— 有没有更早，**只由服务端
   * `has_earlier` 决定**（翻到开头它自然是 false，`workbenchHasEarlierHistory` 随之隐藏入口）。
   * 之前那套"这一页没新增消息就永久不再翻"会误判（工具/展示事件页也算进展），把入口永久藏掉。
   */
  async function loadEarlierWorkbenchHistory(conversationId = activeStore.activeId || '') {
    if (!conversationId || loadingEarlier.value) return null
    if (!projectionStore.runtimeViewsByConversation[conversationId]?.hasEarlier) return null
    loadingEarlier.value = true
    try {
      return await projectionStore.replayEarlier(conversationId, { limit: WORKBENCH_HISTORY_PAGE_SIZE })
    } finally {
      loadingEarlier.value = false
    }
  }

  async function replayWorkbenchRuntimeEvents(
    conversationId: string,
    afterSequence?: number,
    messageId = '',
    options: { replaceExisting?: boolean; dispatchRefresh?: boolean } = {},
  ) {
    const page = await projectionStore.replay(conversationId, afterSequence, messageId, options)
    applyConversationTitleProjection(conversationId, page)
    /**
     * 业务刷新信号只由**增量（实时新事件）**触发（用户 2026-09-25）。
     *
     * 之前这里无条件 dispatch：切会话/打开会话时是 `replay(…, 0, …, {replaceExisting:true})`
     * 的**全量历史重放**，于是把历史事件又当成一次"刚发生的业务动作"，导致每点开一个会话就
     * 重拉右侧画布（数据来源表/分析、本体版本、发布候选…）和左侧列表等一大堆无关数据。
     * 全量重放（afterSequence 为 0/空）＝历史，不应该产生副作用。
     */
    const incremental = Number(afterSequence) > 0
    const shouldDispatch = options.dispatchRefresh ?? incremental
    if (shouldDispatch) dispatchBusinessRefreshFromReplayPage(page || {}, { seenKeys: dispatchedBusinessRefreshKeys })
    return page
  }

  function applyConversationTitleProjection(conversationId: string, payload: any) {
    const title = String(payload?.conversation_title || payload?.title || '').trim()
    if (!conversationId || !title) return
    const patch = {
      title,
      updated_at: payload?.updated_at || new Date().toISOString(),
    }
    listStore.upsert({ conversation_id: conversationId, ...patch })
    activeStore.updateConversation(conversationId, patch)
  }

  async function fetchAgentState(conversationId = activeStore.activeId || '') {
    return activeStore.fetchAgentState(conversationId)
  }

  async function fetchWorkbenchUsageStats(conversationId = activeStore.activeId || '') {
    return activeStore.fetchUsageStats(conversationId)
  }

  async function switchWorkbenchConversation(conversationId: string) {
    if (!conversationId) return
    activeStore.setActive(conversationId)
    listStore.markRead(conversationId)
    if (!activeStore.detailsByConversation[conversationId]) {
      await fetchWorkbenchConversation(conversationId, { replayEvents: true })
    } else {
      // 长会话分页（2026-09-30）：已加载过的会话只做**增量补齐**（从 nextSequence 往后拉新事件），
      // 不再从 sequence 0 全量重放——那是打开长会话慢的主因。
      await Promise.all([
        replayWorkbenchRuntimeEvents(
          conversationId,
          projectionStore.runtimeViewsByConversation[conversationId]?.nextSequence || 0,
        ).catch(() => null),
        fetchAgentState(conversationId).catch(() => null),
        fetchWorkbenchUsageStats(conversationId).catch(() => null),
      ])
    }
    ensureConversationRuntimeSubscription(conversationId)
    // 打开/切回会话后：后台把历史补齐（真实历史回显），上限由 backfillWorkbenchHistory 控制
    await backfillWorkbenchHistory(conversationId).catch(() => null)
  }

  /**
   * 打开会话后**把历史补齐**：一直往前翻到 `has_earlier=false`（或到安全上限）。
   *
   * 用户 2026-10-16：回显必须是**真实历史** —— 每一轮都要有完整的过程（工具卡/叙事按真实顺序）、
   * 步数不再是"只统计已加载部分"的假数字。首屏仍然先画尾部一窗（秒开），随后在后台逐页补齐；
   * 渲染侧靠"收起不渲染 + content-visibility"把 DOM 压住，所以补齐不会带来长列表卡顿。
   *
   * 安全上限：`maxPages` 页 × `WORKBENCH_HISTORY_PAGE_SIZE` 条；超大历史（上万事件）留
   * 顶部「加载更早」手动继续翻，避免打开会话时打出几十个请求。
   */
  async function backfillWorkbenchHistory(conversationId = activeStore.activeId || '', maxPages = 30) {
    if (!conversationId) return 0
    // 一次批量翻页、**只写一次视图**：逐页写会触发逐页全量重渲染，长会话"内容齐"要 20s+。
    // 页大小用服务端上限 500（首屏那一窗仍用 200）：真机 2294 条事件从 12 页降到 5 页，补齐从 ~7s 降到 ~3s。
    return projectionStore.replayEarlierBulk(conversationId, {
      limit: 500,
      maxPages,
    }).catch(() => 0)
  }

  async function refreshActiveWorkbenchRuntime() {
    const conversationId = activeStore.activeId
    if (!conversationId || String(conversationId).startsWith('draft_')) return
    await Promise.all([
      replayWorkbenchRuntimeEvents(conversationId, 0, '', { replaceExisting: true }).catch(() => null),
      fetchAgentState(conversationId).catch(() => null),
      fetchWorkbenchUsageStats(conversationId).catch(() => null),
      fetchWorkbenchConversationList({ projectId: currentPageContext.value?.projectId ?? undefined }).catch(() => []),
    ])
    reconcileRuntimeSubscription(conversationId)
    await backfillWorkbenchHistory(conversationId).catch(() => null)
  }

  async function openWorkbenchForConversation(conversationId: string, options: { projectId?: number | null } = {}) {
    openWorkbench()
    await fetchWorkbenchConversationList({ projectId: options.projectId ?? currentPageContext.value?.projectId ?? undefined }).catch(() => [])
    await switchWorkbenchConversation(conversationId)
  }

  function createNewWorkbenchConversation(options: EnsureWorkbenchConversationOptions = {}) {
    const draftId = `draft_${Date.now()}`
    const draft: ConversationSession = {
      conversation_id: draftId,
      project_id: options.projectId ?? currentPageContext.value?.projectId ?? null,
      module: options.module || currentPageContext.value?.module || 'general_ai',
      title: t('新对话'),
      status: 'draft',
      runtime_status: 'ended',
      created_at: new Date().toISOString(),
      updated_at: new Date().toISOString(),
      related_entity_type: options.entityType || null,
      related_entity_id: normalizeRelatedEntityId(options.entityId),
    }
    composerStore.moveQueue('draft', draftId)
    activeStore.setDraft({ conversation: draft, messages: [], attachments: [], contextItems: [] })
    return draft
  }

  async function ensurePersistedConversation(options: EnsureWorkbenchConversationOptions = {}) {
    const activeId = activeStore.activeId
    const active = activeId ? activeStore.detailsByConversation[activeId]?.conversation : null
    if (active && !String(active.conversation_id).startsWith('draft_')) return active

    const created = await aiRuntime.createConversation({
      project_id: options.projectId ?? currentPageContext.value?.projectId ?? null,
      module: options.module || currentPageContext.value?.module || 'general_ai',
      stage: null,
      title: t('新对话'),
      // entityType/entityId 显式传入时以传入值为准（含显式 null 的项目级意图），
      // 否则回退到当前页面上下文，避免把页面选中的数据来源烘焙进会话绑定。
      related_entity_type: options.entityType !== undefined
        ? (options.entityType || null)
        : (currentPageContext.value?.entityType || null),
      related_entity_id: options.entityId !== undefined
        ? normalizeRelatedEntityId(options.entityId)
        : normalizeRelatedEntityId(currentPageContext.value?.entityId),
    }) as ConversationSession
    if (activeId && String(activeId).startsWith('draft_')) {
      composerStore.moveQueue(activeId, created.conversation_id)
    } else {
      composerStore.moveQueue('draft', created.conversation_id)
    }
    activeStore.setDraft({ conversation: created, messages: [], attachments: [], contextItems: [] })
    listStore.upsert(created)
    return created
  }

  /**
   * 2026-11-02（通用 Agent 平台 §5）：按**指定 Agent** 新开一条持久化会话。
   *
   * 只做"创建 + 进列表"，**不**自动切成 active、也不发送消息 —— 调用方负责导航
   * （工作台按 `?conversation_id=` 深链接管）。会话创建必须集中在本 store：
   * 页面/面板禁止直调 `aiRuntime.createConversation`（架构守卫见
   * `frontend/tests/aiWorkbenchBackendProtocol.test.js`）。
   *
   * 契约：`POST /api/v1/ai/conversations` 带 `agent_key`；未知/无权由后端返回 400/403，
   * 这里原样抛出，不做兜底也不伪造成功。
   */
  async function createWorkbenchConversationForAgent(options: {
    agentKey: string
    projectId?: number | null
    module?: string | null
  }): Promise<ConversationSession> {
    const agentKey = String(options?.agentKey || '').trim()
    if (!agentKey) throw new Error(t('缺少 Agent 标识，无法新开会话'))
    const created = await aiRuntime.createConversation({
      project_id: options.projectId ?? currentPageContext.value?.projectId ?? null,
      module: options.module || currentPageContext.value?.module || 'general_ai',
      stage: null,
      title: t('新对话'),
      agent_key: agentKey,
      related_entity_type: null,
      related_entity_id: null,
    }) as ConversationSession
    listStore.upsert(created)
    return created
  }

  async function sendWorkbenchMessage(options: {
    projectId?: number | null
    content: string
    module?: string | null
    executionContext?: Record<string, any> | null
    files?: any[]
    displayFiles?: any[]
    contextRefs?: any[]
    onConversationReady?: (conversation: ConversationSession) => void
  }) {
    let content = String(options.content || '').trim()
    const executionContext = options.executionContext || null
    // 执行上下文里显式声明的实体绑定（含显式 null 的项目级意图）优先于页面上下文，
    // 避免「一键建模/项目级」入口在会话创建时被页面选中的数据来源错误收窄。
    const explicitEntityType = executionContext && Object.prototype.hasOwnProperty.call(executionContext, 'entity_type')
      ? (executionContext.entity_type ?? null)
      : undefined
    const explicitEntityId = executionContext && Object.prototype.hasOwnProperty.call(executionContext, 'entity_id')
      ? (executionContext.entity_id ?? null)
      : undefined
    const conversation = await ensurePersistedConversation({
      projectId: options.projectId ?? currentPageContext.value?.projectId ?? null,
      module: options.module || currentPageContext.value?.module || 'general_ai',
      entityType: explicitEntityType,
      entityId: explicitEntityId,
    })
    const conversationId = conversation.conversation_id
    options.onConversationReady?.(conversation)
    const resolvedProjectId = options.projectId ?? currentPageContext.value?.projectId ?? conversation.project_id ?? null
    const uploadedFiles = await composerStore.uploadQueued(conversationId, resolvedProjectId)
    const attachments = [...uploadedFiles, ...(options.files || [])]
    const messageFiles = [...attachments, ...(options.displayFiles || [])]
    if (!content && attachments.length) {
      const names = attachments
        .map((file: any) => file?.file_name || file?.name)
        .filter(Boolean)
        .slice(0, 5)
      content = names.length
        ? t('我上传了 {0} 个文件：{1}。请只处理本轮上传的这些文件，不要继续历史消息中的其他任务。', [attachments.length, names.join('、')])
        : t('我上传了 {0} 个文件。请只处理本轮上传的这些文件，不要继续历史消息中的其他任务。', [attachments.length])
    }
    if (!content && !attachments.length) {
      error.value = t('没有可发送的消息或文件')
      return null
    }
    const existingStream = streamStore.get(conversationId)
    if (existingStream?.mode === 'follow') {
      streamStore.removeStale(conversationId)
    }
    // 运行中的 stream（mode==='turn'）不再拦截：后端把运行中插入的消息记为
    // 增量注入，在工具边界优雅暂停当前 turn 并自动接续新一轮（见下方 injected 分支）。
    const contextRefs = (options.contextRefs || workbenchContextRefs.value || []).map(normalizeContextRef).filter((item: any) => item.id)
    const structuredPayload = {
      page_context: currentPageContext.value,
      execution_context: {
        ...(options.executionContext || buildPageExecutionContextEvidence(options.module || null)),
        context_refs: contextRefs,
        attachments,
        files: attachments,
      },
      context_refs: contextRefs,
      attachments: messageFiles,
      files: messageFiles,
    }
    const message = await aiRuntime.addMessage(conversationId, {
      role: 'user',
      message_type: 'plain',
      content,
      structured_payload: structuredPayload,
    }) as any
    const generatedConversation = message?.generated_conversation
    if (message && Object.prototype.hasOwnProperty.call(message, 'generated_conversation')) {
      delete message.generated_conversation
    }
    const currentConversation = generatedConversation?.conversation_id ? {
      ...conversation,
      ...generatedConversation,
    } as ConversationSession : conversation
    activeStore.appendMessage(conversationId, message, conversation)
    if (generatedConversation?.conversation_id) {
      listStore.upsert(generatedConversation)
      activeStore.updateConversation(conversationId, generatedConversation)
    }
    listStore.upsert({
      ...currentConversation,
      last_message_at: message.created_at,
      runtime_status: 'running',
      last_execution_status: 'running',
    })
    if (message?.injected === true) {
      // 增量注入：后端已在工具边界暂停当前 turn 并自动接续新一轮，本轮不再发起 /stream。
      // 切换到会话级 follow 订阅，以接收注入消息新一轮的事件（旧 turn 的 source 级流会被替换）。
      clearWorkbenchContextRefs()
      if (streamStore.get(conversationId)) streamStore.removeStale(conversationId)
      void followConversationRuntimeEvents(conversationId).catch(() => null)
      return { conversation, message }
    }
    try {
      await streamConversationTurn(conversationId, message.message_id, content, structuredPayload.execution_context)
    } finally {
      clearWorkbenchContextRefs()
    }
    return { conversation, message }
  }

  async function triggerExecution(payload: TriggerExecutionPayload) {
    if (payload.autoOpen !== false) openWorkbench()
    const moduleName = payload.module || payload.executionContext?.module || currentPageContext.value?.module || 'general_ai'
    const projectId = payload.projectId ?? payload.executionContext?.project_id ?? currentPageContext.value?.projectId ?? null
    const requestedConversationId = String(payload.conversationId || '').trim()
    let conversation: ConversationSession
    if (requestedConversationId) {
      await fetchWorkbenchConversationList({ projectId: projectId ?? undefined }).catch(() => [])
      await switchWorkbenchConversation(requestedConversationId)
      const existing = activeStore.detailsByConversation[requestedConversationId]?.conversation
      if (!existing) throw new Error(t('指定的 AI 会话不存在或不可访问'))
      conversation = existing
    } else {
      const entity = entityFromExecutionContext(payload.executionContext || payload.params || {})
      conversation = await aiRuntime.createConversation({
        project_id: projectId,
        module: moduleName,
        stage: null,
        title: t('新对话'),
        related_entity_type: entity.type,
        related_entity_id: normalizeRelatedEntityId(entity.id),
      }) as ConversationSession
      activeStore.setDraft({ conversation, messages: [], attachments: [], contextItems: [] })
      listStore.upsert(conversation)
    }
    return sendWorkbenchMessage({
      projectId: conversation.project_id,
      module: moduleName,
      content: buildPageActionMessage(payload),
      executionContext: {
        ...(payload.executionContext || {}),
        source: payload.executionContext?.source || 'page_action',
        module: moduleName,
        action: payload.action || payload.executionContext?.action,
        params: payload.params || payload.executionContext?.params || {},
      },
      files: payload.files || [],
      displayFiles: payload.displayFiles || [],
    })
  }

  async function streamConversationTurn(conversationId: string, sourceMessageId: string, content: string, executionContext?: Record<string, any> | null) {
    const controller = new AbortController()
    let shouldFollow = false
    streamStore.set(conversationId, { conversationId, sourceMessageId, controller, status: 'running', mode: 'turn' })
    updateConversationRuntime(conversationId, 'running')
    try {
      const response = await fetch(apiUrl(`/v1/ai/conversations/${conversationId}/stream`), {
        method: 'POST',
        headers: streamHeaders(projectIdForConversation(conversationId)),
        body: JSON.stringify({ message_id: sourceMessageId, content, execution_context: executionContext || {} }),
        signal: controller.signal,
      })
      const terminalSeen = await consumeResponseStream(response, conversationId, sourceMessageId)
      const synchronized = await synchronizeConversationRuntime(conversationId, sourceMessageId, {
        repairFromStart: !terminalSeen,
      })
      if (!terminalSeen) {
        shouldFollow = !synchronized.terminalSeen
          && (!synchronized.refreshed || synchronized.status === 'running')
      }
    } catch (err: any) {
      if (err?.name !== 'AbortError') {
        const synchronized = await synchronizeConversationRuntime(conversationId, sourceMessageId, { repairFromStart: true })
        if (synchronized.terminalSeen || (synchronized.refreshed && synchronized.status !== 'running')) {
          shouldFollow = false
        } else if (isRetriableRuntimeStreamError(err) && (!synchronized.refreshed || synchronized.status === 'running')) {
          shouldFollow = true
        } else {
          applyStreamEvent(conversationId, sourceMessageId, failedEvent(sourceMessageId, normalizeStreamErrorMessage(err)))
          updateConversationRuntime(conversationId, 'ended')
        }
      }
    } finally {
      streamStore.remove(conversationId, controller)
      await fetchWorkbenchConversationList({ projectId: currentPageContext.value?.projectId ?? undefined }).catch(() => [])
      void refreshConversationTitleUntilSettled(conversationId)
      if (shouldFollow) void followConversationRuntimeEvents(conversationId, sourceMessageId)
      else reconcileRuntimeSubscription(conversationId)
    }
  }

  // 访谈式 ask 卡片里内联上传的文档：在 resume 前先把文件落到会话附件，
  // 再把附件元数据放进 resume 载荷，供后端 Harness 上下文读取。
  async function uploadResumeAttachments(conversationId: string, projectId: number | null, files: File[]) {
    const resolvedProjectId = projectId ?? currentPageContext.value?.projectId ?? null
    const safeFiles = (files || []).filter((file) => file && file.name)
    if (!conversationId || !safeFiles.length) return []
    const uploadOptions = { project_id: resolvedProjectId || undefined }
    if (safeFiles.length > 1) {
      const form = new FormData()
      safeFiles.forEach((file) => form.append('files', file))
      const result = await aiRuntime.uploadAttachmentsBatch(conversationId, form, uploadOptions) as any
      const items = normalizeBatchUploadItems(result)
      items.forEach((item: any) => requestFileIntakePlan({
        fileId: item.file_id,
        projectId: resolvedProjectId,
        entry: 'ai_conversation',
        fileName: item.file_name,
        initialPlan: item.intake_plan || null,
      }))
      return items
    }
    const form = new FormData()
    form.append('file', safeFiles[0])
    const result = await aiRuntime.uploadAttachment(conversationId, form, uploadOptions) as any
    const data = unwrapApiPayload(result) || result || {}
    if (data?.file_id) {
      requestFileIntakePlan({
        fileId: data.file_id,
        projectId: resolvedProjectId,
        entry: 'ai_conversation',
        fileName: data.file_name,
        initialPlan: data.intake_plan || null,
      })
    }
    return data ? [data] : []
  }

  async function resumeWorkbenchConversation(payload: Record<string, any> = {}) {
    const conversationId = activeStore.activeId
    if (!conversationId) return
    // 本机草稿会话（新建会话但还没发过消息）在后端不存在：任何 /conversations/{id}/resume
    // 都必然 404（真机日志：ConversationSession with id draft_… not found）。这里直接给
    // 可读原因，别把它伪装成「Harness Agent 执行失败：404」。
    if (isDraftConversationId(conversationId)) {
      error.value = t('当前会话还没有发送过消息，没有等待回复的 AI 请求')
      throw new Error(error.value)
    }
    const interrupt = workbenchAgentState.value?.interrupt || {}
    const hasPersistedAskIdentity = Boolean(
      String(payload.ask_request_id || payload.request_id || '').trim()
      && payload.answer
      && Array.isArray(payload.answer.answers),
    )
    const credentialRef = String(payload.credential_ref || '').trim()
    const isCredentialResume = Boolean(
      credentialRef
      && (
        interrupt.credential_required === true
        || interrupt.interaction_kind === 'credential_card'
        || payload.credential_required === true
        || payload.interaction_kind === 'credential_card'
      ),
    )
    const hasPersistedCredentialIdentity = Boolean(
      isCredentialResume
      && String(payload.ask_request_id || payload.request_id || '').trim(),
    )
    if (!isWaitingForUserInput(workbenchAgentState.value, interrupt)
      && !hasPersistedAskIdentity
      && !hasPersistedCredentialIdentity) {
      error.value = t('当前会话没有等待回复的 AI 请求')
      throw new Error(error.value)
    }
    const resumePayload = isCredentialResume
      ? buildCredentialResumePayload(credentialRef, { ...interrupt, ...payload })
      : buildUserInputResumePayload(payload.answer || payload.user_input, { ...interrupt, ...payload })
    if (!resumePayload) return
    const sourceMessageId = resumePayload.source_message_id
    const controller = new AbortController()
    let shouldFollow = false
    if (streamStore.get(conversationId)) streamStore.removeStale(conversationId)
    // Keep the persisted ask visible until the server accepts the response and
    // emits the matching resolved state patch. A local optimistic clear makes
    // a blur/reload race look like an answered request.
    activeStore.patchAgentState(conversationId, {
      runtime_status: 'waiting_user_input',
    })
    updateConversationRuntime(conversationId, 'waiting_user_input')
    streamStore.set(conversationId, { conversationId, sourceMessageId, controller, status: 'running', mode: 'resume' })
    try {
      const response = await fetch(apiUrl(`/v1/ai/conversations/${conversationId}/resume`), {
        method: 'POST',
        headers: streamHeaders(projectIdForConversation(conversationId)),
        body: JSON.stringify(resumePayload),
        signal: controller.signal,
      })
      const terminalSeen = await consumeResponseStream(response, conversationId, sourceMessageId)
      // The resume endpoint starts its SSE cursor after the durable resolved
      // patch. Rebuild the source-scoped lifecycle from sequence zero so a
      // later event cannot advance the cursor past that answer fact.
      const synchronized = await synchronizeConversationRuntime(conversationId, sourceMessageId, {
        repairFromStart: true,
      })
      if (!terminalSeen) {
        shouldFollow = !synchronized.terminalSeen
          && (!synchronized.refreshed || synchronized.status === 'running')
      }
    } catch (err: any) {
      if (err?.name !== 'AbortError') {
        const synchronized = await synchronizeConversationRuntime(conversationId, sourceMessageId, { repairFromStart: true })
        if (err instanceof RuntimeStreamHttpError
          && !synchronized.terminalSeen
          && synchronized.status === 'waiting_user_input') {
          throw err
        }
        if (!synchronized.terminalSeen
          && synchronized.status === 'waiting_user_input'
          && (isRetriableRuntimeStreamError(err) || !synchronized.refreshed)) {
          throw err
        }
        if (synchronized.terminalSeen || (synchronized.refreshed && synchronized.status !== 'running')) {
          shouldFollow = false
        } else if (isRetriableRuntimeStreamError(err) && (!synchronized.refreshed || synchronized.status === 'running')) {
          shouldFollow = true
        } else {
          applyStreamEvent(conversationId, sourceMessageId, failedEvent(sourceMessageId, normalizeStreamErrorMessage(err)))
          updateConversationRuntime(conversationId, 'ended')
        }
      }
    } finally {
      streamStore.remove(conversationId, controller)
      if (shouldFollow) void followConversationRuntimeEvents(conversationId, sourceMessageId).catch(() => null)
      else reconcileRuntimeSubscription(conversationId)
    }
  }

  async function retryWorkbenchModelRequest(options: {
    sourceMessageId: string
    conversationId?: string | null
  }) {
    const conversationId = options.conversationId || activeStore.activeId
    const sourceMessageId = String(options.sourceMessageId || '').trim()
    if (!conversationId || !sourceMessageId) {
      error.value = t('缺少可重新请求的原消息')
      throw new Error(error.value)
    }
    if (streamStore.get(conversationId)) {
      error.value = t('AI 正在处理当前请求，请等待完成后再重试')
      throw new Error(error.value)
    }

    error.value = ''
    try {
      const payload = unwrapApiPayload(await aiRuntime.retryModelRequest(conversationId, sourceMessageId)) || {}
      const executionSourceId = String(payload.execution_source_id || payload.source_message_id || '').trim()
      if (!executionSourceId) throw new Error(t('服务端未返回新的模型请求标识'))

      updateConversationRuntime(conversationId, 'running')
      void followConversationRuntimeEvents(conversationId, executionSourceId).catch(() => null)
      return payload
    } catch (err: any) {
      error.value = err?.message || t('重新请求模型失败')
      throw err
    }
  }

  function ensureConversationRuntimeSubscription(conversationId: string) {
    if (!conversationId) return
    const target = activeStore.detailsByConversation[conversationId]?.conversation
      || listStore.items.find((item) => item.conversation_id === conversationId)
    const status = resolveConversationRuntimeStatus(target)
    const currentStream = streamStore.get(conversationId)
    if (currentStream?.mode === 'follow' && status !== 'running') {
      streamStore.removeStale(conversationId)
    }
    if (streamStore.get(conversationId)) return
    if (status === 'running') {
      void followConversationRuntimeEvents(conversationId).catch(() => null)
    }
  }

  function reconcileRuntimeSubscription(conversationId: string) {
    const target = activeStore.detailsByConversation[conversationId]?.conversation
      || listStore.items.find((item) => item.conversation_id === conversationId)
    if (resolveConversationRuntimeStatus(target) === 'running') {
      ensureConversationRuntimeSubscription(conversationId)
    } else {
      streamStore.removeStale(conversationId)
    }
  }

  async function followConversationRuntimeEvents(conversationId: string, requestedSourceMessageId = '') {
    if (!conversationId || streamStore.get(conversationId)) return
    const sourceMessageId = String(requestedSourceMessageId || '').trim()
    const controller = new AbortController()
    streamStore.set(conversationId, { conversationId, sourceMessageId, controller, status: 'running', mode: 'follow' })
    let failureCount = 0
    try {
      while (!controller.signal.aborted) {
        try {
          const params = new URLSearchParams({
            after_sequence: String(projectionStore.runtimeViewsByConversation[conversationId]?.nextSequence || 0),
            view: 'display',
            limit: '100',
          })
          if (sourceMessageId) params.set('message_id', sourceMessageId)
          const response = await fetch(apiUrl(`/v1/ai/conversations/${conversationId}/events/stream?${params.toString()}`), {
            method: 'GET',
            headers: streamHeaders(projectIdForConversation(conversationId)),
            signal: controller.signal,
          })
          const terminalSeen = await consumeResponseStream(response, conversationId, sourceMessageId)
          const synchronized = await synchronizeConversationRuntime(conversationId, sourceMessageId, {
            repairFromStart: !terminalSeen,
          })
          if (terminalSeen || synchronized.terminalSeen || synchronized.status !== 'running') break
          failureCount += 1
        } catch (err: any) {
          if (err?.name === 'AbortError' || controller.signal.aborted) break
          const synchronized = await synchronizeConversationRuntime(conversationId, sourceMessageId, { repairFromStart: true })
          if (synchronized.terminalSeen || (synchronized.refreshed && synchronized.status !== 'running')) break
          if (!isRetriableRuntimeStreamError(err)) {
            error.value = normalizeStreamErrorMessage(err)
            break
          }
          failureCount += 1
        }
        const shouldContinue = await waitForRuntimeStreamReconnect(
          runtimeStreamReconnectDelayMs(failureCount),
          controller.signal,
        )
        if (!shouldContinue) break
      }
    } finally {
      streamStore.remove(conversationId, controller)
    }
  }

  async function synchronizeConversationRuntime(
    conversationId: string,
    sourceMessageId = '',
    options: { repairFromStart?: boolean } = {},
  ) {
    const afterSequence = options.repairFromStart
      ? 0
      : projectionStore.runtimeViewsByConversation[conversationId]?.nextSequence || 0
    const [replayResult, detailResult] = await Promise.allSettled([
      // A clean ordered SSE only needs the persisted tail. After an EOF or
      // transport error, rebuild the current turn from zero because the live
      // cursor may already have advanced past an event lost during reconnect.
      replayWorkbenchRuntimeEvents(conversationId, afterSequence, sourceMessageId),
      fetchWorkbenchConversation(conversationId, { replayEvents: false }),
    ])
    const replayPage = replayResult.status === 'fulfilled' ? replayResult.value : null
    const target = activeStore.detailsByConversation[conversationId]?.conversation
      || listStore.items.find((item) => item.conversation_id === conversationId)
    return {
      refreshed: detailResult.status === 'fulfilled',
      status: resolveConversationRuntimeStatus(target),
      terminalSeen: runtimeReplayHasTerminalEvent(replayPage, sourceMessageId),
    }
  }

  async function consumeResponseStream(response: Response, conversationId: string, sourceMessageId: string) {
    if (!response.ok) throw new RuntimeStreamHttpError(response.status, await readRuntimeStreamErrorDetail(response))
    if (!response.body) throw new Error(t('Harness Agent SSE 响应没有可读取的数据流'))
    return consumeSse(response.body, (event) => applyStreamEvent(conversationId, sourceMessageId, event))
  }

  function applyStreamEvent(conversationId: string, sourceMessageId: string, event: any) {
    const eventSourceMessageId = String(event?.source_message_id || event?.message_id || '').trim()
    const effectiveSourceMessageId = sourceMessageId
      || streamStore.bindSourceMessageId(conversationId, eventSourceMessageId)
      || eventSourceMessageId
    // 流式事件走批量队列（≤16ms 合并一次写入）：每个事件都全量重投影的代价太大
    projectionStore.enqueue(conversationId, effectiveSourceMessageId, event)
    applyConversationTitleProjection(conversationId, event)
    const eventType = String(event?.event_type || '')
    const status = String(event?.status || event?.execution_status || '').toLowerCase()
    const isCancelled = ['cancelled', 'canceled', 'interrupted', 'stopped', 'cancel_requested'].includes(status)
    const eventSequence = event?.sequence
    const currentAgentState = activeStore.agentStateByConversation[conversationId] || {}
    const currentAgentSequence = Number(currentAgentState?.checkpoint?.latest_sequence)
    const numericEventSequence = Number(eventSequence)
    const terminalAgentState = ['completed', 'ended', 'failed', 'cancelled', 'canceled', 'stopped', 'interrupted']
      .includes(String(currentAgentState?.runtime_status || '').toLowerCase())
    const unsequencedRegression = !Number.isFinite(numericEventSequence)
      && terminalAgentState
      && !['done', 'error'].includes(eventType)
    const staleRuntimeEvent = Number.isFinite(numericEventSequence)
      && Number.isFinite(currentAgentSequence)
      && numericEventSequence < currentAgentSequence
      || unsequencedRegression
    const statePatch = event?.patch || event?.structured_payload?.patch || {}
    const normalizedStatePatch = {
      ...(event?.patch && typeof event.patch === 'object' ? event.patch : {}),
      ...(event?.structured_payload?.patch && typeof event.structured_payload.patch === 'object' ? event.structured_payload.patch : {}),
    }
    if (eventType === 'state_patch') {
      activeStore.patchAgentState(conversationId, {
        ...normalizedStatePatch,
        runtime_status: 'running',
      }, eventSequence)
    }
    const toolKey = String(
      event?.tool_key
      || event?.tool_name
      || event?.display_tool_key
      || event?.trace?.tool_key
      || '',
    ).trim().toLowerCase()
    if (eventType === 'state_patch' && (Array.isArray(normalizedStatePatch?.todos) || Array.isArray(statePatch?.todos))) {
      activeStore.patchAgentState(conversationId, {
        todos: normalizedStatePatch.todos,
        runtime_status: 'running',
      }, eventSequence)
    } else if (toolKey === 'write_todos') {
      const todoSnapshot = extractAiTodoSnapshot(event)
      if (todoSnapshot.found) {
        activeStore.patchAgentState(conversationId, {
          todos: todoSnapshot.todos,
          runtime_status: 'running',
        }, eventSequence)
      }
    }
    if (eventType === 'memory_maintenance') {
      const currentMemory = activeStore.agentStateByConversation[conversationId]?.memory || {}
      activeStore.patchAgentState(conversationId, {
        memory: {
          ...currentMemory,
          visible: true,
          last_action: {
            action: event?.memory_action || event?.action || '',
            status: event?.status || '',
            summary: event?.summary || '',
            memory_id: event?.memory_id || event?.memoryId || '',
            dimension: event?.dimension || '',
            memory_type: event?.memory_type || event?.memoryType || '',
            reason: event?.reason || '',
          },
        },
        runtime_status: 'running',
      }, eventSequence)
    }
    if (['quality_agent_activity_changed', 'quality_review_evaluated', 'quality_review_skipped'].includes(eventType)) {
      const qualityStatus = eventType === 'quality_agent_activity_changed' && status === 'running'
        ? 'running'
        : 'completed'
      activeStore.patchAgentState(conversationId, {
        quality_activity_sequence: event?.sequence || Date.now(),
        quality_activity_status: qualityStatus,
        quality_activity_summary: event?.summary || event?.display?.summary || '',
        ...(qualityStatus === 'running' ? { runtime_status: 'running' } : {}),
      }, eventSequence)
    }
    if (eventType === 'done' || eventType === 'error' || isCancelled) {
      activeStore.patchAgentState(conversationId, {
        quality_activity_sequence: event?.sequence || Date.now(),
        quality_activity_status: 'completed',
        completion_state: eventType === 'error' || ['failed', 'error', 'failure'].includes(status)
          ? 'failed'
          : isCancelled || ['cancelled', 'canceled', 'interrupted', 'stopped'].includes(status)
            ? 'cancelled'
            : 'completed',
        runtime_status: eventType === 'done' && ['failed', 'error'].includes(status)
          ? 'failed'
          : eventType === 'done'
            ? 'completed'
            : eventType === 'error'
              ? 'failed'
              : 'cancelled',
        interrupt: null,
      }, eventSequence)
      // 终态后补一次用量投影：轮询可能在最后一次模型调用落库前就停了，
      // 底部统计条不能停在"差最后一次调用"的旧数字上。
      if (!staleRuntimeEvent) void fetchWorkbenchUsageStats(conversationId).catch(() => null)
    }
    if (eventType === 'tool_call_finished' || eventType === 'display_tool_step') {
      dispatchUiGuideActions(event)
    }
    if (eventType === 'done' && !staleRuntimeEvent) {
      dispatchUiGuideActions(event)
      updateConversationRuntime(conversationId, 'ended')
      streamStore.remove(conversationId)
      dispatchBusinessRefreshOnce(event, { seenKeys: dispatchedBusinessRefreshKeys })
      // 本轮正常结束后，自动把排队消息顶上去（自动插话发送队首）。
      void autoSteerNextQueuedItemIfIdle(conversationId)
    } else if (eventType === 'ontology_progress' && !staleRuntimeEvent) {
      dispatchBusinessRefreshOnce(event, { seenKeys: dispatchedBusinessRefreshKeys })
    } else if (eventType === 'business_progress' && !staleRuntimeEvent) {
      dispatchBusinessRefreshOnce(event, { seenKeys: dispatchedBusinessRefreshKeys })
    } else if (isCancelled && !staleRuntimeEvent) {
      updateConversationRuntime(conversationId, 'ended')
      streamStore.remove(conversationId)
    } else if (eventType === 'error' && !staleRuntimeEvent) {
      updateConversationRuntime(conversationId, 'ended')
      streamStore.remove(conversationId)
    } else if (eventType === 'waiting_user_input' && !staleRuntimeEvent) {
      activeStore.patchAgentState(conversationId, {
        runtime_status: 'waiting_user_input',
        interrupt: {
          event_id: event?.event_id || '',
          source_message_id: event?.source_message_id || event?.message_id || sourceMessageId,
          question: event?.question || event?.summary || t('需要你的输入'),
          ask_request_id: event?.ask_request_id || event?.request_id || '',
          param_name: event?.param_name || '',
          param_type: event?.param_type || 'text',
          options: Array.isArray(event?.options) ? event.options : [],
          questions: Array.isArray(event?.questions) ? event.questions : [],
          interaction_kind: event?.interaction_kind || '',
          credential_required: event?.credential_required === true,
          draft_id: event?.draft_id || '',
          credential_endpoint: event?.credential_endpoint || '',
          fields: Array.isArray(event?.fields) ? event.fields : [],
          blocking: event?.blocking !== false,
          status: 'waiting',
          interrupt_id: event?.interrupt_id || '',
          checkpoint_thread_id: event?.checkpoint_thread_id || '',
          checkpoint_ns: event?.checkpoint_ns || '',
        },
      }, eventSequence)
      updateConversationRuntime(conversationId, 'waiting_user_input')
    } else if (!staleRuntimeEvent) {
      updateConversationRuntime(conversationId, 'running')
    }
  }

  function dispatchUiGuideActions(event: any) {
    const resultPayload = event?.result_payload || event?.result || {}
    const resultData = resultPayload?.data || {}
    const displayPayload = event?.display || {}
    const actions = Array.isArray(event?.next_actions || event?.structured_payload?.next_actions || resultData?.next_actions || displayPayload?.next_actions)
      ? (event.next_actions || event.structured_payload?.next_actions || resultData.next_actions || displayPayload.next_actions)
      : []
    const guideActions = actions.filter((action: any) => action?.type === 'ui_guide' && action?.auto_execute === true)
    if (!guideActions.length || typeof window === 'undefined') return
    window.dispatchEvent(new CustomEvent('ai-runtime:ui-guide', {
      detail: { actions: guideActions },
    }))
  }

  async function stopWorkbenchStreaming() {
    const id = activeStore.activeId
    if (!id) return
    const state = streamStore.get(id)
    const sourceMessageId = String(
      state?.sourceMessageId
      || workbenchAgentState.value?.interrupt?.source_message_id
      || '',
    ).trim()
    if (state?.status === 'stopping') return
    if (state) streamStore.markStopping(id)
    let stoppedSourceMessageId = sourceMessageId
    try {
      const response = await aiRuntime.stopStream(id, {
        message_id: sourceMessageId || undefined,
        reason: 'user_stopped',
        ask_request_id: workbenchAgentState.value?.interrupt?.ask_request_id || undefined,
      }) as any
      stoppedSourceMessageId = response?.execution_source_id || sourceMessageId
    } catch {
      // 请求层已展示错误。保留订阅和停止按钮，允许重试。
      if (state && streamStore.get(id) === state) state.status = 'running'
      return false
    }
    state?.controller?.abort()
    streamStore.remove(id, state?.controller)
    // 停止后同步清掉 agent state 的运行态：质检绿点（quality_activity_status）
    // 与输入流底部三点加载动画（runtime_status）都据此渲染，不能等 fire-and-forget
    // 的 fetchAgentState 回填，否则会残留 running 指示。即使 sourceMessageId 缺失
    // 也要先清 UI 态，避免停止后残留加载动画。
    activeStore.patchAgentState(id, {
      quality_activity_status: 'completed',
      runtime_status: 'cancelled',
      completion_state: 'cancelled',
      interrupt: null,
    })
    if (stoppedSourceMessageId) {
      await synchronizeConversationRuntime(id, stoppedSourceMessageId, { repairFromStart: true }).catch(() => null)
    }
    return true
  }

  function queueWorkbenchFiles(files: File[] = []) {
    composerStore.queue(activeStore.activeId || 'draft', files)
  }

  function removeQueuedWorkbenchFile(uploadId: string) {
    composerStore.removeQueued(activeStore.activeId || 'draft', uploadId)
  }

  /**
   * 清空待发送队列（用户 2026-10-16：上传几百个文件时附件区顶满整个面板，需要一个批量出口）。
   * 只对**还没上传成功**的条目生效 —— 已进上下文的文件不属于"待发送队列"，不该被顺手清掉。
   */
  function clearQueuedWorkbenchFiles() {
    const key = activeStore.activeId || 'draft'
    const pendingIds = composerStore
      .items(key)
      .filter((item: any) => item?.uploadStatus !== 'uploaded')
      .map((item: any) => String(item?.id || ''))
      .filter(Boolean)
    for (const id of pendingIds) composerStore.removeQueued(key, id)
    return pendingIds.length
  }

  /** 项目范围切换期间为 true —— 让「会话 id 回写 URL」的 watch 跳过复位引起的变化（用户 2026-10-19）。 */
  let conversationScopeResetting = false

  /**
   * 切换项目范围时**复位当前会话**（用户 2026-10-16）。
   *
   * 症状：从"有项目"切到"不选择项目"（或换项目）后，左栏已经是「暂无会话 / 选择项目」，
   * 中栏对话面板还留着上一个项目的会话内容 —— 因为会话选择（`activeId`）跟项目范围无关、
   * 不会自己清。凡是要换项目范围的地方（左栏项目切换 / 不选择项目）都调它一次即可。
   *
   * 用户 2026-10-19（串行复现）：复位会**触发 `ProjectWorkbench` 的「会话 id 回写 URL」watch**，
   * 它在下个微任务里 `router.replace(去掉 conversation_id)`；调用方紧接着发起的 `router.push`
   * （切项目 / 去 /start）还没走完守卫，就被这条 replace **取消**（Vue Router：新的导航取消未完成导航）
   * ⇒ 真机表现为"第一次切项目 / 点不选择项目没反应，要再点一次"（基线探针：push-call 后 17ms 出现
   * replace-call，随后 afterEach 报 Navigation cancelled，URL 停在旧项目只掉了 query）。
   * 所以复位期间要挂一个抑制标记，让回写 URL 的 watch 跳过这次变化；目标路由本身自带正确的 query。
   */
  function resetConversationScope() {
    conversationScopeResetting = true
    activeStore.setActive(null)
    // pre 冲刷的 watch 在当前微任务内先跑，本回调在其后把标记放掉（下一次真正的会话变化照常同步 URL）。
    nextTick(() => { conversationScopeResetting = false })
  }

  /** 复位引起的 activeId 变化是否需要跳过「会话→URL」同步（见 resetConversationScope 注释）。 */
  function isConversationScopeResetting() {
    return conversationScopeResetting
  }

  function setPageContext(context: PageContextPayload | null) {
    const normalized = normalizePageContext(context)
    const previousProjectId = currentPageContext.value?.projectId ?? null
    const nextProjectId = normalized?.projectId ?? null
    currentPageContext.value = normalized
    /**
     * 用户 2026-10-16：**切换项目（含切到"不选择项目"）必须复位当前会话**。
     * 症状：左栏已经变成"暂无会话 / 未命名会话"，中间还留着上一个项目的会话内容。
     *
     * 只在"本来就在某个项目里、且项目真的变了"时复位：
     *  · 首次挂载（previous=null）不复位 —— 否则会打断 URL 深链刚打开的会话；
     *  · 同一项目内切模块/实体不复位 —— 那不改变会话范围。
     */
    if (previousProjectId !== null && previousProjectId !== nextProjectId) {
      activeStore.setActive(null)
    }
  }

  function registerPageContext(context: PageContextPayload | null) {
    const normalized = normalizePageContext(context)
    const current = currentPageContext.value
    if (current?.entityType || current?.entityId) {
      if (!normalized?.entityType && !normalized?.entityId) return
    }
    currentPageContext.value = normalized
  }

  function clearPageContext() {
    currentPageContext.value = null
  }

  function clearCurrentPageContext() {
    clearPageContext()
  }

  function buildPageExecutionContextEvidence(moduleOverride?: string | null) {
    const ctx = currentPageContext.value
    if (!ctx) return { source: 'page_context', module: moduleOverride || 'general_ai' }
    const moduleName = moduleOverride || ctx.module
    return {
      source: 'page_context',
      module: moduleName,
      project_id: ctx.projectId,
      route_name: ctx.routeName,
      route_path: ctx.routePath,
      page_module: ctx.module,
      entity_type: ctx.entityType,
      entity_id: ctx.entityId,
      selection: ctx.selection || {},
      runtime_summary: ctx.runtimeSummary || {},
      filters: ctx.filters || {},
      summary: ctx.summary,
      ...extractRouteEvidence(ctx.routePath || ''),
    }
  }

  function isConversationPinned(conversationId?: string | null) {
    return Boolean(listStore.items.find((item) => item.conversation_id === conversationId)?.is_pinned)
  }

  async function toggleConversationPinned(conversationId: string) {
    const target = listStore.items.find((item) => item.conversation_id === conversationId)
    const next = !target?.is_pinned
    await updateConversationMeta(conversationId, { is_pinned: next })
    return next
  }

  async function toggleConversationFavorite(conversationId: string) {
    const target = listStore.items.find((item) => item.conversation_id === conversationId)
    const next = !target?.is_favorite
    await updateConversationMeta(conversationId, { is_favorite: next })
    return next
  }

  async function updateConversationMeta(conversationId: string, data: Record<string, any>) {
    const updated = await aiRuntime.updateConversation(conversationId, data) as ConversationSession
    listStore.upsert(updated)
    activeStore.updateConversation(conversationId, updated)
    return updated
  }

  async function deleteConversation(conversationId: string) {
    await aiRuntime.deleteConversation(conversationId)
    activeStore.remove(conversationId)
    projectionStore.remove(conversationId)
    listStore.remove(conversationId)
    if (!activeStore.activeId && listStore.items[0]?.conversation_id) await switchWorkbenchConversation(listStore.items[0].conversation_id)
  }

  /**
   * 归档 / 恢复会话（用户 2026-09-25）：会话不再支持删除，只能归档；
   * 归档是软状态（PATCH status），列表里用 status 分流到「已归档」入口，可随时恢复。
   */
  async function archiveWorkbenchConversation(conversationId: string) {
    if (!conversationId) return
    await aiRuntime.updateConversation(conversationId, { status: 'archived' })
    listStore.upsert({ conversation_id: conversationId, status: 'archived' } as any)
    // 归档的是当前会话就换一个可用的，避免停在一个已归档会话上
    if (String(activeStore.activeId || '') === String(conversationId)) {
      const next = listStore.items.find(item => (
        item.conversation_id !== conversationId && String((item as any).status || '') !== 'archived'
      ))
      if (next?.conversation_id) await switchWorkbenchConversation(next.conversation_id)
      else activeStore.setActive(null)
    }
  }

  async function restoreWorkbenchConversation(conversationId: string) {
    if (!conversationId) return
    await aiRuntime.updateConversation(conversationId, { status: 'active' })
    listStore.upsert({ conversation_id: conversationId, status: 'active' } as any)
  }

  function markConversationRead(conversationId: string) {
    listStore.markRead(conversationId)
  }

  function updateConversationRuntime(conversationId: string, status: string) {
    listStore.setRuntimeStatus(conversationId, status)
    activeStore.updateConversation(conversationId, {
      runtime_status: status,
      last_execution_status: status,
    })
  }

  async function enqueueWorkbenchMessage(options: {
    conversationId: string
    content: string
    executionContext?: Record<string, any> | null
  }) {
    const content = String(options.content || '').trim()
    if (!content) { error.value = t('没有可排队的消息'); return null }
    const item = await aiRuntime.enqueueConversationItem(options.conversationId, {
      content,
      execution_context: options.executionContext || buildPageExecutionContextEvidence(null),
    })
    window.dispatchEvent(new CustomEvent('harness:queue-changed'))
    return item
  }

  async function steerWorkbenchQueueItem(options: {
    conversationId: string
    queueItemId: string
    content: string
    executionContext?: Record<string, any> | null
    stopCurrent?: boolean
  }) {
    const conversationId = options.conversationId
    if (options.stopCurrent !== false) {
      await stopWorkbenchStreaming()
    }
    const res = await aiRuntime.steerQueueItem(conversationId, options.queueItemId) as any
    const data = res || {}
    const messageId = data?.message_id
    if (!messageId) throw new Error(data?.error || t('插话发送失败'))
    const ctx = data?.execution_context || options.executionContext || null
    const conversation = activeStore.detailsByConversation[conversationId]?.conversation
    if (conversation) {
      activeStore.appendMessage(conversationId, {
        message_id: messageId,
        role: 'user',
        message_type: 'plain',
        content: options.content,
        structured_payload: { execution_context: ctx, steered_from_queue_item: options.queueItemId },
      }, conversation)
    }
    listStore.setRuntimeStatus(conversationId, 'running')
    window.dispatchEvent(new CustomEvent('harness:queue-changed'))
    await streamConversationTurn(conversationId, messageId, options.content, ctx)
  }

  async function autoSteerNextQueuedItemIfIdle(conversationId: string) {
    if (!conversationId || autoSteerInFlight.has(conversationId)) return
    // 仅对当前活跃会话的排队消息自动顶上去：后台会话不应当被打断。
    if (activeStore.activeId !== conversationId) return
    const agentState = activeStore.agentStateByConversation[conversationId] || {}
    if (isWaitingForUserInput(agentState, agentState?.interrupt)) return
    const currentStream = streamStore.get(conversationId)
    if (currentStream) return
    autoSteerInFlight.add(conversationId)
    try {
      const queue = await aiRuntime.listConversationQueue(conversationId)
      const items = Array.isArray(queue) ? queue : []
      if (!items.length) return
      const first = items[0]
      await steerWorkbenchQueueItem({
        conversationId,
        queueItemId: first.queue_item_id,
        content: first.content,
        executionContext: first.execution_context || null,
        stopCurrent: false,
      })
    } catch {
      // 自动顶上去失败不阻断：队列仍保留，用户可手动插话发送。
    } finally {
      autoSteerInFlight.delete(conversationId)
    }
  }

  return {
    workbenchOpen,
    workbenchLayout,
    workbenchInputPrefill,
    workbenchContextRefs,
    workbenchMentionResourceSuggestions,
    workbenchMentionResourceTotal,
    workbenchMentionResourcePage,
    workbenchMentionResourcePageSize,
    workbenchConversationList,
    workbenchConversationsHasMore,
    workbenchConversationsLoadingMore,
    loadMoreWorkbenchConversations,
    workbenchConversationId,
    workbenchConversation,
    workbenchMessages,
    workbenchUploadItems,
    workbenchAgentState,
    workbenchConversationRunning,
    workbenchUsageStats,
    currentWorkbenchSending,
    workbenchTurnSections,
    // 长会话分页（2026-09-30）：首屏只加载最近一窗 + 按需「加载更早」
    workbenchHasEarlierHistory,
    workbenchEarliestLoadedSequence,
    workbenchLoadingEarlier,
    loadEarlierWorkbenchHistory,
    currentPageContext,
    loadingList,
    loadingDetail,
    error,
    fabStatus,
    fabSummary,
    conversationIndicators,
    initWorkbenchLayout,
    updateWorkbenchLayout,
    persistWorkbenchLayout,
    resetWorkbenchLayout,
    openWorkbench,
    closeWorkbench,
    toggleWorkbench,
    prefillWorkbenchInput,
    getWorkbenchInputPrefill,
    consumeWorkbenchPrefillExecutionContext,
    clearWorkbenchInputPrefill,
    searchWorkbenchContextResources,
    addWorkbenchContextRef,
    removeWorkbenchContextRef,
    clearWorkbenchContextRefs,
    loadWorkbenchShell,
    fetchWorkbenchConversationList,
    fetchWorkbenchConversation,
    replayWorkbenchRuntimeEvents,
    fetchAgentState,
    fetchWorkbenchUsageStats,
    switchWorkbenchConversation,
    openWorkbenchForConversation,
    createNewWorkbenchConversation,
    // 2026-11-02：按指定 Agent 新开会话（AI 治理中心「用此 Agent 新开会话」）。
    createWorkbenchConversationForAgent,
    sendWorkbenchMessage,
    enqueueWorkbenchMessage,
    steerWorkbenchQueueItem,
    autoSteerNextQueuedItemIfIdle,
    triggerExecution,
    resumeWorkbenchConversation,
    uploadResumeAttachments,
    retryWorkbenchModelRequest,
    followConversationRuntimeEvents,
    stopWorkbenchStreaming,
    queueWorkbenchFiles,
    removeQueuedWorkbenchFile,
    clearQueuedWorkbenchFiles,
    setPageContext,
    resetConversationScope,
    isConversationScopeResetting,
    registerPageContext,
    clearPageContext,
    clearCurrentPageContext,
    buildPageExecutionContextEvidence,
    isConversationPinned,
    toggleConversationPinned,
    toggleConversationFavorite,
    updateConversationMeta,
    deleteConversation,
    archiveWorkbenchConversation,
    restoreWorkbenchConversation,
    markConversationRead,
    resolveConversationRuntimeStatus,
    hasUnreadConversation,
  }
})

function conversationBelongsToProject(conversation: ConversationSession | null | undefined, projectId: number | null | undefined) {
  if (!conversation) return true
  const rawProjectId = (conversation as any).project_id ?? (conversation as any).projectId ?? null
  if (projectId == null) return rawProjectId == null || Number(rawProjectId) === 0
  const conversationProjectId = Number(rawProjectId)
  return Number.isFinite(conversationProjectId) && conversationProjectId === Number(projectId)
}

async function consumeSse(body: ReadableStream<Uint8Array>, onEvent: (event: any) => void) {
  const reader = body.getReader()
  const decoder = new TextDecoder('utf-8')
  let buffer = ''
  let terminalSeen = false
  try {
    while (true) {
      const { value, done } = await reader.read()
      if (done) break
      buffer += decoder.decode(value, { stream: true })
      const chunks = buffer.split(/\n\n/)
      buffer = chunks.pop() || ''
      for (const chunk of chunks) {
        const dataLines = chunk
          .split(/\r?\n/)
          .filter((line) => line.startsWith('data:'))
          .map((line) => line.replace(/^data:\s?/, ''))
        if (!dataLines.length) continue
        const raw = dataLines.join('\n').trim()
        if (!raw || raw === '[DONE]') continue
        try {
          const parsed = JSON.parse(raw)
          const event = parsed?.data || parsed
          onEvent(event)
          if (isTerminalRuntimeStreamEvent(event)) terminalSeen = true
        } catch {
          // Ignore non-json heartbeat frames.
        }
      }
      if (terminalSeen) break
    }
  } finally {
    if (terminalSeen) {
      await reader.cancel().catch(() => null)
    }
  }
  return terminalSeen
}

class RuntimeStreamHttpError extends Error {
  status: number

  constructor(status: number, detail = '') {
    super(buildRuntimeStreamErrorMessage(status, detail))
    this.name = 'RuntimeStreamHttpError'
    this.status = status
  }
}

/** 读取非 2xx 响应里的可读原因（解析与文案见 utils/runtimeStreamError.js）。 */
async function readRuntimeStreamErrorDetail(response: Response) {
  try {
    return extractRuntimeStreamErrorDetail(await response.text())
  } catch {
    return ''
  }
}

function runtimeReplayHasTerminalEvent(payload: any, sourceMessageId = '') {
  const body = unwrapApiPayload(payload) || {}
  const items = Array.isArray(body?.items) ? body.items : []
  return items.some((item: any) => {
    const eventType = String(item?.event_type || item?.type || '').toLowerCase()
    const eventSourceMessageId = String(item?.source_message_id || item?.message_id || '')
    return (eventType === 'done' || eventType === 'error')
      && (!sourceMessageId || !eventSourceMessageId || eventSourceMessageId === sourceMessageId)
  })
}

function waitForRuntimeStreamReconnect(delayMs: number, signal: AbortSignal): Promise<boolean> {
  if (signal.aborted) return Promise.resolve(false)
  return new Promise((resolve) => {
    const onAbort = () => {
      clearTimeout(timer)
      signal.removeEventListener('abort', onAbort)
      resolve(false)
    }
    const timer = setTimeout(() => {
      signal.removeEventListener('abort', onAbort)
      resolve(true)
    }, Math.max(0, delayMs))
    signal.addEventListener('abort', onAbort, { once: true })
  })
}

function isTerminalRuntimeStreamEvent(event: any) {
  const eventType = String(event?.event_type || event?.type || '').toLowerCase()
  return eventType === 'done'
    || eventType === 'error'
    || eventType === 'waiting_user_input'
}

function streamHeaders(projectId: unknown = null) {
  const normalizedProjectId = normalizeProjectId(projectId)
  // 平台令牌只用于本轮工具读取平台本体；治理后端内存保存，不落库。
  const platformToken = localStorage.getItem('data_agent_token')
  return {
    'Content-Type': 'application/json',
    ...(localStorage.getItem('accessToken') ? { Authorization: `Bearer ${localStorage.getItem('accessToken')}` } : {}),
    ...(normalizedProjectId ? { 'X-Project-Id': normalizedProjectId } : {}),
    ...(platformToken ? { 'X-Platform-Token': platformToken } : {}),
  }
}

function failedEvent(sourceMessageId: string, summary: string) {
  return {
    event_type: 'error',
    source_message_id: sourceMessageId,
    parent_message_id: sourceMessageId,
    status: 'failed',
    summary,
    display: { title: t('执行失败'), summary, block_kind: 'error' },
  }
}

function normalizeStreamErrorMessage(err: any) {
  const raw = String(err?.message || '').trim()
  if (!raw || /network\s*error/i.test(raw) || /failed\s+to\s+fetch/i.test(raw)) {
    return t('AI 执行连接中断或超时，请稍后重试；如果重复出现，请检查后端流式日志。')
  }
  return raw
}

function buildPageActionMessage(payload: TriggerExecutionPayload) {
  const instruction = String(payload.instruction || payload.params?.instruction || payload.executionContext?.instruction || '').trim()
  if (instruction) return instruction
  const action = pageActionLabel(payload)
  const params = payload.params || payload.executionContext?.params || {}
  const target = [
    params.datasource_name || payload.executionContext?.datasource_name,
    params.document_name || payload.executionContext?.document_name || params.source_name || payload.executionContext?.source_name || params.file_name || payload.executionContext?.file_name,
    params.model_name || payload.executionContext?.model_name,
  ].filter(Boolean).join('，')
  const scopeText = selectedDatasourceScopeText(params.selected_datasources || payload.executionContext?.selected_datasources)
  const base = target ? `${action}：${target}` : action
  return scopeText ? `${base}\n\n${scopeText}` : base
}

function pageActionLabel(payload: TriggerExecutionPayload) {
  return String(payload.actionLabel || payload.params?.action_label || payload.executionContext?.action_label || payload.action || t('Harness Agent 任务')).trim()
}

function selectedDatasourceScopeText(value: any) {
  if (!Array.isArray(value) || !value.length) return ''
  const normalized = value
    .map((item: any) => {
      const name = String(item?.datasource_name || item?.datasourceName || item?.name || item?.datasource_id || '').trim()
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
      if (!name && !tables.length) return ''
      const tableText = tables.length
        ? t('（{0}{1}）', [tables.slice(0, 6).join('、'), tables.length > 6 ? t(' 等 {0} 张表', [tables.length]) : ''])
        : ''
      return t('{0}{1}', [name || t('数据来源'), tableText])
    })
    .filter(Boolean)
    .slice(0, 5)
  if (!normalized.length) return ''
  const suffix = value.length > normalized.length ? t(' 等 {0} 个数据来源', [value.length]) : ''
  return t('已选择数据来源：{0}{1}', [normalized.join('；'), suffix])
}

function entityFromExecutionContext(context: Record<string, any>) {
  if (context.datasource_id) return { type: 'datasource', id: String(context.datasource_id) }
  if (context.model_id) return { type: 'ontology_model', id: String(context.model_id) }
  if (context.session_id) return { type: 'ontology_session', id: String(context.session_id) }
  if (context.job_id) return { type: 'knowledge_job', id: String(context.job_id) }
  return { type: null, id: null }
}

function normalizeRelatedEntityId(value: any) {
  if (value === undefined || value === null || value === '') return null
  return String(value)
}

function extractRouteEvidence(routePath: string) {
  const dataAccessMatch = routePath.match(/\/data-access\/(\d+)/)
  if (dataAccessMatch) return { datasource_id: Number(dataAccessMatch[1]) }
  const projectMatch = routePath.match(/\/project\/(\d+)/)
  return projectMatch ? { project_id: Number(projectMatch[1]) } : {}
}

function normalizeBatchUploadItems(result: any) {
  const data = unwrapApiPayload(result) || result || {}
  const candidates = [
    data.files,
    data.items,
    data.uploaded_items,
    data.uploaded,
    Array.isArray(data) ? data : null,
  ]
  for (const candidate of candidates) {
    if (Array.isArray(candidate)) return candidate
  }
  return []
}

function batchUploadFailureMessage(payload: any) {
  const failures = Array.isArray(payload?.failures) ? payload.failures : []
  const first = failures[0]
  if (first?.file_name && first?.error) return t('{0} 上传失败：{1}', [first.file_name, first.error])
  if (first?.error) return t('文件上传失败：{0}', [first.error])
  return t('部分文件上传失败，请重试失败文件')
}








