export const BUSINESS_REFRESH_EVENT = 'harness:business-refresh'

// 语义刷新事件 → 工作台重载动作。
//
// 设计口径（2026-09-13）：**只刷新工具明确声明的部分，不再无条件刷新左侧资源**。
// 每个工具的 metadata.json 用 `business_refresh_events` 声明自己改动了什么，
// 这里把它映射到需要重载的工作台部分；没有登记的事件就是 no-op（无副作用），
// 不会再有「任意事件都顺带刷新左侧资源树」的兜底行为。
// 新增工具/事件时必须在此登记对应动作，否则改动不会反映到前端（见 linked-changes.md）。
// 导出给契约测试：后端工具新增 business_refresh_events 时必须与项目数据刷新中枢同步登记。
export const WORKBENCH_REFRESH_ACTIONS = {
  // 本体建模
  refresh_ontology: ['refreshOntology', 'refreshResources', 'refreshQuality', 'refreshCoverage', 'refreshQuestions', 'refreshGovernance'],
  ontology_modeling_draft_updated: ['refreshOntology', 'refreshResources'],
  ontology_modeling_scope_updated: ['refreshResources', 'refreshQuality', 'refreshCoverage', 'refreshSync', 'refreshGovernance'],
  ontology_capability_draft_updated: ['refreshOntology', 'refreshResources'],
  ontology_capability_updated: ['refreshOntology', 'refreshResources', 'refreshCoverage', 'refreshGovernance'],
  ontology_evidence_analysis_updated: ['refreshOntology', 'refreshResources', 'refreshQuality', 'refreshGovernance'],
  ontology_governance_todo_refreshed: ['refreshGovernance'],
  // 业务问题与知识引用
  business_questions_updated: ['refreshResources', 'refreshQuestions'],
  question_references_updated: ['refreshOntology', 'refreshResources', 'refreshQuestions'],
  question_validation_updated: ['refreshOntology', 'refreshResources', 'refreshQuality', 'refreshQuestions', 'refreshGovernance'],
  knowledge_references_updated: ['refreshOntology', 'refreshResources', 'refreshGovernance'],
  knowledge_assets_updated: ['refreshResources'],
  knowledge_extraction_updated: ['refreshResources'],
  knowledge_flow_updated: ['refreshResources'],
  industry_knowledge_updated: ['refreshResources'],
  project_knowledge_indexed: ['refreshResources'],
  // 映射与覆盖
  mapping_rules_updated: ['refreshResources', 'refreshCoverage', 'refreshQuality', 'refreshGovernance'],
  // 规则画布/编译结果变了同样影响发布检查（规则可执行性、字段覆盖等都是待办项）：
  // 少了 refreshGovernance 时，AI 生成完映射规则后顶部「本体发布检查」会停在旧状态。
  mapping_rule_canvas_updated: ['refreshResources', 'refreshCoverage', 'refreshQuality', 'refreshGovernance'],
  refresh_mapping: ['refreshResources', 'refreshCoverage', 'refreshQuality', 'refreshGovernance'],
  // 数据接入
  data_access_refreshed: ['refreshResources', 'refreshQuality', 'refreshCoverage'],
  data_access_quality_refreshed: ['refreshQuality', 'refreshCoverage', 'refreshResources'],
  refresh_data_access: ['refreshResources', 'refreshQuality', 'refreshCoverage'],
  source_data_updated: ['refreshResources', 'refreshQuality'],
  source_relationship_facts_updated: ['refreshResources', 'refreshQuality'],
  api_source_onboarding_updated: ['refreshResources'],
  data_source_registered: ['refreshResources'],
  // 建模报告与发布
  modeling_report_updated: ['refreshOntology', 'refreshResources', 'refreshQuality', 'refreshQuestions', 'refreshGovernance'],
  refresh_release_candidates: ['refreshCoverage', 'refreshGovernance'],
  // 目标端/同步
  sync_pipeline_updated: ['refreshSync', 'refreshResources'],
  external_business_state_changed: ['refreshResources'],
  analytics_semantics_updated: ['refreshResources', 'refreshQuestions', 'refreshGovernance'],
  analytics_semantics_published: ['refreshResources', 'refreshQuestions', 'refreshSync'],
  project_resources_updated: ['refreshResources'],
  // 技能目录属于 AI 治理面，与工作台左侧资源无关：显式登记为空，避免被误当成未知事件。
  refresh_skills: [],
}

// 通用刷新工具（refresh_workbench_view）直接下发动作名，用于运行期指定要刷新的部分。
const WORKBENCH_ACTION_NAMES = new Set([
  'refreshOntology',
  'refreshResources',
  'refreshQuality',
  'refreshCoverage',
  'refreshQuestions',
  'refreshGovernance',
  'refreshSync',
])

const WORKBENCH_REFRESH_DEBOUNCE_MS = 800
const CANCELLED_DONE_STATUSES = new Set(['cancelled', 'canceled', 'interrupted', 'stopped', 'cancel_requested'])
const FAILED_DONE_STATUSES = new Set(['failed', 'error'])

function normalizeStatus(value = '') {
  return String(value || '').trim().toLowerCase()
}

// ontology_progress / business_progress / done 都按同一口径去重取事件名。
function uniqueRefreshEventNames(event = {}) {
  const seen = new Set()
  const result = []
  for (const raw of Array.isArray(event.business_refresh_events) ? event.business_refresh_events : []) {
    const value = String(raw || '').trim()
    if (!value || seen.has(value)) continue
    seen.add(value)
    result.push(value)
  }
  return result
}

export function normalizeBusinessRefreshEvents(event = {}) {
  // 本体渐进刷新：建模过程中工具完成即透出 ontology_progress，前端据此去抖刷新图谱。
  if (event?.event_type === 'ontology_progress') {
    return uniqueRefreshEventNames(event)
  }
  // 通用中间刷新：goal 等非本体工具在 run 过程中即透出 business_progress（如 goal_updated）。
  if (event?.event_type === 'business_progress') {
    return uniqueRefreshEventNames(event)
  }
  if (event?.event_type !== 'done') return []
  const status = normalizeStatus(event.status || event.execution_status)
  if (CANCELLED_DONE_STATUSES.has(status) || FAILED_DONE_STATUSES.has(status)) return []
  // 会话结束只刷新工具明确声明的部分；没有声明就什么都不刷（不再兜底全量刷新）。
  return uniqueRefreshEventNames(event)
}

export function buildBusinessRefreshPayload(event = {}) {
  return {
    events: normalizeBusinessRefreshEvents(event),
    source: event,
    conversation_id: event?.conversation_id || '',
    project_id: event?.project_id ?? null,
    module: event?.module || '',
    stage: event?.stage || '',
  }
}

export function dispatchBusinessRefresh(event = {}, options = {}) {
  const payload = buildBusinessRefreshPayload(event)
  if (!payload.events.length) return false
  const target = options.target || (typeof window !== 'undefined' ? window : null)
  if (!target || typeof target.dispatchEvent !== 'function') return false
  target.dispatchEvent(new CustomEvent(BUSINESS_REFRESH_EVENT, { detail: payload }))
  return true
}

export function buildBusinessRefreshEventKey(event = {}) {
  const explicitId = String(event.event_id || event.id || '').trim()
  if (explicitId) return explicitId
  return [
    event.conversation_id || '',
    event.message_id || event.source_message_id || '',
    event.sequence ?? '',
    event.event_type || '',
    event.status || event.execution_status || '',
    normalizeBusinessRefreshEvents(event).sort().join(','),
  ].join('|')
}

export function dispatchBusinessRefreshOnce(event = {}, options = {}) {
  const seenKeys = options.seenKeys
  const key = buildBusinessRefreshEventKey(event)
  if (seenKeys?.has?.(key)) return false
  const dispatched = dispatchBusinessRefresh(event, options)
  if (dispatched && seenKeys?.add) seenKeys.add(key)
  return dispatched
}

export function dispatchBusinessRefreshFromReplayPage(page = {}, options = {}) {
  const items = Array.isArray(page?.items)
    ? page.items
    : Array.isArray(page?.events)
      ? page.events
      : []
  let dispatched = 0
  for (const event of items) {
    if (dispatchBusinessRefreshOnce(event, options)) dispatched += 1
  }
  return dispatched
}

export function createWorkbenchRefreshOrchestrator(handlers = {}) {
  const pendingByKey = new Map()

  async function handleBusinessRefresh(payload = {}) {
    const events = Array.isArray(payload.events) ? payload.events : []
    // 本体渐进刷新（建模过程中的 ontology_progress）只刷图谱，不触发全量资源重载；
    // 对话结束的 done 终态仍走下面的全量映射（refreshResources + 其余）。
    if (payload.source?.event_type === 'ontology_progress') {
      const graphHandler = handlers['refreshOntology']
      if (typeof graphHandler === 'function') {
        await graphHandler(payload)
      }
      return ['refreshOntology']
    }
    // 通用中间刷新（business_progress，如 goal_updated）是给 GoalBar 等直接
    // 监听方的信号，不触发工作台资源重载。
    if (payload.source?.event_type === 'business_progress') {
      return []
    }
    const actionNames = []
    const seen = new Set()
    const pushAction = (actionName) => {
      if (!actionName || seen.has(actionName)) return
      seen.add(actionName)
      actionNames.push(actionName)
    }
    for (const eventName of events) {
      // 通用刷新工具（refresh_workbench_view）直接下发动作名；语义事件走上面的映射表。
      if (WORKBENCH_ACTION_NAMES.has(eventName)) {
        pushAction(eventName)
        continue
      }
      for (const actionName of WORKBENCH_REFRESH_ACTIONS[eventName] || []) {
        pushAction(actionName)
      }
    }

    for (const actionName of actionNames) {
      const handler = handlers[actionName]
      if (typeof handler === 'function') {
        await handler(payload)
      }
    }
    return actionNames
  }

  function buildRefreshKey(payload = {}) {
    return [
      payload.project_id ?? '',
      payload.conversation_id || '',
      [...(Array.isArray(payload.events) ? payload.events : [])].sort().join(','),
    ].join('|')
  }

  function scheduleBusinessRefresh(payload = {}, options = {}) {
    const delayMs = Number.isFinite(Number(options.delayMs)) ? Math.max(0, Number(options.delayMs)) : WORKBENCH_REFRESH_DEBOUNCE_MS
    const key = buildRefreshKey(payload)
    if (pendingByKey.has(key)) {
      const pending = pendingByKey.get(key)
      clearTimeout(pending.timer)
      pending.resolve?.([])
    }
    return new Promise((resolve, reject) => {
      const timer = setTimeout(() => {
        pendingByKey.delete(key)
        handleBusinessRefresh(payload).then(resolve).catch(reject)
      }, delayMs)
      pendingByKey.set(key, { timer, resolve })
    })
  }

  function subscribe(target = typeof window !== 'undefined' ? window : null) {
    if (!target || typeof target.addEventListener !== 'function') return () => {}
    const listener = (event) => {
      scheduleBusinessRefresh(event?.detail || {}).catch((error) => {
        console.error('Failed to handle Harness business refresh:', error)
      })
    }
    target.addEventListener(BUSINESS_REFRESH_EVENT, listener)
    return () => {
      target.removeEventListener(BUSINESS_REFRESH_EVENT, listener)
      for (const pending of pendingByKey.values()) {
        clearTimeout(pending.timer)
        pending.resolve?.([])
      }
      pendingByKey.clear()
    }
  }

  return {
    handleBusinessRefresh,
    scheduleBusinessRefresh,
    subscribe,
  }
}

