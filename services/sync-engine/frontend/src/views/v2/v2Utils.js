/**
 * V2 数据同步页面的纯函数工具。
 *
 * 只做展示口径归一，不改变后端契约；所有业务判断仍以后端返回为准。
 */
import { formatAppDateTime } from '@/utils/time.js'
export { runCounts } from '../../utils/syncRunAccounting.js'
import { runCounts } from '../../utils/syncRunAccounting.js'

export function unwrap(res) {
  if (res && typeof res === 'object' && Object.prototype.hasOwnProperty.call(res, 'data')) {
    return res.data ?? res
  }
  return res
}

export const RUN_STATUS_META = {
  pending: { label: '等待中', color: 'default' },
  running: { label: '运行中', color: 'processing' },
  completed: { label: '成功', color: 'success' },
  failed: { label: '失败', color: 'error' },
  partially_completed: { label: '部分完成', color: 'warning' },
  cancelled: { label: '已取消', color: 'default' },
  interrupted: { label: '已中断', color: 'warning' },
  queued: { label: '排队中', color: 'default' },
  skipped: { label: '已跳过', color: 'default' },
}

export const STEP_LABELS = {
  namespace: '命名空间',
  ontology: '本体结构',
  data: '对象/关系数据',
  jsonrule: 'ontomap',
  term: '业务术语',
  knowledge: '业务知识',
}

export const TARGET_TYPE_META = {
  m3: { label: 'ONN / M3 图谱', chip: '图谱', group: 'graph', tone: 'purple' },
  onn: { label: 'ONN / M3 图谱', chip: '图谱', group: 'graph', tone: 'purple' },
  smart_qa: { label: '问数系统（SmartQA）', chip: '问数', group: 'semantic', tone: 'blue' },
  smartqa: { label: '问数系统（SmartQA）', chip: '问数', group: 'semantic', tone: 'blue' },
  postgresql: { label: 'PostgreSQL', chip: '数据库', group: 'database', tone: 'geekblue' },
  mysql: { label: 'MySQL', chip: '数据库', group: 'database', tone: 'geekblue' },
  dm: { label: '达梦 DM', chip: '数据库', group: 'database', tone: 'geekblue' },
  mql: { label: 'MQL 文件导出', chip: '文件', group: 'file', tone: 'default' },
}

export function targetTypeKey(target = {}) {
  return String(target.target_type || target.targetType || '').trim().toLowerCase()
}

export function isGraphTarget(target = {}) {
  return ['m3', 'onn'].includes(targetTypeKey(target))
}

export function isSemanticTarget(target = {}) {
  return ['smart_qa', 'smartqa'].includes(targetTypeKey(target))
}

export function isDatabaseTarget(target = {}) {
  const type = targetTypeKey(target)
  if (isGraphTarget(target) || isSemanticTarget(target)) return false
  const category = String(target.config?.category || '').trim().toLowerCase()
  return ['postgresql', 'mysql', 'dm'].includes(type) || category === 'database'
}

export function isDataTarget(target = {}) {
  return !isSemanticTarget(target) && targetTypeKey(target) !== 'mql'
}

export function targetMeta(target = {}) {
  const type = targetTypeKey(target)
  return TARGET_TYPE_META[type] || {
    label: target.display_name || target.target_label || type || '目标系统',
    chip: '扩展',
    group: 'plugin',
    tone: 'default',
  }
}

export function targetStatus(target = {}) {
  if (target.is_active === false) return { label: '已停用', color: 'default' }
  const status = String(target.last_test_status || 'unknown').toLowerCase()
  if (status === 'success') return { label: '就绪', color: 'success' }
  if (status === 'failed') return { label: '连接失败', color: 'error' }
  return { label: '未测试', color: 'default' }
}

export function isDefaultTarget(target = {}) {
  return Boolean(
    target.config?.platform_default
    || String(target.config?.default_source || '') === 'system'
    || String(target.target_key || '').startsWith('default_')
  )
}

export function formatTime(value) {
  if (!value) return '-'
  return formatAppDateTime(value)
}

export function runStatusMeta(status, run = {}) {
  if (status === 'completed' && [run, ...(run.steps || []).map(step => ({ ...(step.summary || {}), ...(step.result_payload || {}) }))]
    .some(item => item.data_quality_bypass?.has_bypassed_records || item.quality_filter?.excluded_object_count)) {
    return { label: '完成（有跳过）', color: 'warning' }
  }
  return RUN_STATUS_META[String(status || '').toLowerCase()] || { label: status || '未知', color: 'default' }
}

export function runStepLabels(run = {}) {
  const steps = Array.isArray(run.selected_steps) && run.selected_steps.length
    ? run.selected_steps
    : (Array.isArray(run.steps) ? run.steps.map(step => step.step_key) : [])
  return steps.map(step => STEP_LABELS[step] || step)
}

export function runKindLabel(run = {}) {
  const steps = new Set(
    Array.isArray(run.selected_steps) && run.selected_steps.length
      ? run.selected_steps
      : (Array.isArray(run.steps) ? run.steps.map(step => step.step_key) : [])
  )
  const hasData = steps.has('data')
  const hasSemantic = ['jsonrule', 'term', 'knowledge'].some(step => steps.has(step))
  const hasStructure = ['namespace', 'ontology'].some(step => steps.has(step))
  if (hasData && hasSemantic) return '结构 + 数据 + 语义同步'
  if (hasData && hasStructure) return '结构 + 数据'
  if (hasData) return '数据发布'
  if (hasSemantic) return '问数语义'
  if (hasStructure) return '结构发布'
  return '同步运行'
}

export function stepState(step = {}) {
  const meta = RUN_STATUS_META[String(step.status || '').toLowerCase()]
  return meta || { label: step.status || '未知', color: 'default' }
}

export function stepLabel(stepKey) {
  return STEP_LABELS[String(stepKey || '').toLowerCase()] || stepKey || '步骤'
}

export function summarizeRun(run = {}) {
  const counts = runCounts(run)
  const parts = []
  if (counts.objects) parts.push(`对象 ${counts.objects}`)
  if (counts.relations) parts.push(`关系 ${counts.relations}`)
  if (counts.published) parts.push(`语义 ${counts.published}`)
  if (counts.failures) parts.push(`失败 ${counts.failures}`)
  return parts.join(' · ') || '-'
}

/** 从预检异常里取阻断项（后端 409 detail 的 blockers / blocker_summary）。 */
export function extractBlockers(error) {
  const detail = error?.apiDetail
  if (!detail || typeof detail !== 'object') return []
  if (Array.isArray(detail.blockers)) return detail.blockers
  if (Array.isArray(detail.issues)) return detail.issues
  return []
}

export function extractWarnings(preflight = {}) {
  return Array.isArray(preflight.warnings) ? preflight.warnings : []
}

export function blockerText(blocker = {}) {
  return String(
    blocker.reason
    || blocker.message
    || blocker.detail
    || blocker.code
    || '发布前检查未通过'
  ).trim()
}

export function semanticsTargetLabel(target = {}) {
  if (!target) return '未配置问数系统'
  const domain = target.config?.domain_id
    ? `业务域 ${target.config.domain_name || target.config.domain_id}`
    : '业务域待绑定/自动创建'
  return `${target.name || target.endpoint || '问数系统'} · ${domain}`
}

export function targetEndpointText(target = {}) {
  const config = target.config || {}
  if (config.host) {
    const port = config.port ? `:${config.port}` : ''
    const database = config.database ? ` / ${config.database}` : ''
    return `${config.host}${port}${database}`
  }
  return String(target.endpoint || '-')
}
