import { t } from '@/i18n'
const ACTIVE_STATUSES = new Set(['running', 'in_progress', 'processing', 'pending', 'queued', 'waiting'])
const TERMINAL_SUCCESS_STATUSES = new Set(['completed', 'complete', 'success', 'succeeded', 'done', 'ended'])
// blocked（业务校验未通过）不属于执行失败：完成门禁结果由门禁事件承载，会话
// 执行终态只有 completed/failed/cancelled。历史 done 事件里残留的 completion_state
// = "blocked" 若被归一为 failed，会让已结束会话的计划胶囊误显示「失败」。
const FAILED_STATUSES = new Set(['failed', 'error', 'failure'])
const CANCELLED_STATUSES = new Set(['cancelled', 'canceled', 'stopped', 'interrupted'])

/**
 * Extract one complete write_todos snapshot from a runtime event. DeepAgents
 * may wrap Command(update=...) several levels deep (data.value.update.todos).
 * `found` is separate from the array so an empty snapshot can clear stale UI.
 */
export function extractAiTodoSnapshot(event = {}) {
  if (!isPlainObject(event)) return { found: false, todos: [] }
  const toolKey = String(
    event.tool_key
      || event.tool_name
      || event.display_tool_key
      || event.trace?.tool_key
      || '',
  ).trim().toLowerCase()
  const allowLegacyItems = toolKey === 'write_todos'
    || Object.prototype.hasOwnProperty.call(event, 'items')
    || Object.prototype.hasOwnProperty.call(event, 'tasks')
  const roots = [
    event,
    event.patch,
    event.structured_payload?.patch,
    event.args,
    event.data,
    event.result,
    event.result_payload,
    event.trace,
  ]

  function find(value, seen = new Set()) {
    if (!isPlainObject(value)) return { found: false, todos: [] }
    if (seen.has(value)) return { found: false, todos: [] }
    seen.add(value)
    if (Array.isArray(value.todos)) return { found: true, todos: value.todos }
    if (allowLegacyItems) {
      for (const key of ['items', 'tasks']) {
        if (Array.isArray(value[key])) return { found: true, todos: value[key] }
      }
    }
    for (const child of Object.values(value)) {
      const result = find(child, seen)
      if (result.found) return result
    }
    return { found: false, todos: [] }
  }

  for (const root of roots) {
    const result = find(root)
    if (result.found) return result
  }
  return { found: false, todos: [] }
}

/**
 * Server state is a complete durable snapshot, while SSE can arrive after an
 * earlier GET has started. Keep the newest observed sequence authoritative.
 */
export function mergeAiAgentStateSnapshot(current = {}, snapshot = {}) {
  const existing = isPlainObject(current) ? current : {}
  const incoming = isPlainObject(snapshot) ? snapshot : {}
  const existingHasSequence = isPlainObject(existing.checkpoint)
    && Object.prototype.hasOwnProperty.call(existing.checkpoint, 'latest_sequence')
  const incomingSequence = agentStateSequence(incoming)
  const existingSequence = agentStateSequence(existing)
  if (incomingSequence < existingSequence || (existingHasSequence && incomingSequence === existingSequence)) return existing
  return mergeAiAgentStateValues(existing, incoming)
}

export function patchAiAgentStateAtSequence(current = {}, patch = {}, sequence) {
  const existing = isPlainObject(current) ? current : {}
  const incoming = isPlainObject(patch) ? patch : {}
  const currentSequence = agentStateSequence(existing)
  const eventSequence = normalizeSequence(sequence)
  if (eventSequence !== null && eventSequence <= currentSequence
    && isPlainObject(existing.checkpoint)
    && Object.prototype.hasOwnProperty.call(existing.checkpoint, 'latest_sequence')) return existing
  if (eventSequence === null && isTerminalRuntimeStatus(existing.runtime_status)
    && ['running', 'waiting_user_input', 'waiting_confirmation', 'pending_confirmation'].includes(String(incoming.runtime_status || '').toLowerCase())) {
    return existing
  }

  const next = mergeAiAgentStateValues(existing, incoming)
  if (eventSequence === null) return next
  const patchSequence = agentStateSequence(incoming)
  next.checkpoint = {
    ...(isPlainObject(existing.checkpoint) ? existing.checkpoint : {}),
    ...(isPlainObject(incoming.checkpoint) ? incoming.checkpoint : {}),
    latest_sequence: Math.max(currentSequence, patchSequence, eventSequence),
  }
  return next
}

export function buildAiTaskProgressModel(agentState = {}) {
  const state = isPlainObject(agentState) ? agentState : {}
  const rawSteps = normalizeTodos(state.todos)
  const rawRuntimeStatus = String(state.runtime_status || state.status || '').trim()
  const runtimeStatus = canonicalStatus(rawRuntimeStatus || inferPlanStatus(rawSteps))
  // 计划胶囊只投影运行生命周期；completion_state 属于业务完成契约，
  // 例如质检 max_iterations_reached 会是 blocked，但不代表 Agent Run 执行失败。
  const status = runtimeStatus
  const steps = closeStaleStepsForTerminalRuntime(rawSteps, status)
  const total = steps.length
  const completed = steps.filter((step) => step.status === 'completed').length
  const activeIndex = findActiveStepIndex(steps, status)
  const latestStep = activeIndex >= 0 ? steps[activeIndex] : steps[steps.length - 1] || null
  const currentStep = total ? Math.max(1, Math.min(total, activeIndex >= 0 ? activeIndex + 1 : completed || total)) : 0
  // 任一运行终态都关闭胶囊；失败原因仍由会话时间线中的终态事件承载。
  // 必须存在原始运行态，避免仅凭全部 todo 完成就在回复流结束前提前隐藏。
  const terminalRuntimeFact = Boolean(rawRuntimeStatus)
    && ['completed', 'failed', 'cancelled'].includes(status)
  // 用户 2026-09-30：**会话空闲时不再留胶囊**。原判定只排除"终态运行事实"，于是
  // "有 todos 但运行态缺失/未知"（刷新页面后、恢复的老会话、状态未透传）会让胶囊**永久停留**，
  // 表现为"没有任务在跑却一直占着一行"。
  // 这里用**归一后的状态**判定活跃度（允许由 todos 推断：例如某步 in_progress → 推断为 running，
  // 说明确实在跑，此时即便 runtime_status 尚未透传也应当显示）；
  // completed/cancelled/failed 以及"无运行态且步骤全完成"都会落到非活跃 → 隐藏。
  const activeRuntimeFact = isActiveRuntimeStatus(status)
  const visible = shouldShowProgress({
    total,
    terminalRuntimeFact,
    activeRuntimeFact,
  })

  return {
    visible,
    status,
    total,
    completed,
    currentStep,
    progressText: total
      ? t('第 {0}/{1} 步{2}', [currentStep, total, ['failed', 'cancelled'].includes(status) ? ` · ${statusText(status)}` : ''])
      : statusText(status),
    latestTitle: latestStep?.title || (visible ? t('AI 正在执行任务') : ''),
    steps,
  }
}

function closeStaleStepsForTerminalRuntime(steps, status) {
  if (status === 'completed') {
    return steps.map((step) => {
      if (step.status === 'failed' || step.status === 'cancelled') return step
      if (step.status === 'completed') return step
      return {
        ...step,
        status: 'completed',
        statusText: statusText('completed'),
      }
    })
  }
  if (status === 'failed' || status === 'cancelled') {
    // 失败/取消终态下，把仍在执行的步骤关闭到对应终态，其余步骤保持原状。
    return steps.map((step) => (
      step.status === 'running'
        ? { ...step, status, statusText: statusText(status) }
        : step
    ))
  }
  return steps
}

function normalizeTodos(todos) {
  if (!Array.isArray(todos)) return []
  return todos
    .map((item, index) => {
      if (!item || typeof item !== 'object') return null
      const title = String(item.title || item.text || item.content || item.step || item.name || '').trim()
      if (!title) return null
      if (isTechnicalTodoTitle(title)) return null
      const status = canonicalStatus(item.status || item.state)
      return {
        id: String(item.id || item.key || `step-${index + 1}`),
        index: Number(item.index || index + 1),
        title,
        status,
        statusText: statusText(status),
      }
    })
    .filter(Boolean)
}

function isTechnicalTodoTitle(title) {
  const text = String(title || '').trim()
  if (!text) return true
  if (/^[{[]/.test(text)) return true
  if (/(^|[\s"'`])(?:apply|manage|adapter|ws|profile|fetch|sample|preview|read|write|edit|grep|glob|task|job)_[a-z0-9_]+/i.test(text)) return true
  if (/\b(?:tool_key|tool_name|execution_snapshot_id|artifact_id|report_id|conversation_id|datasource_id|schema\.json|TOOL\.md)\b/i.test(text)) return true
  if (/\b(?:JSON|args|kwargs|payload|schema|function|class|debug|traceback|stdout|stderr)\b/.test(text)) return true
  if (/\/(?:api|backend|frontend|services|tools|skills)\//i.test(text)) return true
  return false
}

function canonicalStatus(value) {
  const raw = String(value || '').trim().toLowerCase()
  if (TERMINAL_SUCCESS_STATUSES.has(raw)) return 'completed'
  if (FAILED_STATUSES.has(raw)) return 'failed'
  if (CANCELLED_STATUSES.has(raw)) return 'cancelled'
  if (['running', 'in_progress', 'processing'].includes(raw)) return 'running'
  if (['pending', 'queued', 'waiting', 'waiting_user_input', 'waiting_confirmation', 'pending_confirmation', 'planned', 'draft'].includes(raw)) return 'pending'
  return raw || 'pending'
}

/**
 * 用户 2026-09-30：**是否处于活跃运行态**。
 * 经 `canonicalStatus` 归一后，活跃态只剩两种：
 * - `running`（执行中）
 * - `pending`（排队 / 等待用户输入 / 等待确认 —— 这些仍应显示胶囊，因为需要用户介入）
 * 其余（completed / failed / cancelled / idle / 运行态缺失）都不算"正在跑"。
 */
function isActiveRuntimeStatus(status) {
  return status === 'running' || status === 'pending'
}

function statusText(status) {  const map = {
    completed: t('已完成'),
    running: t('执行中'),
    pending: t('等待中'),
    failed: t('失败'),
    cancelled: t('已停止'),
  }
  return map[status] || t('等待中')
}

function inferPlanStatus(steps) {
  if (!steps.length) return 'idle'
  if (steps.some((step) => step.status === 'failed')) return 'failed'
  if (steps.some((step) => step.status === 'cancelled')) return 'cancelled'
  if (steps.some((step) => ACTIVE_STATUSES.has(step.status))) return 'running'
  if (steps.every((step) => step.status === 'completed')) return 'completed'
  return 'pending'
}

function findActiveStepIndex(steps, status) {
  const runningIndex = steps.findIndex((step) => step.status === 'running')
  if (runningIndex >= 0) return runningIndex
  if (status === 'failed' || status === 'cancelled') {
    const terminalIndex = steps.findIndex((step) => step.status === status)
    if (terminalIndex >= 0) return terminalIndex
  }
  const failedIndex = steps.findIndex((step) => step.status === 'failed')
  if (failedIndex >= 0) return failedIndex
  const pendingIndex = steps.findIndex((step) => step.status === 'pending')
  if (pendingIndex >= 0 && status !== 'completed') return pendingIndex
  return -1
}

function shouldShowProgress({ total, terminalRuntimeFact, activeRuntimeFact = true }) {
  if (total <= 0) return false
  // 终态（完成/失败/取消）立即关闭
  if (terminalRuntimeFact) return false
  // 用户 2026-09-30：**只有确实在跑（或等待用户介入）才显示**，避免空闲会话永久留一行胶囊
  return Boolean(activeRuntimeFact)
}

function isPlainObject(value) {
  return Boolean(value && typeof value === 'object' && !Array.isArray(value))
}

function mergeAiAgentStateValues(current, update) {
  const hasCheckpoint = isPlainObject(current.checkpoint) || isPlainObject(update.checkpoint)
  const next = { ...current, ...update }
  if (hasCheckpoint) {
    next.checkpoint = {
      ...(isPlainObject(current.checkpoint) ? current.checkpoint : {}),
      ...(isPlainObject(update.checkpoint) ? update.checkpoint : {}),
    }
  }
  return next
}

function agentStateSequence(state) {
  return normalizeSequence(state?.checkpoint?.latest_sequence) ?? 0
}

function normalizeSequence(value) {
  if (typeof value === 'boolean' || value === null || value === undefined || value === '') return null
  const parsed = Number(value)
  if (!Number.isFinite(parsed) || parsed < 0) return null
  return Math.floor(parsed)
}

function isTerminalRuntimeStatus(value) {
  return ['completed', 'complete', 'success', 'succeeded', 'done', 'ended', 'failed', 'error', 'failure', 'cancelled', 'canceled', 'stopped', 'interrupted'].includes(String(value || '').trim().toLowerCase())
}
