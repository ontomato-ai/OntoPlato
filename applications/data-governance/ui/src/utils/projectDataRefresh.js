/**
 * 项目数据刷新中枢（用户 2026-10-19）
 *
 * 背景：
 *   左栏菜单统计数字（资料库 / 数据来源 / 知识资产 / 问数语义）只有「进入页面 + 路由变化 + 5 分钟 TTL」，
 *   AI 执行完、用户上传完、AI 生成完都不会更新；同时工作台一次 AI 事件会**全量重载**所有资源树，
 *   既慢又没针对性。这里把「哪块项目数据变脏了」收敛成一个中枢：
 *     - 输入：① Harness 工具声明的业务刷新事件（`harness:business-refresh`）；
 *             ② 前端成功写请求（上传 / 增删改）—— 由 request 拦截器统一上报；
 *             ③ 跨面板显式标记（如资料库上传后通知工作台）。
 *     - 处理：按项目合并脏域，防抖 + 最小间隔 + 最长等待，页面隐藏时暂停、可见后补发。
 *     - 输出：一次聚合的 `datagov:project-data-refresh` 事件（含 project_id / domains / origins）。
 *     - 订阅方：左栏统计、工作台资源树、资料库面板等各自只刷新自己受影响的域。
 *
 * 约束（用户拍板）：
 *   - 不做「切会话 / 任何操作都整页刷新」；只刷新真的变了的域；
 *   - 不做过频刷新：同一批变更合并成一次，两次真实刷新至少间隔 MIN_INTERVAL_MS；
 *   - 失败/隐藏不打断：页面不可见时只记脏、不请求，回到可见再补。
 */

/** 项目数据域（订阅方按域判断要不要刷新）。 */
export const PROJECT_DATA_DOMAIN = Object.freeze({
  /** 资料库（文件 / 产物列表） */
  RESOURCES: 'resources',
  /** 数据来源树 */
  DATASOURCES: 'datasources',
  /** 本体（树 / 图谱 / 版本） */
  ONTOLOGY: 'ontology',
  /** 知识资产（素材 / 业务流程 / 业务问题） */
  KNOWLEDGE: 'knowledge',
  /** 问数语义列表 */
  ANALYTICS: 'analytics',
})

/** 聚合后的刷新信号（window CustomEvent）。 */
export const PROJECT_DATA_REFRESH_EVENT = 'datagov:project-data-refresh'

/** AI 业务刷新事件 → 受影响的数据域。未登记的事件由调用方保守回退全量刷新。 */
export const BUSINESS_EVENT_DOMAINS = {
  // 本体 / 映射 / 质量：树与列表不直接变化，由工作台既有的 refreshOntology / refreshCoverage / refreshQuality 动作处理
  refresh_ontology: [],
  ontology_model_updated: [],
  ontology_modeling_draft_updated: [],
  ontology_governance_todo_refreshed: [],
  mapping_rules_updated: [],
  mapping_rule_canvas_updated: [],
  refresh_mapping: [],
  refresh_release_candidates: [],
  data_access_quality_refreshed: [],
  refresh_skills: [],
  goal_updated: [],
  stage_updated: [],
  // 本体建模范围：数据来源树需要重排（建模范围影响可见的表/字段）
  ontology_modeling_scope_updated: [PROJECT_DATA_DOMAIN.DATASOURCES],
  // 业务问题 / 知识引用 / 知识资产
  business_questions_updated: [PROJECT_DATA_DOMAIN.KNOWLEDGE],
  question_references_updated: [PROJECT_DATA_DOMAIN.KNOWLEDGE],
  question_validation_updated: [PROJECT_DATA_DOMAIN.KNOWLEDGE],
  knowledge_references_updated: [PROJECT_DATA_DOMAIN.KNOWLEDGE],
  knowledge_assets_updated: [PROJECT_DATA_DOMAIN.KNOWLEDGE],
  knowledge_extraction_updated: [PROJECT_DATA_DOMAIN.KNOWLEDGE],
  knowledge_flow_updated: [PROJECT_DATA_DOMAIN.KNOWLEDGE],
  industry_knowledge_updated: [PROJECT_DATA_DOMAIN.KNOWLEDGE],
  project_knowledge_indexed: [PROJECT_DATA_DOMAIN.KNOWLEDGE],
  // 问数语义
  analytics_semantics_updated: [PROJECT_DATA_DOMAIN.ANALYTICS],
  analytics_semantics_published: [PROJECT_DATA_DOMAIN.ANALYTICS],
  // 数据接入 / 源结构
  data_access_refreshed: [PROJECT_DATA_DOMAIN.DATASOURCES],
  refresh_data_access: [PROJECT_DATA_DOMAIN.DATASOURCES],
  source_data_updated: [PROJECT_DATA_DOMAIN.DATASOURCES],
  source_relationship_facts_updated: [PROJECT_DATA_DOMAIN.DATASOURCES],
  api_source_onboarding_updated: [PROJECT_DATA_DOMAIN.DATASOURCES],
  data_source_registered: [PROJECT_DATA_DOMAIN.DATASOURCES],
  data_source_schema_recognized: [PROJECT_DATA_DOMAIN.DATASOURCES],
  sync_pipeline_updated: [],
  // 资料库产物
  project_resources_updated: [PROJECT_DATA_DOMAIN.RESOURCES],
  // 工作台通用刷新工具（refresh_workbench_view）直接下发的动作名
  refreshResources: [
    PROJECT_DATA_DOMAIN.RESOURCES,
    PROJECT_DATA_DOMAIN.DATASOURCES,
    PROJECT_DATA_DOMAIN.KNOWLEDGE,
    PROJECT_DATA_DOMAIN.ANALYTICS,
  ],
  refreshOntology: [PROJECT_DATA_DOMAIN.ONTOLOGY],
  refreshQuality: [],
  refreshCoverage: [],
  refreshQuestions: [PROJECT_DATA_DOMAIN.KNOWLEDGE],
  refreshGovernance: [],
  refreshSync: [],
}

/** 有对应页面/列表的数据域（用于「未知事件」的保守刷新）。 */
const ALL_COUNTED_DOMAINS = [
  PROJECT_DATA_DOMAIN.RESOURCES,
  PROJECT_DATA_DOMAIN.DATASOURCES,
  PROJECT_DATA_DOMAIN.KNOWLEDGE,
  PROJECT_DATA_DOMAIN.ANALYTICS,
]

/** 防抖窗口：AI 一轮会连发多个工具事件 / 上传会连发多个写请求，先攒一会儿再刷。 */
const DEBOUNCE_MS = 1000
/** 两次真实刷新之间的最小间隔（性能护栏：避免刷得太频繁）。 */
const MIN_INTERVAL_MS = 6000
/** 连续有事件时最长攒多久必须刷一次（可靠性护栏：避免一直被防抖推迟）。 */
const MAX_WAIT_MS = 20000
/** 页面重新可见后的补刷延迟（让一帧渲染先走完）。 */
const VISIBLE_RESUME_MS = 200

function nowMs() {
  return Date.now()
}

function pageHidden() {
  return typeof document !== 'undefined' && document.visibilityState === 'hidden'
}

function normalizeDomains(domains = []) {
  const allowed = new Set(Object.values(PROJECT_DATA_DOMAIN))
  const result = []
  for (const raw of Array.isArray(domains) ? domains : [domains]) {
    const value = String(raw || '').trim()
    if (!value || !allowed.has(value) || result.includes(value)) continue
    result.push(value)
  }
  return result
}

/**
 * 单个项目的刷新截止时间（纯函数，便于单测）：
 *   - 尾随防抖：最后一次变更后 DEBOUNCE_MS 再刷；
 *   - 最小间隔：不早于上一次真实刷新后 MIN_INTERVAL_MS；
 *   - 最长等待：从第一次变更起最多 MAX_WAIT_MS 必须刷一次。
 */
export function resolveProjectDataFlushDeadline({
  now = nowMs(),
  firstQueuedAt = 0,
  lastMarkedAt = 0,
  lastFlushedAt = 0,
  debounceMs = DEBOUNCE_MS,
  minIntervalMs = MIN_INTERVAL_MS,
  maxWaitMs = MAX_WAIT_MS,
} = {}) {
  const latest = Number(now) || 0
  const desired = Math.min(
    (Number(lastMarkedAt) || latest) + Math.max(0, Number(debounceMs) || 0),
    (Number(firstQueuedAt) || latest) + Math.max(0, Number(maxWaitMs) || 0),
  )
  const earliestAllowed = Number(lastFlushedAt) > 0
    ? Number(lastFlushedAt) + Math.max(0, Number(minIntervalMs) || 0)
    : 0
  return Math.max(desired, earliestAllowed, latest)
}

/**
 * 业务刷新事件 → 受影响的数据域（纯函数）。
 * 未登记的事件返回在 `unknown` 里：调用方应保守处理（统计侧全刷、工作台回退全量）。
 */
export function resolveProjectDataBusinessDomains(events = []) {
  const domains = new Set()
  const unknown = []
  for (const raw of Array.isArray(events) ? events : []) {
    const name = String(raw || '').trim()
    if (!name) continue
    const mapped = BUSINESS_EVENT_DOMAINS[name]
    if (!mapped) {
      unknown.push(name)
      continue
    }
    for (const domain of mapped) domains.add(domain)
  }
  // 未登记事件：不知道影响了什么，就按「可能影响全部列表」保守处理（只影响统计刷新，不触发表单/图谱）。
  if (unknown.length) {
    for (const domain of ALL_COUNTED_DOMAINS) domains.add(domain)
  }
  return { domains: [...domains], unknown }
}

/**
 * 「POST 但只读」的端点：查询 / 预览 / 校验 / 试连 / 估算。
 * 它们带 POST 语义却不产生新资源，不能算脏（否则每搜一次知识、每试连一次连接都会刷一遍统计）。
 */
const NON_MUTATING_POST_PATTERN = /\/(search|validate|preview|estimate|dry-run|test-connection)([-/]|$)/
/** 「POST 只是启动异步任务」的端点：完成时会有 AI 事件，启动时不算脏（否则每次提取/生成都多刷一轮统计）。 */
const TASK_START_POST_PATTERN = /\/v1\/knowledge\/(extraction-jobs|questions\/generate)(\/|$)/

/** 写请求 URL → 受影响的数据域（纯函数）。非写方法一律返回空。 */
export function resolveProjectDataMutationDomains(method = '', url = '') {
  const verb = String(method || '').trim().toLowerCase()
  if (!['post', 'put', 'patch', 'delete'].includes(verb)) return []
  const path = String(url || '').split('?')[0]
  if (!path) return []
  if (NON_MUTATING_POST_PATTERN.test(path)) return []
  if (verb === 'post' && /\/(?:modeling-scope\/impact|identity-impact|relationship-edit-preview|manual-canvas-preview)$/.test(path)) return []
  if (verb === 'post' && TASK_START_POST_PATTERN.test(path)) return []
  const { RESOURCES, DATASOURCES, ONTOLOGY, KNOWLEDGE, ANALYTICS } = PROJECT_DATA_DOMAIN
  // 会话附件上传会写入 files 表（资料库计数会变），单独识别
  if (/\/v1\/ai\/conversations\/[^/]+\/attachments\//.test(path)) return [RESOURCES]
  // 文件上传 / 分片合并：资料库 + 数据来源 + 知识资产的「文档资料」都可能新增
  if (/\/v1\/files\/(upload|chunked\/merge)/.test(path)) return [RESOURCES, DATASOURCES, KNOWLEDGE]
  // 分片传输过程（init / chunk）不算完成：否则大文件上传期间会按片触发统计刷新。
  if (/\/v1\/files\/chunked\//.test(path)) return []
  // 文件删除：只影响资料库
  if (/^\/v1\/files(\/|$)/.test(path)) return [RESOURCES]
  // 数据接入（含上传文件型数据来源、结构识别、增删改）：数据来源树 + 资料库（删除会联动清文件）
  if (/\/v1\/data-access(\/|$)/.test(path)) return [DATASOURCES, RESOURCES]
  if (/\/v1\/knowledge(\/|$)/.test(path)) return [KNOWLEDGE]
  if (/\/v1\/analytics-semantics(\/|$)/.test(path)) return [ANALYTICS]
  if (/\/v1\/ontology(\/|$)/.test(path)) return [ONTOLOGY]
  return []
}

/** 把 axios 配置（含请求拦截器写入的 projectId）转成脏域标记；非写请求/无项目返回 false。 */
export function markProjectDataDirtyFromRequest(config = {}) {
  const domains = resolveProjectDataMutationDomains(config.method, config.url)
  if (!domains.length) return false
  const projectId = Number(config.projectId || 0)
  if (!projectId) return false
  return markProjectDataDirty(projectId, domains, {
    origin: 'api',
    reason: `${String(config.method || '').toUpperCase()} ${String(config.url || '').split('?')[0]}`,
  })
}

// ---- 聚合调度（按项目攒脏域，合并成一次刷新信号） ----

/** projectId -> { domains:Set, origins:Set, events:Set, firstQueuedAt, lastMarkedAt } */
const dirtyByProject = new Map()
let flushTimer = null
let lastFlushedAt = 0
let bridgeStarted = false
let visibilityListener = null

function clearFlushTimer() {
  if (flushTimer) {
    clearTimeout(flushTimer)
    flushTimer = null
  }
}

function scheduleFlush() {
  clearFlushTimer()
  if (!dirtyByProject.size) return
  // 页面不可见只记脏、不发请求；等 visibilitychange 再补。
  if (pageHidden()) return
  const now = nowMs()
  let earliest = Infinity
  for (const entry of dirtyByProject.values()) {
    const deadline = resolveProjectDataFlushDeadline({
      now,
      firstQueuedAt: entry.firstQueuedAt,
      lastMarkedAt: entry.lastMarkedAt,
      lastFlushedAt,
    })
    if (deadline < earliest) earliest = deadline
  }
  if (!Number.isFinite(earliest)) return
  flushTimer = setTimeout(flushDirty, Math.max(0, earliest - now))
}

function flushDirty() {
  flushTimer = null
  if (!dirtyByProject.size || pageHidden()) return
  const now = nowMs()
  const batches = []
  for (const [projectId, entry] of dirtyByProject) {
    const deadline = resolveProjectDataFlushDeadline({
      now,
      firstQueuedAt: entry.firstQueuedAt,
      lastMarkedAt: entry.lastMarkedAt,
      lastFlushedAt,
    })
    if (deadline <= now) batches.push([projectId, entry])
  }
  if (!batches.length) {
    scheduleFlush()
    return
  }
  for (const [projectId] of batches) dirtyByProject.delete(projectId)
  lastFlushedAt = now
  try {
    for (const [projectId, entry] of batches) {
      dispatchRefresh(projectId, entry)
    }
  } finally {
    // 某个订阅者同步抛错也不能让中枢停摆：继续为剩余脏项目安排下一次刷新。
    scheduleFlush()
  }
}

function dispatchRefresh(projectId, entry) {
  if (typeof window === 'undefined' || typeof window.dispatchEvent !== 'function') return
  const origins = [...entry.origins]
  const detail = {
    project_id: Number(projectId || 0),
    domains: [...entry.domains],
    origins,
    origin: origins.length === 1 ? origins[0] : 'mixed',
    events: [...entry.events],
    reason: entry.reason || '',
  }
  try {
    window.dispatchEvent(new CustomEvent(PROJECT_DATA_REFRESH_EVENT, { detail }))
  } catch (error) {
    console.error('Failed to dispatch project data refresh:', error)
  }
}

/**
 * 标记项目数据变脏。同项目同域会合并；不同项目各自排队，互不影响。
 * @returns {boolean} 是否真的记录了脏域
 */
export function markProjectDataDirty(projectId, domains = [], options = {}) {
  const pid = Number(projectId || 0)
  if (!pid || typeof window === 'undefined') return false
  const normalized = normalizeDomains(domains)
  if (!normalized.length) return false
  const now = nowMs()
  const origin = String(options.origin || 'manual').trim() || 'manual'
  const events = (Array.isArray(options.events) ? options.events : [])
    .map(name => String(name || '').trim())
    .filter(Boolean)
  let entry = dirtyByProject.get(pid)
  if (!entry) {
    entry = {
      domains: new Set(),
      origins: new Set(),
      events: new Set(),
      firstQueuedAt: now,
      lastMarkedAt: now,
      reason: '',
    }
    dirtyByProject.set(pid, entry)
  }
  for (const domain of normalized) entry.domains.add(domain)
  entry.origins.add(origin)
  for (const name of events) entry.events.add(name)
  entry.lastMarkedAt = now
  entry.reason = String(options.reason || entry.reason || '')
  scheduleFlush()
  return true
}

/** 订阅聚合后的刷新信号；返回取消订阅函数。 */
export function subscribeProjectDataRefresh(handler) {
  if (typeof window === 'undefined' || typeof handler !== 'function') return () => {}
  const listener = (event) => {
    try {
      handler(event?.detail || {})
    } catch (error) {
      console.error('Failed to handle project data refresh:', error)
    }
  }
  window.addEventListener(PROJECT_DATA_REFRESH_EVENT, listener)
  return () => window.removeEventListener(PROJECT_DATA_REFRESH_EVENT, listener)
}

function handleVisibilityChange() {
  // 隐藏期间只记脏；回到可见立即补一次（不用等满防抖）。
  if (pageHidden()) {
    clearFlushTimer()
    return
  }
  if (!dirtyByProject.size) return
  clearFlushTimer()
  flushTimer = setTimeout(() => {
    // 回到可见：允许立刻刷（不受上次刷新间隔限制，因为隐藏期间本来就没请求）
    lastFlushedAt = 0
    flushDirty()
  }, VISIBLE_RESUME_MS)
}

/**
 * 启动「AI 业务刷新事件 → 项目数据脏域」桥接，并挂上页面可见性恢复。
 * 只处理终态（done）事件：建模过程中的 ontology_progress / business_progress 属于画布渐进刷新，
 * 不进入统计与列表刷新，避免一轮建模里刷几十次。
 *
 * @param {object} options
 * @param {Function} [options.resolveProjectId] 事件里没带 project_id 时用它兜底（壳层传"当前项目"）。
 */
export function startProjectDataRefreshBridge({ resolveProjectId } = {}) {
  if (bridgeStarted || typeof window === 'undefined') return () => {}
  bridgeStarted = true
  const fallbackProjectId = () => {
    if (typeof resolveProjectId !== 'function') return 0
    try {
      return Number(resolveProjectId() || 0)
    } catch (error) {
      return 0
    }
  }
  const onBusinessRefresh = (event) => {
    const detail = event?.detail || {}
    const source = detail.source || {}
    const eventType = String(source.event_type || '').trim()
    if (eventType && eventType !== 'done') return
    const events = Array.isArray(detail.events) ? detail.events : []
    if (!events.length) return
    const projectId = Number(
      detail.project_id
      || source.project_id
      || source.execution_context?.project_id
      || 0,
    ) || fallbackProjectId()
    if (!projectId) return
    const { domains } = resolveProjectDataBusinessDomains(events)
    if (!domains.length) return
    markProjectDataDirty(projectId, domains, {
      origin: 'ai',
      reason: `business-refresh:${events.slice(0, 4).join(',')}`,
      events,
    })
  }
  window.addEventListener('harness:business-refresh', onBusinessRefresh)
  if (typeof document !== 'undefined' && !visibilityListener) {
    visibilityListener = handleVisibilityChange
    document.addEventListener('visibilitychange', visibilityListener)
  }
  return () => {
    bridgeStarted = false
    window.removeEventListener('harness:business-refresh', onBusinessRefresh)
    if (visibilityListener) {
      document.removeEventListener('visibilitychange', visibilityListener)
      visibilityListener = null
    }
    clearFlushTimer()
    dirtyByProject.clear()
  }
}

/** 单测/调试用：清空所有待刷新状态。 */
export function resetProjectDataRefresh({ lastFlushed = 0 } = {}) {
  clearFlushTimer()
  dirtyByProject.clear()
  lastFlushedAt = Number(lastFlushed) || 0
}
