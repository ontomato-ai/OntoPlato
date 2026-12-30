/**
 * 左栏菜单行的统计徽章数据（用户 2026-09-29；2026-10-19 提速改造）
 *
 * 需求与约束：
 *   - 六行里给「资料库 / 数据来源 / 知识资产 / 问数语义 / 数据同步」显示数量，本体模型显示**最新已发布版本**；
 *   - **切换项目要快**：切到已看过的项目时先用会话内缓存秒显旧值，再后台校准；从没看过的项目也
 *     只发**一次**合并请求（`GET /projects/{id}/menu-counts`），不再并发打 7 个接口
 *     （旧的 4 个知识列表接口不认 limit，本体/知识规模大时会拉完整目录）；
 *   - **不给首屏添堵**：首次进入项目仍是「空闲 + 2s」后才拉；切项目时用户在等数字，改为立即拉；
 *   - **性能/多用户**：合并接口在后端只做 COUNT + 短 TTL 缓存（多用户同项目并发合并成一次计算），
 *     前端按项目缓存结果、请求并发合并；
 *   - **可靠性**：失败不覆盖已显示的数字、不刷新 TTL，并做一次退避重试；新旧后端过渡期自动回退旧接口；
 *   - 口径：每个计数后端口径与对应模块页面一致（资料库=面板同一服务/上限、数据来源=树同一过滤、
 *     知识资产=对象+术语+规则+关系并排除来源已删、问数语义=term/rule/metric）。
 */
import { reactive } from 'vue'
import { readLifecycleRollback } from './ontologyRollbackState.js'
import api from '@/api'
import { PROJECT_DATA_DOMAIN, subscribeProjectDataRefresh } from '@/utils/projectDataRefresh.js'
import {
  isRailCountsFresh,
  mergeRailCounts,
  normalizeMenuCountsPayload,
} from './railCountsModel.js'

const TTL = 5 * 60 * 1000
/** 统计请求失败后的退避重试（只重试一次，避免后端故障时无限轮询）。 */
const RETRY_DELAY_MS = 5000

/** 会影响左栏统计数字的数据域（本体、版本号由壳桥单独更新，不在这里）。 */
const COUNT_DOMAINS = new Set([
  PROJECT_DATA_DOMAIN.RESOURCES,
  PROJECT_DATA_DOMAIN.DATASOURCES,
  PROJECT_DATA_DOMAIN.KNOWLEDGE,
  PROJECT_DATA_DOMAIN.ANALYTICS,
])

export const railCounts = reactive({
  projectId: 0,
  loading: false,
  loadedAt: 0,
  counts: {},
})

/**
 * 会话内按项目缓存统计：切回看过的项目时先秒显，再后台校准。
 * pid -> { counts, loadedAt }
 */
const countsByProject = new Map()

/** 从各种响应形态里取"总数"：优先 total/count，其次数组长度；取不到返回 null（宁可不显示，也不显示错数）。 */
function pickTotal(res) {
  if (!res || typeof res !== 'object') return null
  // 2026-10-19 纠偏：`projects/{id}/resources` 的 `resource_count` **是截断后的条数**（`len(deduped)`），
  // 不是全库总数 —— `limit_per_type: 1` 时它恒为 1，徽章会显示"资料库 1"（项目 268 实际 7 个文件）。
  // 该接口没有真总数，所以资料库这一项恢复按 `limit_per_type: 100` 取列表长度（与资料库面板「共 N 项」同一上限口径）。
  for (const value of [res.total, res.data?.total, res.count, res.data?.count, res.resource_count, res.data?.resource_count]) {
    if (value !== undefined && value !== null && Number.isFinite(Number(value))) return Number(value)
  }
  for (const value of [res.items, res.data?.items, res.resources, res.data?.resources, res.sources, res.data?.sources, res.rows, res.data?.rows]) {
    if (Array.isArray(value)) return value.length
  }
  return null
}

/** 单个计数失败 → null（不影响其它计数）。 */
async function safeCount(loader) {
  try {
    return pickTotal(await loader())
  } catch (error) {
    return null
  }
}

function sumOf(...values) {
  const valid = values.filter((value) => Number.isFinite(value))
  return valid.length ? valid.reduce((total, value) => total + value, 0) : null
}

/**
 * 最新已发布版本号（按项目缓存）。用户 2026-09-29：
 * 切换菜单会让工作台重挂载，latestPublishedVersion 短暂为空 → 徽章闪回「未发布」再刷新。
 * 这里把版本号缓存住，并且 **「未发布」不覆盖已知版本**，徽章就不再回退。
 */
export const railOntologyVersions = reactive({})

export function rememberOntologyVersion(projectId, versionLabel) {
  const pid = Number(projectId || 0)
  const label = String(versionLabel || '').trim()
  if (!pid) return
  if (label && label !== '未发布') {
    railOntologyVersions[pid] = label
    return
  }
  if (!railOntologyVersions[pid] && label) railOntologyVersions[pid] = label
}

/**
 * 当前草稿的「最近一次回退」来源（按项目缓存）。回退只改工作稿、不改已固化版本，
 * 左栏徽章仍是最新已固化版本，因此需要单独一个标识告诉用户「草稿是回退来的、源自哪个版本」。
 * 覆盖式写入（null 也覆盖）：回退被后续发布取代时标识要能消失。
 */
export const railOntologyRollbacks = reactive({})

export function rememberOntologyRollback(projectId, ontologyId, summary) {
  const pid = Number(projectId || 0)
  const rollback = readLifecycleRollback(summary, ontologyId)
  if (pid && rollback !== undefined) railOntologyRollbacks[pid] = rollback
}

/** 当前 URL 里的项目 id（左栏统计只服务当前项目）。 */
function currentRailProjectIdFromUrl() {
  return Number(String(window.location.pathname || '').match(/\/project\/(\d+)/)?.[1] || 0)
}

/** 进行中的拉取：同一项目复用，不同项目等它收尾后再拉，期间收到的新信号用 forceRequested 记下补刷。 */
let railCountsInflight = null
let railCountsAutoRefreshStop = null
let retryTimer = null
let retryProjectId = 0
let retryAttempt = 0

function clearRetryTimer() {
  if (retryTimer) {
    clearTimeout(retryTimer)
    retryTimer = null
  }
  retryProjectId = 0
}

/** 失败后补一次（仅当前项目、最多一次），避免仪表盘永久停在坏状态又不无限请求。 */
function scheduleRetry(projectId) {
  if (retryAttempt >= 1) return
  clearRetryTimer()
  retryProjectId = Number(projectId || 0)
  retryTimer = setTimeout(() => {
    retryTimer = null
    const pid = retryProjectId
    retryProjectId = 0
    if (!pid || currentRailProjectIdFromUrl() !== pid) return
    retryAttempt += 1
    void ensureRailCounts(pid, { force: true })
  }, RETRY_DELAY_MS)
}

function isEndpointMissing(error) {
  const status = Number(error?.response?.status || 0)
  return status === 404 || status === 405
}

async function fetchCompactCounts(pid, { fresh = false } = {}) {
  const response = await api.projects.getMenuCounts(pid, { fresh })
  return normalizeMenuCountsPayload(response)
}

/**
 * 新旧后端过渡期回退：合并统计接口未上线（404/405）时仍用原来的 7 接口口径。
 * 其余错误不回退（避免一次网络抖动打 7 个请求），交给失败保留旧值 + 退避重试。
 */
async function fetchLegacyCounts(pid) {
  const knowledge = api.knowledgeAssets || api.knowledge || {}
  const [library, sources, objects, terms, rules, relations, semantics] = await Promise.all([
    // 不能用 `limit_per_type: 1` + `resource_count` 取总数（那个字段是截断后的条数）。
    // 这里取 100 条上限的列表长度：与「资料库」面板的「共 N 项」同一口径，且只是文件元数据。
    safeCount(() => api.projects.listResources(pid, {
      kind: 'all',
      limit_per_type: 100,
      resource_types: ['file', 'artifact'],
    })),
    // ⚠️ 这个接口**不返回 total**（响应只有 `sources` 数组）⇒ 计数必须靠列表长度，不能压 limit（压了会显示 1）。
    safeCount(() => api.dataAccess.listSources({ project_id: pid, limit: 500 })),
    safeCount(() => knowledge.listObjects?.(pid, { limit: 1 })),
    safeCount(() => knowledge.listTerms?.(pid, { limit: 1 })),
    safeCount(() => knowledge.listRules?.(pid, { limit: 1 })),
    safeCount(() => knowledge.listRelations?.(pid, { limit: 1 })),
    safeCount(() => api.analyticsSemantics.list({ project_id: pid, limit: 1 })),
  ])
  // 四类知识任一失败就整体给 null（保留旧值），不能用"部分和"把 67 变成 46。
  const knowledgeParts = [objects, terms, rules, relations]
  const knowledgeTotal = knowledgeParts.every(value => Number.isFinite(value))
    ? sumOf(...knowledgeParts)
    : null
  return {
    'files.library': library,
    'ontology.data': sources,
    'ontology.knowledge': knowledgeTotal,
    'ontology.analytics': semantics,
    // 数据同步目标数由 data-sync 服务持有（插件 iframe 内），本前端无接口 → 不显示，避免口径造假。
    'data.sync': null,
  }
}

function rememberCounts(pid, counts, loadedAt) {
  countsByProject.set(pid, { counts: { ...counts }, loadedAt })
  // 会话内缓存只用于"切回秒显"，不无限增长：超过 50 个项目时淘汰最旧的。
  if (countsByProject.size > 50) {
    const oldest = [...countsByProject.entries()]
      .sort((a, b) => Number(a[1].loadedAt || 0) - Number(b[1].loadedAt || 0))[0]
    if (oldest) countsByProject.delete(oldest[0])
  }
}

function applyCachedCounts(pid, cached) {
  railCounts.projectId = pid
  railCounts.counts = { ...cached.counts }
  railCounts.loadedAt = cached.loadedAt
}

export async function ensureRailCounts(projectId, { force = false } = {}) {
  const pid = Number(projectId || 0)
  if (!pid) return
  // 换了项目：上一项目失败留下的重试额度作废，新项目仍享有一次退避重试。
  if (retryProjectId && retryProjectId !== pid) {
    clearRetryTimer()
    retryAttempt = 0
  }
  const cached = countsByProject.get(pid) || null
  const cacheFresh = isRailCountsFresh(cached, Date.now(), TTL)
  // 切到已看过的项目：先用会话缓存秒显，避免"空白 → 网络返回才出现"的等待感。
  if (cached && (Number(railCounts.projectId) !== pid || !railCounts.loadedAt)) {
    applyCachedCounts(pid, cached)
  }
  if (!force && cacheFresh) return
  if (railCountsInflight) {
    if (railCountsInflight.projectId === pid) {
      // 同一项目正在拉：把「必须补一次」记在请求上，拉完后补发，不丢 AI/上传信号。
      if (force) railCountsInflight.forceRequested = true
      return railCountsInflight.promise
    }
    // 项目已切走：等旧请求收尾再拉新项目，避免并发把两个项目的结果写混。
    try {
      await railCountsInflight.promise
    } catch (error) {
      /* 旧项目失败不影响新项目 */
    }
    return ensureRailCounts(pid, { force })
  }
  if (!cached) {
    // 没有缓存才清空（有缓存时保留旧值，避免切项目瞬间空白/闪烁）。
    // 用户 2026-09-29：切项目不能先显示上一个项目的数字，所以按 pid 隔离显示（shellMenuCount 也会校验 pid）。
    if (Number(railCounts.projectId) !== pid) {
      railCounts.counts = {}
      railCounts.loadedAt = 0
    }
    railCounts.projectId = pid
  }
  railCounts.loading = true
  const entry = { projectId: pid, forceRequested: false, promise: null }
  entry.promise = (async () => {
    try {
      let nextCounts = null
      try {
        nextCounts = await fetchCompactCounts(pid, { fresh: force })
      } catch (error) {
        if (!isEndpointMissing(error)) throw error
        // 旧后端：回退到原接口口径（并保持同样的失败处理）。
        nextCounts = await fetchLegacyCounts(pid)
      }
      if (!nextCounts) throw new Error('项目统计响应格式异常')
      // 请求期间项目被切走：结果作废，不能把上一个项目的数字记到新项目上。
      if (Number(railCounts.projectId) !== pid) return
      const previous = cached?.counts || railCounts.counts || {}
      const merged = mergeRailCounts(previous, nextCounts)
      railCounts.counts = merged
      railCounts.loadedAt = Date.now()
      rememberCounts(pid, merged, railCounts.loadedAt)
      retryAttempt = 0
      clearRetryTimer()
    } catch (error) {
      // 失败保留旧值、不更新 loadedAt（避免"5 分钟内不再重试"），并安排一次退避重试。
      scheduleRetry(pid)
    } finally {
      if (railCountsInflight === entry) {
        railCountsInflight = null
        railCounts.loading = false
      }
    }
  })()
  railCountsInflight = entry
  await entry.promise
  // 拉取期间又收到变更信号（AI 写完 / 上传完）：补一次，保证最终一致。
  if (entry.forceRequested) {
    void ensureRailCounts(pid, { force: true })
  }
}

/**
 * 左栏统计的自动刷新（用户 2026-10-19）：
 *   - 订阅项目数据刷新中枢：AI 执行完 / 用户上传 / AI 生成 / 跨面板变更后，只刷新统计数字；
 *   - 中枢已做防抖 + 最小间隔（约 6s）+ 页面隐藏暂停，这里不再叠加定时器；
 *   - 回到前台且统计过期时兜底补一次（隐藏期间 AI 可能已经跑完）。
 * 返回停止函数（ProjectLayout 卸载时调用）。
 */
export function startRailCountsAutoRefresh() {
  if (railCountsAutoRefreshStop) return railCountsAutoRefreshStop
  const unsubscribe = subscribeProjectDataRefresh((detail = {}) => {
    const pid = Number(detail.project_id || 0)
    const currentPid = currentRailProjectIdFromUrl()
    if (!pid || !currentPid || pid !== currentPid) return
    const domains = Array.isArray(detail.domains) ? detail.domains : []
    if (!domains.some(domain => COUNT_DOMAINS.has(domain))) return
    void ensureRailCounts(pid, { force: true })
  })
  const onVisibilityChange = () => {
    if (document.visibilityState === 'hidden') return
    const pid = currentRailProjectIdFromUrl()
    if (!pid) return
    const cached = countsByProject.get(pid)
    const stale = !cached || !isRailCountsFresh(cached, Date.now(), TTL)
    if (stale) void ensureRailCounts(pid, { force: true })
  }
  document.addEventListener('visibilitychange', onVisibilityChange)
  railCountsAutoRefreshStop = () => {
    unsubscribe()
    document.removeEventListener('visibilitychange', onVisibilityChange)
    clearRetryTimer()
    railCountsAutoRefreshStop = null
  }
  return railCountsAutoRefreshStop
}
