import { t } from '@/i18n'
const VERSION_STATUS_LABELS = Object.freeze({
  draft: t('草稿'),
  validating: t('正在检查'),
  pending: t('待确认'),
  pending_confirmation: t('待确认'),
  pending_review: t('已确认，待固化'),
  approved: t('已确认，待固化'),
  ready: t('可提交'),
  published: t('已固化'),
  released: t('已固化'),
  active: t('已固化'),
  rejected: t('已退回'),
  superseded: t('已替代'),
  cancelled: t('已取消'),
  canceled: t('已取消'),
  archived: t('已归档'),
  rollback: t('恢复记录'),
  rolled_back: t('已恢复'),
  checkpoint: t('恢复记录'),
  legacy_unverified: t('历史版本待检查'),
})

const CHANGE_TYPE_LABELS = Object.freeze({
  one_click_modeling: t('AI 建模'),
  ai_modeling: t('AI 建模'),
  modeling: t('本体建模'),
  ontology_modeling: t('本体建模'),
  manual_tuning: t('手动调整'),
  manual_edit: t('手动调整'),
  rollback: t('恢复为草稿'),
  restore: t('恢复为草稿'),
})

function normalizeKey(value) {
  return String(value || '').trim().toLowerCase()
}

export function ontologyVersionStatusLabel(value) {
  return VERSION_STATUS_LABELS[normalizeKey(value)] || t('未标记')
}

export function ontologyChangeTypeLabel(value) {
  return CHANGE_TYPE_LABELS[normalizeKey(value)] || t('本体调整')
}
