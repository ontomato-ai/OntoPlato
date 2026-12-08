// 数据质量中心的「质量维度评估」口径（2026-09-19 用户要求）：
import { t } from '@/i18n'

//   · **六个维度全部摆开**（不是"有问题的才显示"）；
//   · 每个维度要说清：扫了哪些检查项（**通过的也要列**）、命中几个问题、还卡着几项；
//   · 按固定次序排列，一眼看出卡在哪个维度（逐个维度推进就是进度）。
//
// 事实源：
//   · 维度次序/名称/说明/计划检查项 ← 后端 `GET /v1/quality/dimensions`（本文件只兜底一份同口径常量）；
//   · 分数与是否已评估 ← 报告的 `dimensions`；
//   · 逐项检查执行事实 ← `qualityRunCheckCoverage.buildQualityRunCheckCoverage`；
//   · 问题明细 ← 质量中心的 findings（**未按状态/搜索过滤的全量**，用于计数）。

// 与 backend/app/api/quality.py 的 /dimensions 同口径的兜底清单（接口不可用时仍能摆出六个维度）
export const QUALITY_DIMENSION_FALLBACK = Object.freeze([
  { id: 'completeness', name: t('完整性'), description: t('明确必填、主键、外键和业务身份字段是否缺失；可选属性为空不直接扣分。') },
  { id: 'accuracy', name: t('准确性'), description: t('字段值与已确认业务规则、权威参考数据或跨源对账事实的符合程度。没有这些依据时为待评估。') },
  { id: 'consistency', name: t('一致性'), description: t('字段间、表间关系、函数依赖、Join 基数和业务口径是否一致。') },
  { id: 'uniqueness', name: t('唯一性'), description: t('整行、候选键、业务粒度和归一化后记录是否重复。') },
  { id: 'validity', name: t('有效性'), description: t('字段是否符合 Schema 类型、格式、枚举、范围、正则和日期解析约束。') },
  { id: 'identifiability', name: t('可识别性'), description: t('记录能否由显式主键或经验证的业务键稳定标识。') },
])

const DIMENSION_STATE_LABELS = Object.freeze({
  passed: t('已通过'),
  handled: t('已处置'),
  issues: t('有待处理问题'),
  blocking: t('存在阻断问题'),
  not_checked: t('未扫描'),
  pending: t('待评估'),
})

// 扫描进行中时，维度状态就是进度（2026-09-19 用户：逐个维度过就是进度，不用单独进度条）。
// 口径按运行阶段来定，不做假进度：
//   · queued            → 六个维度都还没开始（待扫描）；
//   · scanning          → 这一遍扫描同时在算六个维度的事实（读取 Schema/样本），都是"扫描中"；
//   · persisting/building → 事实已取得、在落库与出报告，都是"已扫描"；
//   · 事件里带 check_key/dimension 时按维度细化：出现过的是"已扫描"，最新那个是"扫描中"。
const SCAN_STATE_LABELS = Object.freeze({
  scanning: t('扫描中'),
  scanned: t('已扫描'),
  queued: t('待扫描'),
})

function scanStageOf(runStatus = '') {
  const status = String(runStatus || '').trim().toLowerCase()
  if (status === 'queued') return 'queued'
  if (status === 'running') return 'scanning'
  return ''
}

function scanEventDimension(event = {}) {
  const key = text(event.check_key ?? event.checkKey ?? event.dimension)
  if (!key) return ''
  const definitionKeys = new Set(QUALITY_DIMENSION_FALLBACK.map(item => item.id))
  if (definitionKeys.has(key)) return key
  // check_key 可能是 profile_<dimension> / <dimension>_xxx 这类派生键
  const matched = [...definitionKeys].find(item => key === `profile_${item}` || key.startsWith(`${item}_`) || key.includes(item))
  return matched || ''
}

function text(value) {
  return String(value ?? '').trim()
}

function numeric(value) {
  const number = Number(value)
  return Number.isFinite(number) ? number : null
}

function isActionable(finding = {}) {
  return ['open', 'investigating'].includes(text(finding.status) || 'open')
}

function normalizeDefinitions(definitions = []) {
  const rows = (Array.isArray(definitions) ? definitions : [])
    .map(item => ({
      key: text(item.id ?? item.key),
      label: text(item.name ?? item.label),
      description: text(item.description),
      plannedChecks: (Array.isArray(item.checks) ? item.checks : []).map(text).filter(Boolean),
    }))
    .filter(item => item.key)
  return rows.length ? rows : QUALITY_DIMENSION_FALLBACK.map(item => ({
    key: item.id,
    label: item.name,
    description: item.description,
    plannedChecks: [],
  }))
}

function checkStats(checks = []) {
  const stats = { total: checks.length, passed: 0, warn: 0, failed: 0, notChecked: 0 }
  for (const check of checks) {
    const status = text(check?.status)
    if (status === 'pass') stats.passed += 1
    else if (status === 'warn') stats.warn += 1
    else if (status === 'fail' || status === 'error') stats.failed += 1
    else stats.notChecked += 1
  }
  return stats
}

/**
 * 把「维度定义 + 本次检查执行事实 + 问题明细 + 缺依据原因」合成六个维度。
 * 六个维度永远全部返回（含没有问题、没有检查事实的维度），由调用方决定渲染细节。
 */
export function buildQualityDimensionLevels({
  definitions = [],
  dimensions = [],
  checks = [],
  findings = [],
  gaps = [],
  runStatus = '',
  scanEvents = [],
} = {}) {
  const definitionRows = normalizeDefinitions(definitions)
  const scoreByKey = new Map(
    (Array.isArray(dimensions) ? dimensions : [])
      .map(item => [text(item.key ?? item.id), item])
      .filter(([key]) => key),
  )
  const gapByKey = new Map(
    (Array.isArray(gaps) ? gaps : []).map(item => [text(item.key), item]).filter(([key]) => key),
  )
  const checkRows = Array.isArray(checks) ? checks : []
  const findingRows = Array.isArray(findings) ? findings : []
  const runStage = scanStageOf(runStatus)
  // 事件里出现的维度（顺序保留）：用于把"扫描中/已扫描"细化到具体维度
  const eventDimensions = (Array.isArray(scanEvents) ? scanEvents : [])
    .map(scanEventDimension)
    .filter(Boolean)
  const lastEventDimension = eventDimensions.length ? eventDimensions[eventDimensions.length - 1] : ''

  function resolveScanState(levelKey) {
    if (!runStage) return ''
    if (runStage === 'queued') return 'queued'
    if (!eventDimensions.length) return 'scanning'
    if (levelKey === lastEventDimension) return 'scanning'
    return eventDimensions.includes(levelKey) ? 'scanned' : 'queued'
  }

  return definitionRows.map((definition, index) => {
    const scoreRow = scoreByKey.get(definition.key) || {}
    const evaluated = scoreRow.evaluated !== false && numeric(scoreRow.score) != null
    const levelChecks = checkRows.filter(check => text(check?.dimension) === definition.key)
    const levelFindings = findingRows.filter(finding => text(finding?.dimension) === definition.key)
    const openFindings = levelFindings.filter(isActionable)
    const blockingFindings = openFindings.filter(finding => Boolean(finding.blocking))
    const gap = gapByKey.get(definition.key) || null
    const stats = checkStats(levelChecks)
    // 扫出来警告/失败但还没落成问题行的检查项，也算这个维度没过
    const hasIssueChecks = stats.failed > 0 || stats.warn > 0
    const scanState = resolveScanState(definition.key)

    let state = 'pending'
    if (blockingFindings.length) state = 'blocking'
    else if (openFindings.length || hasIssueChecks) state = 'issues'
    else if (levelFindings.length) state = 'handled'
    else if (gap) state = 'not_checked'
    // 「已通过」= 这个维度确实评估过或确实扫过检查项且没有问题（不能因为没分数就说"待评估"）
    else if (evaluated || stats.total > 0) state = 'passed'

    return {
      key: definition.key,
      order: index + 1,
      label: definition.label || definition.key,
      description: definition.description,
      plannedChecks: definition.plannedChecks,
      evaluated,
      score: evaluated ? numeric(scoreRow.score) : null,
      state,
      stateLabel: DIMENSION_STATE_LABELS[state] || state,
      // 扫描进行中时用它当该维度的进度徽标（'' = 本轮没有在跑，按 state 展示）
      scanState,
      scanStateLabel: SCAN_STATE_LABELS[scanState] || '',
      // 这个维度还卡着几项：优先看未处理问题，其次看没扫到的检查项
      openCount: openFindings.length,
      blockingCount: blockingFindings.length,
      issueCount: levelFindings.length,
      checkStats: stats,
      checks: levelChecks,
      findings: levelFindings,
      gapReason: gap ? text(gap.reason) : '',
    }
  })
}

export function qualityDimensionStateTone(state = '') {
  if (state === 'blocking') return 'danger'
  if (state === 'issues') return 'warning'
  if (state === 'not_checked') return 'muted'
  if (state === 'pending') return 'muted'
  if (state === 'handled') return 'info'
  return 'success'
}

/** 扫描中/待扫描的维度在视觉上要"亮起来"，与已扫完的区分开。 */
export function qualityDimensionScanTone(scanState = '') {
  if (scanState === 'scanning') return 'scanning'
  if (scanState === 'scanned') return 'scanned'
  if (scanState === 'queued') return 'queued'
  return ''
}
