// 数据来源变更（结构变更 / 数据变更）的状态归一化单一事实源。
import { t } from '@/i18n'

//
// 顶部徽标（变更待办入口计数）、变更待办中心（列表过滤/语气色）、详情抽屉（状态标签）
// 共用同一套「原始状态 → 中文标签 / 是否待处理 / 语气色」判定，禁止各处再各自维护
// isActive / PENDING_STATUS_LABELS / schemaStatusLabels 等口径，避免同一状态多份翻译漂移。

// 结构变更状态 → 中文标签
const SCHEMA_STATUS_LABELS = {
  detected: t('待融合'),
  classified: t('待确认'),
  waiting_approval: t('待确认'),
  auto_approved: t('待应用'),
  applying: t('应用中'),
  applied: t('已应用'),
  blocked: t('已阻断'),
  cancelled: t('已取消'),
  completed: t('已完成'),
  ignored: t('已忽略'),
  rejected: t('已拒绝'),
  superseded: t('已替代'),
  failed: t('处理失败'),
  resolved: t('已处理'),
  acknowledged: t('已确认'),
  processing: t('处理中'),
}

// 数据变更批次的审批状态 → 中文标签
const BATCH_APPROVAL_LABELS = {
  pending: t('待确认'),
  approved: t('已确认'),
  rejected: t('已拒绝'),
}

// 结构变更终态：不再出现在待办队列
const SETTLED_SCHEMA_STATUSES = new Set([
  'acknowledged',
  'applied',
  'cancelled',
  'completed',
  'ignored',
  'processed',
  'rejected',
  'resolved',
  'superseded',
])

// 语气色：success（已结案）/ danger（阻断/拒绝）/ warning（待处理）/ neutral
const SUCCESS_LABELS = [t('已确认'), t('已应用'), t('已完成'), t('已处理')]
const DANGER_LABELS = [t('已阻断'), t('处理失败'), t('已拒绝')]
const WARNING_LABELS = [t('待确认'), t('待融合'), t('待处理'), t('处理中'), t('应用中'), t('待应用')]

function rawRow(change = {}) {
  return change && change.raw && typeof change.raw === 'object' ? change.raw : change
}

/** 原始状态键（兼容归一化对象的 statusKey 与原始 payload 的 status）。 */
export function changeStatusKey(change = {}) {
  const row = rawRow(change)
  return String(change.statusKey || row.status || change.status || '').trim().toLowerCase()
}

/** 是否为数据变更批次（data_batch）。 */
export function isDataBatchChange(change = {}) {
  const row = rawRow(change)
  const id = String(row.id || change.id || '')
  return String(row.change_type || row.type || '').trim().toLowerCase() === 'data_batch'
    || String(row.kind || change.kind || '').trim().toLowerCase() === 'data_batch'
    || id.startsWith('batch:')
}

/** 统一中文状态：数据批次按审批状态、结构变更按处理状态。 */
export function normalizeChangeStatus(change = {}) {
  const row = rawRow(change)
  if (isDataBatchChange(change)) {
    const approval = String(row.approval_status || change.approvalStatus || '').trim().toLowerCase()
    return BATCH_APPROVAL_LABELS[approval] || row.status || t('待处理')
  }
  const status = changeStatusKey(change)
  return SCHEMA_STATUS_LABELS[status] || row.status || t('待处理')
}

/** 是否仍是待处理变更（应出现在待办列表/计入徽标）。 */
export function isPendingChange(change = {}) {
  const row = rawRow(change)
  const status = changeStatusKey(change)
  if (row.review_required === false || SETTLED_SCHEMA_STATUSES.has(status)) return false
  if (isDataBatchChange(change)) {
    const approval = String(row.approval_status || change.approvalStatus || '').trim().toLowerCase()
    if (status === 'committed' && ['approved', 'rejected'].includes(approval)) return false
  }
  return true
}

/** 统一语气色（用于列表状态 chip）。 */
export function changeStatusTone(change = {}) {
  const label = normalizeChangeStatus(change)
  if (SUCCESS_LABELS.includes(label)) return 'success'
  if (DANGER_LABELS.includes(label)) return 'danger'
  if (WARNING_LABELS.includes(label)) return 'warning'
  return 'neutral'
}
