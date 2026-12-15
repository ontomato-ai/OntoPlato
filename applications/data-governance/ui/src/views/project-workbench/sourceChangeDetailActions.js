// 页面操作与提案状态对应，最终校验仍由各业务接口完成。
export function sourceChangeDetailActions({
  status, approvalStatus, isDataChange, isBatch, hasSnapshot, policyBlocked,
  directApplyBlocked, canCreateSync, reviewRequired,
} = {}) {
  const actions = { primary: '', analyze: false, more: [] }
  if (isBatch) {
    if (approvalStatus === 'pending' && reviewRequired === true && status === 'committed') {
      return { primary: 'approve', analyze: false, more: ['reject'] }
    }
    if (status === 'committed' && canCreateSync) actions.primary = 'sync'
    return actions
  }
  if (isDataChange) return actions

  if (['detected', 'blocked', 'failed'].includes(status) || (policyBlocked && status === 'classified')) {
    actions.primary = 'impact'
  } else if (['classified', 'waiting_approval', 'auto_approved'].includes(status)) {
    actions.analyze = true
  }
  if (['classified', 'waiting_approval'].includes(status)) {
    if (hasSnapshot && !policyBlocked) actions.primary = 'approve'
    // 后端仅允许 classified 状态直接忽略，拒绝则同时支持 waiting_approval。
    if (status === 'classified') actions.more.push('ignore')
    actions.more.push('reject')
  }
  if (status === 'auto_approved' && hasSnapshot && !policyBlocked && !directApplyBlocked) actions.primary = 'apply'
  if (['ignored', 'auto_approved'].includes(status)) actions.more.push('reopen')
  return actions
}
