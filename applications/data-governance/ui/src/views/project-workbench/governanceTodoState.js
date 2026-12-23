import { ref } from 'vue'
import api from '@/api'
import { governanceTodosLoadedFor as governanceTodosLoadedForSummary } from './governanceTodoIdentity.js'
import { t } from '@/i18n'
import { createWorkbenchCheckLoader } from './workbenchCheckLoader.js'


// 项目级「数据质量」徽标计数（独立于本体模型：没有本体时也能展示质量问题数）
export const qualityFindingBadgeCount = ref(0)
// 项目级「按数据来源未处理质量问题计数」（数据质量中心左侧列表 / 数据来源树徽标同源），
// 键为数据来源 id，值 { open, blocking }。独立于本体模型：未建模项目也能展示。
export const qualityFindingCountsByDatasource = ref({})

/**
 * 项目级「本体治理待办」共享状态：
 * - 工作台（待办中心 + 徽标刷新）与项目顶部栏（项目产物图标旁的入口徽标）共用同一份数据；
 * - 按「项目:本体」做内存缓存与并发合并，避免重复跑重聚合接口；
 * - 顶层导航徽标只读 summary.count / blockingCount。
 */
export const governanceTodoSummary = ref({
  count: 0,
  blockingCount: 0,
  ignoredCount: 0,
  items: [],
  publishSteps: [],
  counts: {},
  qualityFindingItems: [],
  stats: null,
  loading: false,
  // 是否至少成功加载过一次：供「需要关注的维度」区分「未加载」与「已加载但 0 待办」，
  // 避免待办中心 0 待办时建模报告又退回旧的启发式口径各报各的待办。
  loaded: false,
  error: '',
  // 这份数据属于哪个「项目:本体」。共享 ref 会跨项目复用，没有身份就无法判断
  // `stats.can_publish` 到底是谁的——真机事故：从可发布项目切到满是阻断的项目时，
  // 新项目请求还没回来，旧项目的 stats 让「首个正式版本」弹框被误弹。
  projectId: 0,
  ontologyId: 0,
})

function emptyGovernanceTodoSummary({
  projectId = 0,
  ontologyId = 0,
  loading = false,
  error = '',
} = {}) {
  return {
    count: 0,
    blockingCount: 0,
    ignoredCount: 0,
    items: [],
    publishSteps: [],
    counts: {},
    qualityFindingItems: [],
    stats: null,
    loading,
    loaded: false,
    error,
    projectId: Number(projectId || 0),
    ontologyId: Number(ontologyId || 0),
  }
}

/**
 * 「当前项目 + 当前本体」的治理待办是否已经加载完成（共享 ref 的便利包装）。
 * 判据实体在 governanceTodoIdentity.js（纯函数，必传 summary，可单测）。
 */
export function governanceTodosLoadedFor(
  projectId,
  ontologyId,
  summary = governanceTodoSummary.value,
) {
  return governanceTodosLoadedForSummary(projectId, ontologyId, summary)
}

const checkLoader = createWorkbenchCheckLoader({
  fetchChecks: (pid, oid, { details }) => api.ontology.getWorkbenchChecks(oid, pid, { details }),
  startCheck: (pid, oid, acknowledged) => api.ontology.startWorkbenchCheck(oid, pid, acknowledged),
  applyResult: (data, pid, ontology) => {
    const todos = data.governance || {}
    const checkState = data.check_state || {}
    governanceTodoSummary.value = {
      ...emptyGovernanceTodoSummary({ projectId: pid, ontologyId: ontology }),
      count: Number(todos.count || 0),
      blockingCount: Number(todos.blocking_count || 0),
      ignoredCount: Number(todos.ignored_count || 0),
      items: todos.items || [],
      publishSteps: todos.publish_steps || [],
      counts: todos.counts || {},
      qualityFindingItems: todos.quality_finding_items || [],
      stats: todos.stats || null,
      quality: data.quality || null,
      lifecycle: data.lifecycle || null,
      checkState,
      loaded: checkState.status === 'current',
      loading: checkState.status === 'refreshing',
      error: checkState.error || '',
    }
    if (todos.counts?.quality_finding != null) qualityFindingBadgeCount.value = Number(todos.counts.quality_finding)
    const dsMap = {}
    for (const item of todos.quality_finding_items || []) {
      const dsId = Number(item.locator?.datasource_id || 0)
      if (item.kind !== 'quality_finding' || !dsId || item.ignored) continue
      if (!dsMap[dsId]) dsMap[dsId] = { open: 0, blocking: 0 }
      dsMap[dsId].open += 1
      if (item.blocking) dsMap[dsId].blocking += 1
    }
    if (Array.isArray(todos.quality_finding_items)) qualityFindingCountsByDatasource.value = dsMap
  },
  onError: (error, pid, ontology) => {
    if (Number(governanceTodoSummary.value.projectId) !== pid
      || Number(governanceTodoSummary.value.ontologyId) !== ontology) return
    const detail = error?.response?.data?.detail
    if (detail?.code === 'workbench_check_active_ai') {
      publishCheckActivity.value = { projectId: pid, active: true }
    }
    governanceTodoSummary.value = {
      ...governanceTodoSummary.value, loading: false, loaded: false,
      stats: governanceTodoSummary.value.stats ? { ...governanceTodoSummary.value.stats, can_publish: false } : null,
      error: error?.message || t('本体治理待办加载失败'),
    }
  },
})

export async function loadGovernanceTodos(projectId, ontologyId, options = {}) {
  const pid = Number(projectId || 0)
  const ontology = Number(ontologyId || 0)
  if (!pid || !ontology) {
    checkLoader.clear()
    governanceTodoSummary.value = emptyGovernanceTodoSummary({
      projectId: pid,
      ontologyId: ontology,
      error: t('当前项目还没有可用本体。'),
    })
    // 即使无本体，也刷新项目级质量计数：数据质量中心左侧列表仍需要按数据来源展示「N 问题」
    void refreshQualityFindingBadge(pid)
    return
  }
  const current = governanceTodoSummary.value || {}
  const sameIdentity = Number(current.projectId || 0) === pid
    && Number(current.ontologyId || 0) === ontology
  // 换项目/本体时先清空旧数据：不能把上一个项目的 stats/计数当成本项目的
  governanceTodoSummary.value = sameIdentity
    ? { ...current, loading: true, loaded: false, error: '',
      stats: current.stats ? { ...current.stats, can_publish: false } : null }
    : emptyGovernanceTodoSummary({ projectId: pid, ontologyId: ontology, loading: true })
  return checkLoader.load(pid, ontology, { force: Boolean(options.force), details: Boolean(options.details), manual: options.manual === true, acknowledgeActiveAi: options.acknowledgeActiveAi === true })
}

// 入口只读取当前项目的会话活动，不请求发布检查。
export const publishCheckActivity = ref({ projectId: 0, active: null })

// 实际点击以项目级意图送给工作台，链接仅负责打开历史检查结果。
export const manualCheckOpenRequest = ref(null)
export function requestManualCheckOnOpen(projectId) {
  manualCheckOpenRequest.value = { projectId: Number(projectId) }
}
export function consumeManualCheckOnOpen(projectId) {
  if (manualCheckOpenRequest.value?.projectId !== Number(projectId)) return false
  manualCheckOpenRequest.value = null
  return true
}

// 点击意图独立于 URL 同步，工作台挂载后仍可消费。
export const changeTodoOpenRequest = ref(null)
export function requestChangeTodosOnOpen(projectId) {
  changeTodoOpenRequest.value = { projectId: Number(projectId) }
}
export function consumeChangeTodosOnOpen(projectId) {
  if (changeTodoOpenRequest.value?.projectId !== Number(projectId)) return false
  changeTodoOpenRequest.value = null
  return true
}

export async function refreshPublishCheckActivity(projectId) {
  const pid = Number(projectId || 0)
  if (!pid) return
  if (publishCheckActivity.value.projectId !== pid) {
    publishCheckActivity.value = { projectId: pid, active: null }
  }
  const scope = publishCheckActivity.value
  try {
    const response = await api.ontology.getWorkbenchCheckActivity(pid)
    if (publishCheckActivity.value === scope) scope.active = Boolean((response?.data || response)?.active_ai)
  } catch {
    if (publishCheckActivity.value === scope) scope.active = null
  }
}

/**
 * 刷新项目级「数据质量」徽标计数：读取未处理质量问题数（open/investigating），
 * 与本体质检待办的 counts.quality_finding 同口径，但不依赖本体模型。
 */
export async function refreshQualityFindingBadge(projectId) {
  const pid = Number(projectId || 0)
  if (!pid) {
    qualityFindingBadgeCount.value = 0
    qualityFindingCountsByDatasource.value = {}
    return
  }
  try {
    const response = await api.quality.findingsSummary(pid)
    const data = response?.data || response || {}
    qualityFindingBadgeCount.value = Number(data.open_count || 0)
    const byDatasource = data.by_datasource || {}
    const next = {}
    for (const [datasourceId, counts] of Object.entries(byDatasource)) {
      next[Number(datasourceId)] = {
        open: Number(counts?.open_count || 0),
        blocking: Number(counts?.blocking_count || 0),
      }
    }
    qualityFindingCountsByDatasource.value = next
  } catch (error) {
    // 静默失败：徽标不阻断导航，工作台内仍会给出可见错误
  }
}
