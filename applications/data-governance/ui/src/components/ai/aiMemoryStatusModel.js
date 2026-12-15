import { t } from '@/i18n'
const DIMENSION_LABELS = {
  session: t('会话'),
  project: t('项目'),
  user: t('个人'),
  system: t('系统'),
  case: t('案例'),
}

export function buildAiMemoryStatusModel(agentState = {}) {
  const memory = isPlainObject(agentState?.memory) ? agentState.memory : {}
  const recalledCount = Number(memory.recalled_count || memory.recalledCount || 0)
  const lastAction = isPlainObject(memory.last_action || memory.lastAction)
    ? (memory.last_action || memory.lastAction)
    : null
  const actionSummary = String(lastAction?.summary || '').trim()
  const breakdown = isPlainObject(memory.dimension_breakdown || memory.dimensionBreakdown)
    ? (memory.dimension_breakdown || memory.dimensionBreakdown)
    : {}
  const dimensions = Object.entries(breakdown)
    .map(([key, value]) => ({
      key,
      label: DIMENSION_LABELS[key] || key,
      count: Number(value || 0),
    }))
    .filter((item) => item.count > 0)

  const recallSummary = String(memory.summary || (recalledCount ? t('已召回 {0} 条治理记忆', [recalledCount]) : '')).trim()
  const summary = [recallSummary, actionSummary]
    .filter(Boolean)
    .filter((value, index, list) => list.indexOf(value) === index)
    .join('；')

  // 注入的具体记忆条目（对齐 DeepSeek Harness：让用户看到注入了什么记忆）。
  const items = Array.isArray(memory.items)
    ? memory.items.filter((item) => isPlainObject(item))
    : []

  return {
    visible: Boolean(memory.visible || recalledCount > 0 || actionSummary),
    recalledCount,
    summary,
    dimensions,
    items,
    lastAction,
    // 气泡下方那行极淡小字：只说"参考了几条记忆"，不铺开细节。
    hintLabel: recalledCount ? t('参考了 {0} 条记忆', [recalledCount]) : t('参考了历史记忆'),
    // 展开后的维度明细压成一行，不占垂直空间。
    dimensionLine: dimensions.map((item) => `${item.label} ${item.count}`).join(' · '),
  }
}

function isPlainObject(value) {
  return Boolean(value && typeof value === 'object' && !Array.isArray(value))
}
