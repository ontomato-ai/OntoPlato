import { t } from '@/i18n'
﻿export function formatGovernanceRecommendedAction(action) {
  const mapping = {
    launch_governance_pipeline: t('继续治理主流程'),
    governance_pipeline: t('继续治理主流程'),
    refresh_schema_and_retry: t('刷新结构后重试'),
    stop_and_fix_source: t('暂停并修正源数据'),
  }
  return mapping[action] || action || '-'
}

export function formatRuntimeStatus(status, options = {}) {
  const texts = {
    completed: t('已完成'),
    running: t('执行中'),
    pending: options.pendingText || t('待执行'),
    review_required: t('需复核'),
    approved: t('已确认'),
    rejected: t('已退回'),
    failed: t('失败'),
    success: t('成功'),
    partial: t('部分成功'),
  }
  return texts[status] || status || '-'
}

export function formatLogicalCandidateStatus(status) {
  const mapping = {
    confirmed: t('已自动确认'),
    promoted: t('已提升为正式逻辑表'),
    rejected: t('已退回'),
    auto_confirmable: t('可自动确认'),
    needs_review: t('需复核'),
    detected: t('已识别'),
  }
  return mapping[status] || status || '-'
}

export function formatConfirmedLogicalTableStatus(status) {
  const mapping = {
    confirmed: t('已确认'),
    active: t('可治理'),
  }
  return mapping[status] || status || '-'
}

export function getGovernanceStatusClass(status) {
  const mapping = {
    confirmed: 'confirmed',
    promoted: 'confirmed',
    active: 'confirmed',
    pending: 'pending',
    needs_review: 'needs_review',
    rejected: 'rejected',
    resolved: 'resolved',
    closed: 'resolved',
    cancelled: 'resolved',
  }
  return mapping[status] || ''
}

