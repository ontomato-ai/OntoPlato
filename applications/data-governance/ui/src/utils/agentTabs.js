/**
 * Merge an execution-chain detail snapshot with the latest index snapshot.
 *
 * The detail endpoint carries the child transcript, while the conversation
 * index is the inexpensive source that keeps Agent lifecycle status current.
 * Prefer fields from the index for an existing run so a cached detail payload
 * cannot keep a completed quality Agent looking like it is still running.
 */
import { t } from '@/i18n'

export function mergeAgentTabSources(detailAgents = [], indexedAgents = []) {
  const detail = Array.isArray(detailAgents) ? detailAgents.filter(Boolean) : []
  const indexed = Array.isArray(indexedAgents) ? indexedAgents.filter(Boolean) : []
  if (!detail.length) return indexed
  if (!indexed.length) return detail

  const latestByIdentity = new Map()
  indexed.forEach((agent) => {
    latestByIdentity.set(agentIdentity(agent), agent)
  })

  const consumed = new Set()
  const merged = detail.map((agent) => {
    const identity = agentIdentity(agent)
    const latest = latestByIdentity.get(identity)
    if (!latest) return agent
    consumed.add(identity)
    return { ...agent, ...latest }
  })

  indexed.forEach((agent) => {
    const identity = agentIdentity(agent)
    if (!consumed.has(identity) && !detail.some((item) => agentIdentity(item) === identity)) {
      merged.push(agent)
    }
  })
  return merged
}

/**
 * Build one conversation-level Agent tab list from recent execution traces.
 * The selected trace keeps its detailed transcript, while historical child
 * Agents retain the trace needed to load their own replay on demand.
 */
export function mergeConversationAgentTabs(
  detailAgents = [],
  executionItems = [],
  selectedRootTraceId = '',
  detailRootTraceId,
) {
  const items = Array.isArray(executionItems) ? executionItems.filter(Boolean) : []
  const selectedTraceId = String(
    selectedRootTraceId || items[0]?.trace?.root_trace_id || '',
  ).trim()
  const indexedAgents = items.flatMap((item) => {
    const rootTraceId = String(item?.trace?.root_trace_id || '').trim()
    const agents = Array.isArray(item?.agents) ? item.agents : []
    return agents.map((agent) => ({
      ...agent,
      execution_root_trace_id: rootTraceId || agent?.execution_root_trace_id || '',
    }))
  })
  const selectedIndexedAgents = indexedAgents.filter((agent) => (
    agent.execution_root_trace_id === selectedTraceId
  ))
  const resolvedDetailTraceId = detailRootTraceId === undefined
    ? selectedTraceId
    : String(detailRootTraceId || '').trim()
  const selectedDetailAgents = resolvedDetailTraceId === selectedTraceId
    ? (Array.isArray(detailAgents) ? detailAgents : []).map((agent) => ({
      ...agent,
      execution_root_trace_id: selectedTraceId || agent?.execution_root_trace_id || '',
    }))
    : []
  const selectedAgents = mergeAgentTabSources(
    selectedDetailAgents,
    selectedIndexedAgents,
  )
  const primary = selectedAgents.find((agent) => (
    String(agent?.agent_role || agent?.role || '').toLowerCase() === 'primary'
  )) || indexedAgents.find((agent) => (
    String(agent?.agent_role || agent?.role || '').toLowerCase() === 'primary'
  ))

  const detailByRunId = new Map(
    selectedDetailAgents
      .filter((agent) => String(agent?.agent_run_id || '').trim())
      .map((agent) => [String(agent.agent_run_id).trim(), agent]),
  )
  const latestChildren = new Map()
  for (const candidate of [
    ...indexedAgents,
    ...selectedDetailAgents,
  ]) {
    const role = String(candidate?.agent_role || candidate?.role || '').toLowerCase()
    if (role === 'primary') continue
    const identity = logicalAgentIdentity(candidate)
    if (latestChildren.has(identity)) continue
    const detail = detailByRunId.get(String(candidate?.agent_run_id || '').trim())
    latestChildren.set(identity, detail ? { ...candidate, ...detail } : candidate)
  }

  return [
    ...(primary ? [primary] : []),
    ...latestChildren.values(),
  ]
}

export function mergePendingAgentTab(
  agentTabs = [],
  pendingAgent = null,
  selectedRootTraceId = '',
) {
  const agents = Array.isArray(agentTabs) ? agentTabs.filter(Boolean) : []
  if (!pendingAgent) return agents
  const pendingIdentity = logicalAgentIdentity(pendingAgent)
  const currentTraceId = String(selectedRootTraceId || '').trim()
  const currentRunExists = agents.some((agent) => (
    logicalAgentIdentity(agent) === pendingIdentity
    && Boolean(String(agent?.agent_run_id || '').trim())
    && (
      !currentTraceId
      || String(agent?.execution_root_trace_id || '').trim() === currentTraceId
    )
  ))
  if (currentRunExists) return agents
  const replacementIndex = agents.findIndex((agent) => (
    logicalAgentIdentity(agent) === pendingIdentity
  ))
  if (replacementIndex < 0) return [...agents, pendingAgent]
  return agents.map((agent, index) => (
    index === replacementIndex ? pendingAgent : agent
  ))
}

export function logicalAgentIdentity(agent = {}) {
  const role = String(agent?.agent_role || agent?.role || 'specialist').trim().toLowerCase()
  if (role === 'primary') return 'primary'
  const agentKey = String(agent?.agent_key || '').trim()
  if (agentKey) return `key:${agentKey}`
  if (role === 'quality') return 'role:quality'
  const runId = String(agent?.agent_run_id || '').trim()
  if (runId) return `run:${runId}`
  return `${role}:${Number(agent?.sequence || 0)}`
}

function agentIdentity(agent = {}) {
  const runId = String(agent?.agent_run_id || '').trim()
  if (runId) return `run:${runId}`
  const agentKey = String(agent?.agent_key || '').trim()
  if (agentKey) return `key:${agentKey}`
  const role = String(agent?.agent_role || agent?.role || 'specialist').trim().toLowerCase()
  return `${role}:${Number(agent?.sequence || 0)}`
}

// 运行态归一：后端会在运行中给出多种中间状态，前端统一显示成「运行中」。
export const RUNNING_AGENT_STATUSES = [
  'running',
  'queued',
  'waiting_first_token',
  'model_streaming',
  'tool_running',
]

export function isAgentStatusRunning(status) {
  return RUNNING_AGENT_STATUSES.includes(String(status || '').toLowerCase())
}

const AGENT_STATUS_LABELS = {
  running: t('运行中'),
  completed: t('已完成'),
  succeeded: t('已完成'),
  finished: t('已完成'),
  failed: t('失败'),
  error: t('失败'),
  review_failed: t('评审未通过'),
  // 后端 AgentRun 的终态之一（run_lifecycle.TERMINAL_STATUSES）；漏了它会被兜底成
  // 「待运行」，把"已经结束"显示成"还没开始"（conv_a162672b5593 的通用子代理就是这样）
  timed_out: t('已超时'),
  timeout: t('已超时'),
  expired: t('已超时'),
  cancelled: t('已取消'),
  canceled: t('已取消'),
  waiting: t('等待中'),
  idle: t('待运行'),
}

// 真正"还没开始"的状态：只有这些才允许显示成「待运行」
const PENDING_AGENT_STATUSES = new Set(['', 'idle', 'pending', 'created', 'not_started'])

export function agentStatusLabel(status) {
  const key = String(status || '').trim().toLowerCase()
  if (isAgentStatusRunning(key)) return AGENT_STATUS_LABELS.running
  const known = AGENT_STATUS_LABELS[key]
  if (known) return known
  if (PENDING_AGENT_STATUSES.has(key)) return t('待运行')
  // 未登记的状态绝不猜成「待运行」：宁可把原始状态码亮出来（可排查），
  // 也不能把"已经结束/异常结束"说成"还没开始"
  return key
}

/**
 * 能不能关掉这条已显示的 Agent tab（关掉即回到「⋯」里）。主 Agent 是会话本体，不关。
 */
export function canCloseAgentTab(agent = {}) {
  const role = String(agent?.role || agent?.agent_role || '').trim().toLowerCase()
  return role !== 'primary'
}

/**
 * 按「已打开」集合把 Agent tab 拆成 tab 栏显示的 + 收在「⋯」里的。
 *
 * 默认策略（用户 2026-09-13 拍板）：**只显示主 Agent，子 Agent 一律先收进「⋯」**，
 * 点「⋯」里的某一条才把它作为 tab 打开。这样 tab 栏不会被一轮建模里冒出来的多个
 * 子 Agent 撑满，也不会因为它们结束而留下噪音；需要盯某个子 Agent 时再把它打开。
 *
 * - 主 Agent 恒定显示；
 * - 子 Agent 只有出现在 `openedKeys` 里才显示，其余进 hidden（按原顺序）；
 * - 已打开的子 Agent 依然保留自己的实时状态（绿点/已完成等）。
 */
export function splitAgentTabsByOpened(agents = [], openedKeys = []) {
  const list = Array.isArray(agents) ? agents.filter(Boolean) : []
  const opened = openedKeys instanceof Set
    ? openedKeys
    : new Set(Array.isArray(openedKeys) ? openedKeys : [])
  const visible = []
  const hidden = []
  list.forEach((agent) => {
    const role = String(agent?.role || '').trim().toLowerCase()
    if (role === 'primary' || opened.has(String(agent?.key || ''))) {
      visible.push(agent)
      return
    }
    hidden.push(agent)
  })
  return { visible, hidden }
}

/** 「⋯」按钮上的提示：有几个收起的 Agent、其中有几个正在跑。 */
export function summarizeHiddenAgentTabs(agents = []) {
  const list = Array.isArray(agents) ? agents.filter(Boolean) : []
  return {
    total: list.length,
    running: list.filter((agent) => isAgentStatusRunning(agent?.status)).length,
  }
}
