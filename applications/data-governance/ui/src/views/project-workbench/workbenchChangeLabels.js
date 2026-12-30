// 数据来源变更（结构变更 / 数据变更）的面向用户文案映射。
import { t } from '@/i18n'

// 供变更列表卡片与变更提案抽屉共用，避免各组件重复维护技术术语翻译。

/** 变更类型 → 用户能读懂的短语 */
export const changeTypeLabels = {
  table_added: t('新增表'),
  table_removed: t('移除表'),
  table_renamed: t('表重命名'),
  column_added: t('新增字段'),
  column_removed: t('移除字段'),
  column_renamed: t('字段重命名'),
  column_modified: t('字段变更'),
  column_type_changed: t('字段类型变化'),
  pk_changed: t('主键变化'),
  fk_added: t('新增外键'),
  fk_removed: t('移除外键'),
  index_added: t('新增索引'),
  cdc_event: t('数据变更事件'),
  row_insert: t('新增数据'),
  row_update: t('修改数据'),
  row_delete: t('删除数据'),
  data_batch: t('数据变更批次'),
  managed_file_edit: t('托管文件编辑'),
}

export function changeTypeLabel(type = '') {
  const key = String(type || '').toLowerCase()
  return changeTypeLabels[key] || type || t('结构变更')
}

/** 兼容性 → 中文标签 + 一句话解释 */
export const compatibilityLabels = {
  backward_compatible: t('向后兼容'),
  non_breaking: t('向后兼容'),
  compatible: t('兼容'),
  breaking: t('不兼容'),
  incompatible: t('不兼容'),
  conditional: t('有条件兼容'),
  conditionally_compatible: t('有条件兼容'),
  forward_compatible: t('向前兼容'),
  unknown: t('待分析'),
}

export const compatibilityDescriptions = {
  backward_compatible: t('不会破坏现有的本体对象、字段映射和发布流程。'),
  non_breaking: t('不会破坏现有的本体对象、字段映射和发布流程。'),
  compatible: t('现有本体、映射和发布流程不受影响。'),
  breaking: t('会破坏现有的结构或映射，需要先处理才能继续发布。'),
  incompatible: t('会破坏现有的结构或映射，需要先处理才能继续发布。'),
  conditional: t('是否影响现有映射取决于人工确认，需要复核后再发布。'),
  conditionally_compatible: t('是否影响现有映射取决于人工确认，需要复核后再发布。'),
  forward_compatible: t('新版本可以读取旧数据，现有使用不受影响。'),
  unknown: t('兼容性尚未分析，建议先点击「影响分析」。'),
}

export function normalizeCompatibilityKey(value = '') {
  const key = String(value || '').toLowerCase()
  if (key === 'conditionally_compatible') return 'conditional'
  if (['backward_compatible', 'non_breaking', 'compatible'].includes(key)) return 'backward_compatible'
  if (['breaking', 'incompatible'].includes(key)) return 'breaking'
  if (['forward_compatible'].includes(key)) return 'forward_compatible'
  if (key) return key
  return 'unknown'
}

export function compatibilityLabel(value = '') {
  const key = normalizeCompatibilityKey(value)
  return compatibilityLabels[key] || value || t('待分析')
}

export function compatibilityDescription(value = '') {
  const key = normalizeCompatibilityKey(value)
  return compatibilityDescriptions[key] || compatibilityDescriptions.unknown
}

export function compatibilityTone(value = '') {
  const key = normalizeCompatibilityKey(value)
  if (key === 'breaking') return 'danger'
  if (key === 'conditional') return 'warning'
  if (['backward_compatible', 'forward_compatible'].includes(key)) return 'success'
  return 'neutral'
}

/** 影响状态 → 中文标签 + 一句话解释 */
export const impactStatusLabels = {
  blocking: t('阻断'),
  warning: t('需要复核'),
  none: t('无影响'),
  pending: t('待评估'),
  unknown: t('待分析'),
  approved: t('已确认'),
}

export const impactStatusDescriptions = {
  blocking: t('该变更会破坏当前本体、映射或发布输入，必须先处理后才能继续发布。'),
  warning: t('该变更可能影响部分映射或数据时效，建议复核后再发布。'),
  none: t('该变更不影响现有本体对象与发布流程。'),
  pending: t('影响尚未评估，可点击「影响分析」查看结果。'),
  unknown: t('暂时无法判断影响范围，建议先点击「影响分析」。'),
  approved: t('影响已确认，可以继续处理该变更。'),
}

export function normalizeImpactStatusKey(value = '') {
  const key = String(value || '').toLowerCase()
  if (['blocking', 'warning', 'none', 'pending', 'unknown', 'approved'].includes(key)) return key
  return key || ''
}

export function impactStatusLabel(value = '') {
  const key = normalizeImpactStatusKey(value)
  return impactStatusLabels[key] || value || t('待评估')
}

export function impactStatusDescription(value = '') {
  const key = normalizeImpactStatusKey(value)
  return impactStatusDescriptions[key] || impactStatusDescriptions.pending
}

export function impactStatusTone(value = '') {
  const key = normalizeImpactStatusKey(value)
  if (key === 'blocking') return 'danger'
  if (['warning', 'pending', 'unknown'].includes(key)) return 'warning'
  if (['none', 'approved'].includes(key)) return 'success'
  return 'neutral'
}

/** 策略决定 → 中文标签 */
export const policyDecisionLabels = {
  approve: t('自动通过'),
  approved: t('自动通过'),
  auto_approved: t('自动通过'),
  block: t('策略阻断'),
  blocked: t('策略阻断'),
  pending: t('待决定'),
  ignore: t('已忽略'),
  ignored: t('已忽略'),
  review: t('待人工复核'),
  reject: t('已拒绝'),
  rejected: t('已拒绝'),
}

export function policyDecisionLabel(value = '') {
  const key = String(value || '').toLowerCase()
  return policyDecisionLabels[key] || value || t('待决定')
}

/** 影响分析条目动作 → 中文标签 */
export const impactItemActionLabels = {
  needs_review: t('需要复核'),
  candidate: t('可作为候选'),
  none: t('无需处理'),
  unresolved: t('待重新确认'),
  revalidate: t('需要重新验证'),
  revalidate_data: t('数据需重新验证'),
  block: t('被阻断'),
  stale: t('已过期'),
  blocked: t('已阻断'),
  retire: t('需要停用'),
  pause_and_review: t('建议暂停并复核'),
  pause: t('建议暂停'),
  recheck: t('需要复查'),
}

/** 变更状态 → 列表卡片的语气（用于配色） */
export function changeStatusTone(statusKey = '', statusLabel = '') {
  const key = String(statusKey || '').toLowerCase()
  const label = String(statusLabel || '')
  // 已归一化的中文状态优先，避免数据批次 statusKey=committed 但审批待确认时误判为成功色
  if ([t('已应用'), t('已完成'), t('已处理'), t('已确认')].includes(label)) return 'success'
  if ([t('已阻断'), t('处理失败'), t('已拒绝')].includes(label)) return 'danger'
  if ([t('待确认'), t('待融合'), t('待处理'), t('处理中'), t('应用中')].includes(label)) return 'warning'
  if (['applied', 'completed', 'resolved', 'acknowledged', 'auto_approved', 'approved', 'processed', 'committed'].includes(key)) return 'success'
  if (['blocked', 'failed', 'rejected'].includes(key)) return 'danger'
  if (['detected', 'classified', 'waiting_approval', 'processing', 'applying', 'pending', 'review'].includes(key)) return 'warning'
  if (['ignored', 'superseded', 'cancelled', 'stale', 'expired'].includes(key)) return 'neutral'
  return 'neutral'
}

/** 风险等级 → 中文标签与语气 */
export function riskLevelLabel(value = '') {
  const key = String(value || '').toLowerCase()
  if (['high', 'critical', 'error'].includes(key)) return t('高')
  if (['medium', 'warning', 'warn'].includes(key)) return t('中')
  if (['low', 'info'].includes(key)) return t('低')
  return t('中')
}

export function riskLevelTone(value = '') {
  const key = String(value || '').toLowerCase()
  if (['high', 'critical', 'error'].includes(key)) return 'danger'
  if (['low', 'info'].includes(key)) return 'info'
  return 'warning'
}
